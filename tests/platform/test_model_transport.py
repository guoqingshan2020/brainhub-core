"""Provider error redaction and metadata/generation timeout accounting."""

from io import BytesIO
import json
from types import SimpleNamespace
import urllib.error
import pytest
from brainhub.platform.local_model import LocalModel, TRANSIENT_MODEL_ERRORS
from brainhub.worker.processing import ProcessingError
from brainhub.worker.runtime import TaskWorker


@pytest.mark.parametrize(
    "status,code,retryable",
    [
        (400, "LOCAL_MODEL_REQUEST_REJECTED", False),
        (401, "LOCAL_MODEL_AUTH_REQUIRED", False),
        (403, "LOCAL_MODEL_ACCESS_DENIED", False),
        (404, "LOCAL_MODEL_OR_API_NOT_FOUND", False),
        (408, "LOCAL_MODEL_TIMEOUT", True),
        (429, "LOCAL_MODEL_BUSY", True),
        (500, "LOCAL_MODEL_SERVER_ERROR", True),
        (501, "LOCAL_MODEL_API_NOT_IMPLEMENTED", False),
        (503, "LOCAL_MODEL_SERVER_ERROR", True),
        (307, "LOCAL_MODEL_UNAVAILABLE_OR_INVALID", True),
    ],
)
def test_http_errors_never_read_provider_error_body(status, code, retryable):
    class SecretBody(BytesIO):
        def read(self, *args):
            pytest.fail("Provider errors must not be read")

    body = SecretBody(b"fictional credential and source text")
    error = urllib.error.HTTPError("http://fictional.invalid", status, "fictional secret", {}, body)

    def fail(*args, **kwargs):
        raise error

    model = LocalModel(model="fictional-model")
    model.opener = SimpleNamespace(open=fail)
    with pytest.raises(ProcessingError) as failure:
        model.request("/api/show", {})
    assert str(failure.value) == code and body.closed
    assert (code in TRANSIENT_MODEL_ERRORS) is retryable


@pytest.mark.parametrize(
    "error,code",
    [
        (TimeoutError("fictional private host"), "LOCAL_MODEL_TIMEOUT"),
        (urllib.error.URLError(TimeoutError("fictional private host")), "LOCAL_MODEL_TIMEOUT"),
        (
            urllib.error.URLError(ConnectionRefusedError("fictional private host")),
            "LOCAL_MODEL_CONNECTION_FAILED",
        ),
    ],
)
def test_connection_errors_are_stable(error, code):
    def fail(*args, **kwargs):
        raise error

    model = LocalModel(model="fictional-model")
    model.opener = SimpleNamespace(open=fail)
    with pytest.raises(ProcessingError, match=code):
        model.request("/api/show", {})


def test_show_and_generate_share_one_deadline(monkeypatch):
    now, timeouts = [10.0], []
    monkeypatch.setattr("brainhub.platform.local_model.time.monotonic", lambda: now[0])

    def respond(*args, timeout):
        timeouts.append(timeout)
        now[0] += 4
        return BytesIO(b"{}")

    model = LocalModel(model="fictional-model", timeout_seconds=10)
    model.opener = SimpleNamespace(open=respond)
    model.request("/api/show", {})
    model.request("/api/generate", {})
    assert timeouts == [10, 6]
    now[0] = 21
    with pytest.raises(ProcessingError, match="TIMEOUT"):
        model.request("/api/show", {})
    assert len(timeouts) == 2


@pytest.mark.parametrize(
    "data,code",
    [
        (b"[]", "LOCAL_MODEL_UNAVAILABLE_OR_INVALID"),
        (b"x" * (256 * 1024 + 1), "LOCAL_MODEL_RESPONSE_LIMIT"),
    ],
    ids=["non-object", "oversize"],
)
def test_invalid_or_oversize_response_is_rejected(data, code):
    model = LocalModel(model="fictional-model")
    model.opener = SimpleNamespace(open=lambda *a, **kw: BytesIO(data))
    with pytest.raises(ProcessingError, match=code):
        model.request("/api/show", {})


@pytest.mark.parametrize(
    "code", ["LOCAL_MODEL_TIMEOUT", "LOCAL_MODEL_SERVER_ERROR", "LOCAL_MODEL_AUTH_REQUIRED"]
)
def test_worker_retry_policy_without_database(code):
    worker = object.__new__(TaskWorker)
    row = {"progress": 0, "kind": "distill"}
    worker.claim = lambda: row
    worker.checkpoint = lambda *args: True

    def fail(*args):
        raise ProcessingError(code)

    worker._input = fail
    captured = []
    worker._failure = lambda row, value, permanent: captured.append((value, permanent)) or "handled"
    assert worker.run_once() == "handled"
    assert captured == [(code, code not in TRANSIENT_MODEL_ERRORS)]


@pytest.mark.parametrize("private_error", ["fictional private URL and credential", "SECRET123"])
def test_synthetic_evaluation_redacts_output_and_stops_on_first_failure(private_error):
    from test_service_scripts import load

    module = load("check_local_model")
    calls = []

    class Fake:
        def distill(self, chunks):
            calls.append(chunks)
            return [
                {
                    "quote": chunks[0]["content"][:20],
                    "body": "fictional summary",
                    "model": "fixture",
                    "model_fingerprint": "a" * 64,
                    "prompt_version": "fixture-v1",
                    "method": "local-ollama-v1",
                    "prompt_tokens": 25,
                    "completion_tokens": 15,
                }
            ]

    result = module.evaluate(Fake)
    assert result["passed"] and len(calls) == 2
    assert result["semantic_quality"] == "not-evaluated"
    output = json.dumps(result)
    assert all(chunk["content"] not in output for call in calls for chunk in call)

    class Failing:
        def distill(self, chunks):
            raise ProcessingError(private_error)

    result = module.evaluate(Failing)
    assert not result["passed"] and len(result["results"]) == 1
    assert result["results"][0]["code"] == "MODEL_EVALUATION_FAILED"


def test_forbidden_path_never_opens_transport():
    model = LocalModel(model="fictional-model")
    model.opener = SimpleNamespace(open=lambda *a, **kw: pytest.fail("unexpected call"))
    with pytest.raises(ProcessingError, match="LOCAL_MODEL_PATH_FORBIDDEN"):
        model.request("/api/pull", {})


def test_late_response_cannot_be_accepted(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("brainhub.platform.local_model.time.monotonic", lambda: now[0])

    def respond(*args, **kwargs):
        now[0] = 11.0
        return BytesIO(b"{}")

    model = LocalModel(model="fictional-model", timeout_seconds=10)
    model.opener = SimpleNamespace(open=respond)
    with pytest.raises(ProcessingError, match="LOCAL_MODEL_TIMEOUT"):
        model.request("/api/show", {})
