"""Offline protocol/security tests. Fake transports are NOT real model/ClamAV acceptance."""

from datetime import datetime, timezone
import hashlib
import io
import json
from uuid import uuid4
import zipfile

import pytest

from brainhub.platform.local_model import LocalModel
from brainhub.platform.scanning import ClamScanner, ScanRejected
from brainhub.worker.processing import ProcessingError
from brainhub.platform.exporting import render_bundle
from brainhub.platform.bundle_import import unpack_bundle
from brainhub.platform.errors import PlatformError
from brainhub.platform.archive_worker import LocalGitArchive, directory_lock
from brainhub.mcp.platform_server import PlatformMCP


LOCAL_INFO = {
    "modelfile": "FROM /models/sha256-fixture",
    "model_info": {"general.architecture": "qwen2"},
    "details": {"format": "gguf"},
}


def model_response(path, payload):
    if path == "/api/show":
        return LOCAL_INFO
    if path == "/api/embed":
        return {"embeddings": [[1.0] + [0.0] * 7 for _ in payload["input"]]}
    return {
        "done": True,
        "done_reason": "stop",
        "prompt_eval_count": 50,
        "eval_count": 70,
        "response": json.dumps(
            {
                "cards": [
                    {
                        "title": "Practice",
                        "body": "Feedback and repetition support learning.",
                        "source_index": 0,
                        "quote": "Learning requires practice",
                    }
                ]
            }
        ),
    }


def test_model_summary_has_exact_evidence_and_reproducible_provenance(monkeypatch):
    model = LocalModel(model="fixture-local")
    monkeypatch.setattr(model, "request", model_response)
    chunk = {"id": uuid4(), "content": "Learning requires practice and feedback."}
    candidate = model.distill([chunk])[0]
    assert candidate["body"] != candidate["quote"] and candidate["quote"] in chunk["content"]
    assert candidate["method"] == "local-ollama-v1" and candidate["model_fingerprint"]
    assert (
        candidate["prompt_version"] == "evidence-distill-table-v3"
        and len(candidate["input_sha256"]) == 64
    )
    assert len(model.embed(["fictional query"])[0]) == 8


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://127.0.0.1:11434",
        "http://localhost:11434",
        "http://example.invalid",
        "http://127.0.0.1@evil.invalid",
        "http://127.0.0.1/redirect",
        "http://127.0.0.1?q=1",
    ],
)
def test_model_never_accepts_remote_dns_or_redirect_configuration(endpoint):
    with pytest.raises(ValueError):
        LocalModel(endpoint, model="fixture-local")


def test_remote_model_is_rejected_before_any_source_is_sent(monkeypatch):
    model = LocalModel(model="fixture-local")
    calls = []

    def remote(path, payload):
        calls.append(path)
        return {**LOCAL_INFO, "remote_host": "https://example.invalid"}

    monkeypatch.setattr(model, "request", remote)
    with pytest.raises(ProcessingError, match="REMOTE_OR_UNVERIFIED"):
        model.distill([{"id": uuid4(), "content": "Fictional source material"}])
    assert calls == ["/api/show"]
    with pytest.raises(ValueError):
        LocalModel(model="fixture:cloud")


def test_model_invalid_quote_or_truncated_response_never_becomes_a_candidate(monkeypatch):
    model = LocalModel(model="fixture-local")

    def response(path, payload):
        if path == "/api/show":
            return LOCAL_INFO
        result = model_response(path, payload)
        result["response"] = result["response"].replace(
            "Learning requires practice", "Invented unsupported quote"
        )
        return result

    monkeypatch.setattr(model, "request", response)
    with pytest.raises(ProcessingError, match="EVIDENCE_OR_SCHEMA"):
        model.distill([{"id": uuid4(), "content": "Learning requires practice and feedback."}])
    monkeypatch.setattr(
        model,
        "request",
        lambda p, b: LOCAL_INFO if p == "/api/show" else {"done": True, "done_reason": "length"},
    )
    with pytest.raises(ProcessingError):
        model.distill([{"id": uuid4(), "content": "Fictional source"}])


def test_scanner_fail_closed_and_signature_freshness(monkeypatch):
    scanner = ClamScanner()
    date = datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S %Y")
    monkeypatch.setattr(
        scanner,
        "_command",
        lambda command, data=None: "ClamAV 1.4.3/12345/" + date
        if command == b"VERSION"
        else "stream: OK",
    )
    assert scanner.scan(b"synthetic document")["status"] == "clean"
    monkeypatch.setattr(
        scanner,
        "_command",
        lambda command, data=None: "ClamAV 1.4.3/12345/Mon Jan 01 00:00:00 2001",
    )
    with pytest.raises(ScanRejected, match="STALE"):
        scanner.scan(b"fixture")
    monkeypatch.setattr(
        scanner,
        "_command",
        lambda command, data=None: "ClamAV 1.4.3/12345/" + date
        if command == b"VERSION"
        else "stream: Synthetic.Test FOUND",
    )
    with pytest.raises(ScanRejected, match="MALWARE"):
        scanner.scan(b"synthetic test signature")


