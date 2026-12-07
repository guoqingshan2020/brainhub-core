import json
from importlib.resources import files

import pytest
import yaml
from jsonschema import Draft202012Validator

from brainhub.cli import main
from brainhub.vault.validation import SCOPES, validate_vault


@pytest.fixture
def vault(tmp_path):
    for scope in SCOPES:
        (tmp_path / scope).mkdir(parents=True, exist_ok=True)
    return tmp_path


def card(**changes):
    data = dict(
        id="KNO-2026-000001",
        title="Synthetic test",
        type="K03",
        status="published",
        knowledge_origin="human_analysis",
        topics=[],
        trigger="Test trigger",
        created="2026-12-07",
        updated="2026-12-07",
        version=1,
    )
    data.update(changes)
    return data


def write_card(vault, data, name="03_Knowledge/Methods/test.md"):
    file = vault / name
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text("---\n" + yaml.safe_dump(data) + "---\n\n# Synthetic body\n", encoding="utf-8")
    return file


def test_empty_vault(vault):
    report = validate_vault(vault)
    assert report.checked == 0
    assert report.errors == []


def test_valid_card_and_yaml_dates(vault):
    import datetime

    write_card(vault, card(created=datetime.date(2026, 12, 7)))
    assert not validate_vault(vault).errors


def test_source_origin_requires_evidence(vault):
    write_card(vault, card(knowledge_origin="source_paraphrase"))
    assert validate_vault(vault).errors


def test_method_requires_trigger(vault):
    data = card()
    del data["trigger"]
    write_card(vault, data)
    assert validate_vault(vault).errors


def test_draft_cannot_enter_published_area(vault):
    write_card(vault, card(status="draft"))
    assert any("unpublished" in e for e in validate_vault(vault).errors)


def test_duplicate_id(vault):
    write_card(vault, card())
    write_card(vault, card(), "01_Inbox/Cards/duplicate.md")
    assert any("duplicate" in e for e in validate_vault(vault).errors)


def test_templates_not_scanned(vault):
    file = vault / "00_System/templates/template.md"
    file.parent.mkdir(parents=True)
    file.write_text("{{unfilled template}}", encoding="utf-8")
    assert not validate_vault(vault).errors


@pytest.mark.parametrize("body", ["# No metadata", "---\nid: test", "---\n[broken\n---"])
def test_invalid_frontmatter(vault, body):
    file = vault / "01_Inbox/Cards/invalid.md"
    file.write_text(body, encoding="utf-8")
    assert validate_vault(vault).errors


def test_error_does_not_echo_private_values(vault):
    write_card(vault, card(status="SYNTHETIC_PRIVATE_VALUE"))
    errors = validate_vault(vault).errors
    assert errors
    assert "SYNTHETIC_PRIVATE_VALUE" not in str(errors)


def test_missing_vault(tmp_path):
    assert validate_vault(tmp_path / "absent").errors


def test_invalid_date(vault):
    write_card(vault, card(created="not-a-date"))
    assert validate_vault(vault).errors


def test_schemas_are_valid():
    for schema in files("brainhub").joinpath("schemas").iterdir():
        if schema.name.endswith(".json"):
            Draft202012Validator.check_schema(json.loads(schema.read_text(encoding="utf-8")))


def test_cli_validate(vault, capsys):
    assert main(["validate", "--vault", str(vault)]) == 0
    assert "Checked assets: 0" in capsys.readouterr().out


def test_relation_requires_evidence(vault):
    data = dict(
        id="REL-2026-000001",
        title="Test relation",
        from_id="KNO-2026-000001",
        to_id="KNO-2026-000002",
        relation_type="SUPPORTS",
        reason="Test reason",
        evidence_refs=[],
        status="candidate",
        created="2026-12-07",
    )
    write_card(vault, data, "01_Inbox/Relations/test.md")
    assert validate_vault(vault).errors


def test_duplicate_yaml_fields_rejected(vault):
    file = vault / "01_Inbox/Cards/ambiguous.md"
    file.write_text(
        "---\nid: KNO-2026-000001\nstatus: draft\nstatus: published\n---\n", encoding="utf-8"
    )
    assert any("invalid" in e for e in validate_vault(vault).errors)


def test_archived_ids_remain_globally_unique(vault):
    write_card(vault, card())
    write_card(vault, card(status="archived"), "99_Archive/duplicate.md")
    assert any("duplicate" in e for e in validate_vault(vault).errors)
