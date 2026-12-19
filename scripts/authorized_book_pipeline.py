"""One-shot real upload/parse and one authorized excerpt cloud task."""

import hashlib
import json

import httpx
import psycopg

from scripts.run_authorized_book import configure, DIRECTORY, PDF, PDF_HASH, STATE
from brainhub.worker.runtime import TaskWorker


def run():
    state = configure()
    import sys
    resume = sys.argv[1:] == ["--resume-before-cloud"]
    if resume:
        if not (DIRECTORY / "pipeline-consumed.json").exists():
            raise RuntimeError("BOOK_RESUME_STATE_INVALID")
        with psycopg.connect(state["admin_dsn"]) as conn:
            if conn.execute("SELECT count(*) FROM brainhub.tasks WHERE kind='distill'").fetchone()[0]:
                raise RuntimeError("BOOK_CLOUD_ALREADY_ATTEMPTED")
    else:
        with (DIRECTORY / "pipeline-consumed.json").open("x", encoding="utf-8") as out:
            json.dump({"source_sha256": PDF_HASH}, out)
    client = httpx.Client(base_url="http://127.0.0.1:18090", timeout=120, trust_env=False)

    def request(method, path, **kwargs):
        result = client.request(method, "/api/v1" + path, **kwargs)
        if result.status_code != 200:
            raise RuntimeError("API_" + result.json().get("error", {}).get("code", "FAILED"))
        return result.json()["data"]

    token = request("POST", "/auth/login", json={"login_name": state["login_name"],
                    "password": state["login_password"]})["access_token"]
    client.headers["Authorization"] = "Bearer " + token
    base = "/workspaces/" + state["workspace_id"]
    worker = TaskWorker(state["worker_dsn"])

    def upload_parse(title, filename, data, content_type):
        book = request("POST", base + "/books", json={"title": title})["id"]
        target = request("POST", base + f"/books/{book}/uploads", json={"filename": filename,
            "content_type": content_type, "expected_size": len(data),
            "expected_sha256": hashlib.sha256(data).hexdigest()})
        uid = target["id"]
        request("PUT", base + f"/uploads/{uid}/content", content=data)
        verified = request("POST", base + f"/uploads/{uid}/complete", json={})
        task = request("POST", base + f"/books/{book}/parse", json={"payload": {}})
        outcome = worker.run_once()
        current = request("GET", base + f"/tasks/{task['id']}")
        print(json.dumps({"stage": "parse", "outcome": outcome,
                          "status": current["status"], "code": current.get("error_code")}))
        if outcome != "succeeded":
            raise RuntimeError("BOOK_PARSE_FAILED")
        return book, verified

    data = PDF.read_bytes()
    if hashlib.sha256(data).hexdigest() != PDF_HASH:
        raise RuntimeError("SOURCE_CHANGED")
    if resume:
        with psycopg.connect(state["admin_dsn"]) as conn:
            original = str(conn.execute("SELECT id FROM brainhub.books WHERE title=%s",
                ("授权教材完整PDF（本地解析）",)).fetchone()[0])
        verified = {"validation": "clamav+structural-v1"}
    else:
        original, verified = upload_parse("授权教材完整PDF（本地解析）", PDF.name, data, "application/pdf")
    with psycopg.connect(state["admin_dsn"]) as conn:
        document = conn.execute("SELECT id FROM brainhub.parsed_documents WHERE book_id=%s",
                                (original,)).fetchone()[0]
        count = conn.execute("SELECT count(*) FROM brainhub.parsed_chunks WHERE document_id=%s",
                             (document,)).fetchone()[0]
        paragraphs = conn.execute("SELECT content FROM brainhub.parsed_chunks WHERE document_id=%s "
            "AND locator->>'page_start'='16' ORDER BY ordinal", (document,)).fetchall()
    text = "\n\n".join(row[0] for row in paragraphs)
    start, end = text.find("计算机世界就是现实世界的映射"), text.find("下面通过")
    if start < 0 or end <= start:
        raise RuntimeError("EXCERPT_LOCATOR_INVALID")
    excerpt = " ".join(text[start:end].split())
    derived, _ = upload_parse("教材第16页技术正文节选（云验收）", "authorized-excerpt.txt",
                              excerpt.encode("utf-8"), "text/plain")
    with psycopg.connect(state["admin_dsn"]) as conn:
        parsed = conn.execute("SELECT id,content_sha256 FROM brainhub.parsed_documents "
                              "WHERE book_id=%s", (derived,)).fetchone()
        supplied = conn.execute("SELECT count(*) FROM brainhub.parsed_chunks WHERE document_id=%s",
                                (parsed[0],)).fetchone()[0]
    if supplied > 6:
        raise RuntimeError("EXCERPT_CLOUD_LIMIT_EXCEEDED")
    state.update(authorized_hash=parsed[1], original_book_id=original, cloud_book_id=derived)
    STATE.write_text(json.dumps(state), encoding="utf-8")
    configure()
    with (DIRECTORY / "cloud-consumed.json").open("x", encoding="utf-8") as out:
        json.dump({"document_sha256": parsed[1]}, out)
    task = request("POST", base + f"/books/{derived}/distill", json={"payload": {}})
    outcome = worker.run_once()  # One step, no retry loop, never complete 508 batches implicitly.
    current = request("GET", base + f"/tasks/{task['id']}")
    candidates = request("GET", base + "/candidates")["items"]
    other = request("POST", "/auth/login", json={"login_name": "isolated_tester",
                    "password": state["login_password"]})["access_token"]
    isolation = client.get("/api/v1" + base + "/candidates",
                           headers={"Authorization": "Bearer " + other}).status_code
    report = {"scope": "authorized-real-book-isolated-acceptance", "source_pages": 309,
              "full_document_chunks": count, "full_upload_validation": verified["validation"],
              "whole_book_cloud_distillation": "not-executed", "cloud_call_limit": 1,
              "excerpt_page": 16, "excerpt_characters": len(excerpt), "excerpt_chunks": supplied,
              "worker_outcome": outcome, "task_status": current["status"],
              "error_code": current.get("error_code"), "review_candidates": len(candidates),
              "all_review": bool(candidates) and all(c["status"] == "review" for c in candidates),
              "other_user_access_status": isolation, "publication_allowed": False,
              "human_semantic_review": "pending"}
    if candidates:
        report["generation"] = {key: candidates[0]["generation"].get(key) for key in (
            "method", "model", "prompt_tokens", "completion_tokens", "quality_status", "coverage")}
    report["passed"] = (current["status"] == "succeeded" and report["all_review"] and isolation == 404)
    with (DIRECTORY / "result.json").open("x", encoding="utf-8") as out:
        json.dump(report, out, indent=2)
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    try:
        run()
    except Exception as error:
        code = str(error) if type(error) is RuntimeError and str(error).startswith(
            ("API_", "BOOK_", "EXCERPT_", "SOURCE_")) else "AUTHORIZED_PIPELINE_FAILED"
        print(code)
        raise SystemExit(1) from None