def test_zip_fixed_paths_hash_and_expansion_bounds():
    data = render_bundle(
        {"revision_id": str(uuid4()), "markdown": "# Fictional\n\nSynthetic knowledge.\n"}
    )
    parsed = unpack_bundle(data)
    assert parsed["title"] == "Fictional" and parsed["sha256"] == hashlib.sha256(data).hexdigest()
    for name, body in [("../card.md", b"escape"), ("card.md", b"z" * 70000)]:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(name, body)
            archive.writestr("manifest.json", b"{}")
        with pytest.raises(PlatformError):
            unpack_bundle(buffer.getvalue())


def test_local_git_archive_is_idempotent_and_rejects_stale_order(tmp_path):
    archive = LocalGitArchive(tmp_path / "archive", vault=tmp_path / "vault")
    revision = str(uuid4())
    job = {
        "workspace_id": uuid4(),
        "card_id": uuid4(),
        "revision_id": revision,
        "resource_version": 2,
        "snapshot": {"revision_id": revision, "markdown": "# Synthetic\n\nOnly fictional data.\n"},
    }
    with directory_lock(archive.root):
        first = archive.write_locked(job)
        replay = archive.write_locked(job)
        assert replay == first and archive.git("rev-list", "--count", "HEAD") == "1"
        with pytest.raises(ValueError, match="STALE"):
            archive.write_locked({**job, "resource_version": 1})
        assert archive.git("remote") == ""
    with pytest.raises(ValueError):
        LocalGitArchive(tmp_path / "vault" / "archive", vault=tmp_path / "vault")
    stranger = tmp_path / "unowned" / "repo"
    stranger.mkdir(parents=True)
    with directory_lock(stranger.parent):
        with pytest.raises(ValueError, match="marker"):
            LocalGitArchive(stranger.parent, vault=tmp_path / "vault").write_locked(job)


def test_platform_mcp_has_no_write_tool_or_arbitrary_scope(monkeypatch):
    server = PlatformMCP("http://127.0.0.1:8000", str(uuid4()), "synthetic-session")

    def call(method, params=None):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})

    assert call("tools/list")["error"]["code"] == -32000
    assert call("initialize", {"protocolVersion": "2025-11-25"})["result"]["capabilities"] == {
        "tools": {"listChanged": False}
    }
    tools = call("tools/list")["result"]["tools"]
    assert len(tools) == 2 and all(t["annotations"]["readOnlyHint"] for t in tools)
    paths = []
    monkeypatch.setattr(
        server, "get", lambda path: paths.append(path) or {"items": [], "scope": "published"}
    )
    assert (
        call("tools/call", {"name": "search_published", "arguments": {"query": "fiction"}})[
            "result"
        ]["isError"]
        is False
    )
    assert paths[0].startswith("/search?")
    assert (
        call(
            "tools/call",
            {"name": "search_published", "arguments": {"query": "fiction", "workspace": "other"}},
        )["error"]["code"]
        == -32602
    )
    assert call("tools/call", {"name": "publish_card", "arguments": {}})["error"]["code"] == -32602


def test_local_model_http_contract_ignores_proxy_and_refuses_redirects(monkeypatch):
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread

    calls = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, payload))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(model_response(self.path, payload)).encode())

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        monkeypatch.setenv("http_proxy", "http://192.0.2.1:1")
        model = LocalModel(f"http://127.0.0.1:{server.server_port}", model="fixture-local")
        assert model.distill(
            [{"id": uuid4(), "content": "Learning requires practice and feedback."}]
        )
        assert [path for path, _ in calls] == ["/api/show", "/api/generate"]
        assert calls[1][1]["stream"] is False and calls[1][1]["format"]["type"] == "object"

        def redirect(self):
            self.send_response(307)
            self.send_header("Location", "http://192.0.2.1:1/api/generate")
            self.end_headers()

        monkeypatch.setattr(Handler, "do_POST", redirect)
        with pytest.raises(ProcessingError, match="UNAVAILABLE"):
            model.request("/api/show", {"model": "fixture-local"})
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_clamd_tcp_protocol_streams_only_bounded_synthetic_bytes():
    import socket
    import struct
    from threading import Thread

    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(2)
    server.settimeout(5)
    received = []
    errors = []
    date = datetime.now(timezone.utc).strftime("%a %b %d %H:%M:%S %Y")

    def exact(stream, size):
        result = b""
        while len(result) < size:
            part = stream.recv(size - len(result))
            if not part:
                raise ValueError("incomplete test frame")
            result += part
        return result

    def serve():
        try:
            for _ in range(2):
                stream, _ = server.accept()
                with stream:
                    stream.settimeout(5)
                    command = b""
                    while not command.endswith(b"\0"):
                        command += exact(stream, 1)
                    if command == b"zVERSION\0":
                        stream.sendall(("ClamAV 1.4.3/12345/" + date).encode() + b"\0")
                    else:
                        assert command == b"zINSTREAM\0"
                        body = b""
                        while True:
                            size = struct.unpack("!I", exact(stream, 4))[0]
                            if not size:
                                break
                            assert size <= 65536
                            body += exact(stream, size)
                        received.append(body)
                        stream.sendall(b"stream: OK\0")
        except Exception as exc:
            errors.append(type(exc).__name__)

    thread = Thread(target=serve, daemon=True)
    thread.start()
    try:
        data = b"Synthetic scan source." * 4000
        assert ClamScanner(port=server.getsockname()[1]).scan(data)["status"] == "clean"
        thread.join(timeout=5)
        assert received == [data] and not errors
    finally:
        server.close()
        thread.join(timeout=5)


