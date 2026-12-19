"""One additional authorized diagnostic call; original failed task remains unchanged."""

import json
import sys

import httpx
import psycopg
from jsonschema import validate

from brainhub.platform.cloud_model import AuthorizedCloudModel, CLOUD_SCHEMA, evidence_options
from brainhub.worker.runtime import TaskWorker
from scripts.run_authorized_book import configure, DIRECTORY


def run():
    state = configure()
    suffix = "diagnostic-v2" if sys.argv[1:] == ["--v2"] else "diagnostic"
    with (DIRECTORY / (suffix + "-consumed.json")).open("x", encoding="utf-8") as out:
        json.dump({"authorized_hash": state["authorized_hash"]}, out)
    client = httpx.Client(base_url="http://127.0.0.1:18090", trust_env=False, timeout=20)
    login = client.post("/api/v1/auth/login", json={"login_name": state["login_name"],
                        "password": state["login_password"]})
    assert login.status_code == 200
    client.headers["Authorization"] = "Bearer " + login.json()["data"]["access_token"]
    base = "/api/v1/workspaces/" + state["workspace_id"]
    task = client.post(base + "/books/" + state["cloud_book_id"] + "/distill",
                       json={"payload": {}})
    assert task.status_code == 200
    original_post = AuthorizedCloudModel._post
    captured = {}

    def capture(self, payload):
        response = original_post(self, payload)
        captured.update({key: response.get(key) for key in ("choices", "usage", "model")})
        with (DIRECTORY / (suffix + "-response.json")).open("x", encoding="utf-8") as out:
            json.dump(captured, out, ensure_ascii=False)
        return response

    AuthorizedCloudModel._post = capture
    try:
        outcome = TaskWorker(state["worker_dsn"]).run_once()
    finally:
        AuthorizedCloudModel._post = original_post
    report = {"outcome": outcome}
    with psycopg.connect(state["admin_dsn"]) as conn:
        source = conn.execute("SELECT ch.content FROM brainhub.parsed_chunks ch "
            "JOIN brainhub.parsed_documents d ON d.id=ch.document_id WHERE d.book_id=%s "
            "ORDER BY ch.ordinal", (state["cloud_book_id"],)).fetchall()
    if captured:
        choice = captured["choices"][0]
        report.update(response_model=captured["model"], finish_reason=choice["finish_reason"],
                      usage=captured["usage"])
        try:
            output = json.loads(choice["message"]["content"])
            validate(output, CLOUD_SCHEMA)
            report["schema_valid"] = True
            report["cards"] = []
            for card in output["cards"]:
                i = card["source_index"]
                report["cards"].append({"source_index_valid": type(i) is int and i < len(source),
                    "quote_exact": type(i) is int and i < len(source)
                    and type(card["evidence_index"]) is int
                    and card["evidence_index"] < len(evidence_options(source[i][0])),
                    "title_nonempty": bool(card["title"].strip()),
                    "body_nonempty": bool(card["body"].strip()),
                    "body_equals_quote": card["body"].strip()
                    == evidence_options(source[i][0])[card["evidence_index"]]})
        except Exception:
            report["schema_valid"] = False
    report.update(cloud_calls_max=1, human_semantic_review="pending", publication_allowed=False)
    candidates = client.get(base + "/candidates").json()["data"]["items"]
    report["review_candidates"] = len(candidates)
    report["all_review"] = bool(candidates) and all(c["status"] == "review" for c in candidates)
    report["frontend_http_status"] = httpx.get("http://127.0.0.1:15174", trust_env=False).status_code
    with (DIRECTORY / (suffix + "-result.json")).open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        run()
    except Exception:
        print("AUTHORIZED_DIAGNOSTIC_FAILED_NO_PRIVATE_DETAILS")
        raise SystemExit(1) from None
