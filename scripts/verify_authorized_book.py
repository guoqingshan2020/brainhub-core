"""Read-only local book acceptance probes; no model requests or publication."""

import json

import httpx
import psycopg

from scripts.run_authorized_book import configure, DIRECTORY


def run():
    state = configure()
    client = httpx.Client(base_url="http://127.0.0.1:15174", trust_env=False, timeout=15)
    report = {"frontend_status": client.get("/").status_code,
              "proxy_health_status": client.get("/api/v1/health").status_code}
    response = client.post("/api/v1/auth/login", json={"login_name": state["login_name"],
                            "password": state["login_password"]})
    report["proxy_login_status"] = response.status_code
    token = response.json()["data"]["access_token"]
    client.headers["Authorization"] = "Bearer " + token
    base = "/api/v1/workspaces/" + state["workspace_id"]
    candidates = client.get(base + "/candidates").json()["data"]["items"]
    report.update(review_candidates=len(candidates),
                  all_review=bool(candidates) and all(c["status"] == "review" for c in candidates),
                  exact_evidence_count=sum(len(c["evidence"]) for c in candidates))
    other = client.post("/api/v1/auth/login", json={"login_name": "isolated_tester",
                         "password": state["login_password"]}).json()["data"]["access_token"]
    report["other_user_access_status"] = client.get(base + "/candidates",
        headers={"Authorization": "Bearer " + other}).status_code
    with psycopg.connect(state["admin_dsn"]) as conn:
        report["evidence_substrings_valid"] = conn.execute(
            "SELECT coalesce(bool_and(position(e.quote in ch.content)>0),false) "
            "FROM brainhub.revision_evidence e JOIN brainhub.parsed_chunks ch ON ch.id=e.chunk_id"
        ).fetchone()[0]
        report["published_cards"] = conn.execute(
            "SELECT count(*) FROM brainhub.cards WHERE published_revision_id IS NOT NULL"
        ).fetchone()[0]
        report["task_states"] = [{"kind": row[0], "status": row[1], "count": row[2]}
            for row in conn.execute("SELECT kind,status,count(*) FROM brainhub.tasks "
                                    "GROUP BY kind,status ORDER BY kind,status")]
        report["cloud_runs"] = conn.execute("SELECT count(*) FROM brainhub.distillation_runs "
            "WHERE result->>'method'='authorized-cloud-v1'").fetchone()[0]
    report.update(browser_interaction="not-executed-no-connected-browser",
                  whole_book_cloud_distillation="not-executed", human_semantic_review="pending",
                  publication_allowed=False, cloud_calls=False)
    report["passed"] = (report["frontend_status"] == report["proxy_health_status"]
                        == report["proxy_login_status"] == 200 and report["all_review"]
                        and report["other_user_access_status"] == 404
                        and report["evidence_substrings_valid"] and report["published_cards"] == 0)
    with (DIRECTORY / "verification.json").open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        run()
    except Exception:
        print("AUTHORIZED_BOOK_VERIFICATION_FAILED_NO_PRIVATE_DIAGNOSTICS")
        raise SystemExit(1) from None