def test_s3_cannot_redirect_private_objects_or_credentials_to_another_origin():
    from types import SimpleNamespace
    from brainhub.platform.storage import s3_origin_guard

    guard = s3_origin_guard("http://127.0.0.1:19000")
    guard(SimpleNamespace(url="http://127.0.0.1:19000/private-bucket/private-object"))
    for url in (
        "http://example.invalid/object",
        "https://127.0.0.1:19000/object",
        "http://127.0.0.1:19001/object",
    ):
        with pytest.raises(RuntimeError, match="redirect prohibited"):
            guard(SimpleNamespace(url=url))


def test_connection_settings_repr_never_contains_configuration_values():
    from brainhub.platform.settings import PlatformSettings

    settings = PlatformSettings("fictional-private-business-dsn", "fictional-private-auth-dsn")
    assert "fictional-private" not in repr(settings)


def test_s3_provider_diagnostics_never_escape_storage_boundary():
    from brainhub.platform.storage import S3Storage

    class BrokenClient:
        def put_object(self, **kwargs):
            raise OSError("fictional-sensitive-provider-diagnostic")

        get_object = put_object
        delete_object = put_object

    storage = S3Storage(BrokenClient(), "synthetic-private-bucket")
    for operation in (
        lambda: storage.put_bytes("fixture", b"fixture"),
        lambda: storage.read_bytes("fixture"),
        lambda: storage.delete("fixture"),
    ):
        with pytest.raises(RuntimeError) as failure:
            operation()
        assert "fictional-sensitive" not in str(failure.value)
        assert failure.value.__suppress_context__ is True


def test_private_model_requires_exact_server_configured_origin(monkeypatch):
    endpoint = "http://10.20.30.40:11434"
    monkeypatch.delenv("BRAINHUB_LOCAL_MODEL_APPROVED_ORIGIN", raising=False)
    with pytest.raises(ValueError):
        LocalModel(endpoint, model="fixture-local")
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL_APPROVED_ORIGIN", endpoint)
    assert LocalModel(endpoint, model="fixture-local").endpoint == endpoint
    for forbidden in [
        "http://10.20.30.41:11434",
        "http://10.20.30.40:11435",
        endpoint + "/v1",
        endpoint + "?key=fictional",
    ]:
        with pytest.raises(ValueError):
            LocalModel(forbidden, model="fixture-local")
    for forbidden in [
        "http://8.8.8.8:11434",
        "http://203.0.113.1:11434",
        "http://169.254.1.1:11434",
        "http://localhost:11434",
    ]:
        monkeypatch.setenv("BRAINHUB_LOCAL_MODEL_APPROVED_ORIGIN", forbidden)
        with pytest.raises(ValueError):
            LocalModel(forbidden, model="fixture-local")


def test_local_model_optional_auth_stays_in_header(monkeypatch):
    from io import BytesIO

    monkeypatch.setenv("OLLAMA_LOCAL_API_KEY", "fictional-unit-test-key")
    model = LocalModel(model="fixture-local")
    requests = []

    class FakeOpener:
        def open(self, request, timeout):
            requests.append(request)
            return BytesIO(b'{"ok": true}')

    model.opener = FakeOpener()
    assert model.request("/api/show", {"model": model.model}) == {"ok": True}
    assert requests[0].get_header("Authorization") == "Bearer fictional-unit-test-key"
    assert "fictional-unit-test-key" not in requests[0].full_url
    assert b"fictional-unit-test-key" not in requests[0].data


def test_reasoning_can_be_disabled_without_native_protocol_change(monkeypatch):
    monkeypatch.setenv("BRAINHUB_LOCAL_MODEL_DISABLE_THINKING", "1")
    model = LocalModel(model="fixture-local")
    calls = []

    def respond(path, payload):
        calls.append((path, payload))
        return model_response(path, payload)

    monkeypatch.setattr(model, "request", respond)
    model.distill([{"id": uuid4(), "content": "Learning requires practice and feedback."}])
    assert calls[-1][0] == "/api/generate" and calls[-1][1]["think"] is False
