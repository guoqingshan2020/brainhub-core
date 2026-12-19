import json
from importlib.resources import files
from pathlib import Path
from uuid import uuid4

import pytest
import yaml
from jsonschema import Draft202012Validator, FormatChecker

pytest.importorskip("fastapi")
pytest.importorskip("psycopg")


def test_exported_openapi_matches_current_routes():
    from brainhub.api.app import create_app

    target = Path(__file__).resolve().parents[2] / "docs/api/openapi-v3-contract.yaml"
    stored = yaml.safe_load(target.read_text(encoding="utf-8-sig"))
    actual = create_app(platform_service=object()).openapi()
    assert stored["paths"] == actual["paths"]
    assert stored["components"] == actual["components"]
    response = stored["paths"]["/api/v1/auth/login"]["post"]["responses"]["422"]
    assert response["content"]["application/json"]["schema"]["$ref"].endswith("/ErrorResponse")


def test_workspace_event_schema_rejects_raw_content_and_invalid_revision():
    schema = json.loads(
        files("brainhub")
        .joinpath("schemas/workspace-event.schema.json")
        .read_text(encoding="utf-8-sig")
    )
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    event = {
        "id": str(uuid4()),
        "workspace_id": str(uuid4()),
        "schema_version": 1,
        "event_type": "workspace.renamed",
        "resource_id": str(uuid4()),
        "resource_version": 2,
        "created_at": "2026-12-07T12:00:00Z",
    }
    assert not list(validator.iter_errors(event))
    assert list(validator.iter_errors({**event, "raw_content": "not allowed"}))
    assert list(validator.iter_errors({**event, "resource_version": 0}))
