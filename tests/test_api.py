import pytest

pytest.importorskip("fastapi")

from brainhub.api.app import app, health
from brainhub import __version__


def test_health_is_available():
    assert health()["status"] == "ok"
    assert health()["version"] == __version__


def test_http_application_has_no_unauthorized_write_routes():
    for route in app.routes:
        assert set(route.methods) <= {"GET", "HEAD"}
