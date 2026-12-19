import pytest

pytest.importorskip("fastapi")

from brainhub.api.app import app, health
from brainhub import __version__
from fastapi.testclient import TestClient


def test_health_is_available():
    assert health()["status"] == "ok"
    assert health()["version"] == __version__


def test_http_application_has_no_unauthorized_write_routes():
    for route in app.routes:
        assert set(route.methods) <= {"GET", "HEAD"}


def test_v1_health_has_contract_envelope_and_request_id():
    response = TestClient(app).get("/api/v1/health", headers={"X-Request-ID": "req_test"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "req_test"
    assert response.json()["data"]["api_version"] == "v1"
