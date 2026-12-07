from __future__ import annotations

import json
from pathlib import Path

import pytest

from brainhub.capture.service import import_source, load_chunks, reparse_source
from brainhub.chunker.service import chunk_document
from brainhub.cli import REQUIRED_DIRS, main
from brainhub.distiller.service import propose_card
from brainhub.indexer.service import sync_index
from brainhub.parsers.documents import parse_document
from brainhub.retriever.service import get_card, search
from brainhub.review.service import review_card
from brainhub.vault.store import BrainHubError, TYPE_DIRS, Vault, atomic_write, body_of, markdown
from brainhub.vault.validation import validate_vault


@pytest.fixture
def local(tmp_path):
    root = tmp_path / "vault"
    for name in REQUIRED_DIRS:
        (root / name).mkdir(parents=True, exist_ok=True)
    for name in TYPE_DIRS.values():
        (root / "03_Knowledge" / name).mkdir(parents=True, exist_ok=True)
    return Vault(root), tmp_path / "data"


@pytest.fixture
def prepared(local, tmp_path):
    vault, data = local
    file = tmp_path / "synthetic.md"
    file.write_text(
        "# 测试章节\n\n重复检查可以发现问题。先检查输入，再核对边界。\n\n仅适用于测试材料。\n",
        encoding="utf-8",
    )
    result = import_source(
        vault, data, file, "Synthetic test source", "Synthetic fixture; authorized"
    )
    _, payload = load_chunks(vault, data, result["id"])
    candidate = dict(
        title="边界检查法",
        type="K03",
        knowledge_origin="source_paraphrase",
        trigger="测试材料中的边界检查",
        definition="检查输入与边界",
        principle="重复检查可以发现问题",
        steps="1. 检查输入。\n2. 核对边界。",
        example="测试示例",
        boundary="仅适用于测试材料",
        topics=[],
        evidence=[
            dict(
                source_id=result["id"],
                chunk_id=payload["chunks"][0]["id"],
                quote="重复检查可以发现问题。",
            )
        ],
    )
    return vault, data, file, result, candidate


def publish(prepared):
    vault, data, _, _, candidate = prepared
    key = propose_card(vault, data, candidate)["id"]
    review_card(vault, data, key, "verify", confirm=True, evidence_reviewed=True)
    review_card(vault, data, key, "publish", confirm=True)
    return key


def test_complete_local_workflow(prepared):
    vault, data, _, _, _ = prepared
    key = publish(prepared)
    assert not validate_vault(vault.root).errors
    assert get_card(vault, key)["metadata"]["status"] == "published"
    assert sync_index(vault, data)["updated"] == 1
    assert search(vault, data, "边界检查")["matched_cards"][0]["id"] == key
    assert search(vault, data, "边界")["matched_cards"][0]["id"] == key
    assert search(vault, data, "不存在的问题")["matched_cards"] == []


def test_import_idempotent_and_original_unchanged(prepared):
    vault, data, file, result, _ = prepared
    original_bytes = file.read_bytes()
    again = import_source(vault, data, file, "Other title", "Authorized fixture")
    assert again["id"] == result["id"] and again["duplicate"]
    assert file.read_bytes() == original_bytes
    assert len(list(vault.path("02_Sources").rglob("*.md"))) == 1


def test_proposal_idempotent_after_publication(prepared):
    vault, data, _, _, candidate = prepared
    key = publish(prepared)
    again = propose_card(vault, data, candidate)
    assert again == dict(id=key, duplicate=True, status="published")


def test_unmatched_quote_rejected(prepared):
    vault, data, _, _, candidate = prepared
    candidate["evidence"][0]["quote"] = "This text never occurred"
    with pytest.raises(BrainHubError, match="Quote not found"):
        propose_card(vault, data, candidate)
    assert not list(vault.path("01_Inbox/Cards").glob("*.md"))


def test_too_long_quote_rejected(prepared):
    vault, data, _, _, candidate = prepared
    candidate["evidence"][0]["quote"] = "x" * 501
    with pytest.raises(BrainHubError, match="candidate schema validation"):
        propose_card(vault, data, candidate)


def test_method_requires_steps(prepared):
    vault, data, _, _, candidate = prepared
    del candidate["steps"]
    with pytest.raises(BrainHubError, match="executable steps"):
        propose_card(vault, data, candidate)


def test_bad_type_and_extra_fields_rejected(prepared):
    vault, data, _, _, candidate = prepared
    candidate["status"] = "published"
    with pytest.raises(BrainHubError, match="unsupported fields"):
        propose_card(vault, data, candidate)


def test_original_integrity(prepared):
    vault, data, _, result, candidate = prepared
    _, meta = vault.find(result["id"])
    Path(meta["source_uri"]).write_text("Tampered", encoding="utf-8")
    with pytest.raises(BrainHubError, match="hash changed"):
        propose_card(vault, data, candidate)


def test_cache_integrity_and_rebuild(prepared):
    vault, data, _, result, _ = prepared
    parsed = data / "parsed" / (result["id"] + ".json")
    original = parsed.read_bytes()
    parsed.write_bytes(b"{}")
    with pytest.raises(BrainHubError, match="integrity"):
        load_chunks(vault, data, result["id"])
    parsed.unlink()
    assert reparse_source(vault, data, result["id"])["rebuilt"]
    assert parsed.read_bytes() == original


def test_confirm_and_human_evidence_check(prepared):
    vault, data, _, _, candidate = prepared
    key = propose_card(vault, data, candidate)["id"]
    with pytest.raises(BrainHubError, match="confirm"):
        review_card(vault, data, key, "verify")
    with pytest.raises(BrainHubError, match="evidence-reviewed"):
        review_card(vault, data, key, "verify", confirm=True)
    with pytest.raises(BrainHubError, match="state transition"):
        review_card(vault, data, key, "publish", confirm=True)


def test_change_after_verification_requires_new_review(prepared):
    vault, data, _, _, candidate = prepared
    key = propose_card(vault, data, candidate)["id"]
    review_card(vault, data, key, "verify", confirm=True, evidence_reviewed=True)
    file, meta = vault.find(key)
    atomic_write(file, markdown(meta, body_of(file) + "\nChanged claim"), replace=True)
    with pytest.raises(BrainHubError, match="changed since"):
        review_card(vault, data, key, "publish", confirm=True)
    review_card(vault, data, key, "revise", confirm=True)
    review_card(vault, data, key, "submit", confirm=True)
    review_card(vault, data, key, "verify", confirm=True, evidence_reviewed=True)
    assert review_card(vault, data, key, "publish", confirm=True)["status"] == "published"


def test_drafts_are_not_searchable(prepared):
    vault, data, _, _, candidate = prepared
    key = propose_card(vault, data, candidate)["id"]
    sync_index(vault, data)
    assert search(vault, data, "边界")["matched_cards"] == []
    with pytest.raises(BrainHubError, match="Only published"):
        get_card(vault, key)


def test_stale_changed_or_contested_cards_never_return(prepared):
    vault, data, *_ = prepared
    key = publish(prepared)
    sync_index(vault, data)
    review_card(vault, data, key, "contest", confirm=True)
    result = search(vault, data, "边界")
    assert not result["matched_cards"] and result["warnings"]
    assert sync_index(vault, data)["updated"] == 1
    assert not search(vault, data, "边界")["matched_cards"]


def test_archive_removes_from_index(prepared):
    vault, data, *_ = prepared
    key = publish(prepared)
    sync_index(vault, data)
    review_card(vault, data, key, "archive", confirm=True)
    assert not search(vault, data, "边界")["matched_cards"]
    assert sync_index(vault, data)["removed"] == 1
    with pytest.raises(BrainHubError):
        get_card(vault, key)


def test_incremental_rename_delete_rebuild(prepared):
    vault, data, *_ = prepared
    key = publish(prepared)
    sync_index(vault, data)
    assert sync_index(vault, data)["skipped"] == 1
    file, _ = vault.find(key)
    renamed = file.with_name("renamed.md")
    file.rename(renamed)
    assert not search(vault, data, "边界")["matched_cards"]
    assert sync_index(vault, data)["updated"] == 1
    assert search(vault, data, "边界")["matched_cards"][0]["path"].endswith("renamed.md")
    assert sync_index(vault, data, rebuild=True)["updated"] == 1
    renamed.unlink()
    assert sync_index(vault, data)["removed"] == 1


def test_failed_index_keeps_previous_database(prepared):
    vault, data, *_ = prepared
    key = publish(prepared)
    sync_index(vault, data)
    before = (data / "index.sqlite3").read_bytes()
    bad = vault.path("01_Inbox/Cards/invalid.md")
    bad.write_text("Invalid", encoding="utf-8")
    with pytest.raises(BrainHubError, match="validation failed"):
        sync_index(vault, data, rebuild=True)
    assert (data / "index.sqlite3").read_bytes() == before
    with pytest.raises(BrainHubError, match="validation failed"):
        search(vault, data, "边界")
    bad.unlink()
    assert search(vault, data, "边界")["matched_cards"][0]["id"] == key


def test_different_vault_cannot_reuse_index(prepared, tmp_path):
    vault, data, *_ = prepared
    publish(prepared)
    sync_index(vault, data)
    other = tmp_path / "other"
    for name in REQUIRED_DIRS:
        (other / name).mkdir(parents=True, exist_ok=True)
    with pytest.raises(BrainHubError, match="different Vault"):
        sync_index(Vault(other), data)


@pytest.mark.parametrize("query", ['" OR 1=1 --', '"*NEAR(x)', "边", "边界 检查", "synthetic"])
def test_query_is_safe(prepared, query):
    vault, data, *_ = prepared
    publish(prepared)
    sync_index(vault, data)
    assert isinstance(search(vault, data, query)["matched_cards"], list)


def test_lock_and_path_escape(local, tmp_path):
    vault, _ = local
    with vault.lock():
        with pytest.raises(BrainHubError, match="locked"):
            with vault.lock():
                pass
    assert not vault.path(".brainhub/write.lock").exists()
    with pytest.raises(BrainHubError, match="escapes"):
        vault.path("../outside.md")


def test_no_overwrite_atomic_write(tmp_path):
    file = tmp_path / "existing.md"
    atomic_write(file, "original")
    with pytest.raises(BrainHubError, match="overwrite refused"):
        atomic_write(file, "replacement")
    assert file.read_text() == "original"
    assert not list(tmp_path.glob("*.tmp"))


def test_ids_not_reused_after_consumption(local):
    vault, _ = local
    with vault.lock():
        first = vault.allocate("KNO")
        second = vault.allocate("KNO")
    assert int(second[-6:]) == int(first[-6:]) + 1


def test_reject_data_inside_vault(local, tmp_path):
    vault, _ = local
    file = tmp_path / "file.md"
    file.write_text("Synthetic input", encoding="utf-8")
    with pytest.raises(BrainHubError, match="outside the Vault"):
        import_source(vault, vault.root / "raw", file, "Title", "Rights")


def test_markdown_and_code_headings(tmp_path):
    file = tmp_path / "test.md"
    fence = chr(96) * 3
    file.write_text(
        "# Heading\n\nParagraph.\n\n" + fence + "python\n# Not a heading\n\nprint(1)\n" + fence,
        encoding="utf-8",
    )
    parsed = parse_document(file)
    assert len(parsed["paragraphs"]) == 2
    assert all(p["heading_path"] == ["Heading"] for p in parsed["paragraphs"])
    assert "# Not a heading" in parsed["paragraphs"][1]["text"]
    chunks = chunk_document(parsed, "SRC-2026-000001", "a" * 64, size=20, overlap=3)
    assert len(chunks) >= 3 and len({c["id"] for c in chunks}) == len(chunks)
    assert chunks == chunk_document(parsed, "SRC-2026-000001", "a" * 64, size=20, overlap=3)


def test_body_delimiter_in_yaml_title(tmp_path):
    file = tmp_path / "card.md"
    file.write_text(markdown(dict(title="Title---with delimiter"), "Actual body"), encoding="utf-8")
    assert body_of(file) == "Actual body"


def test_audit_does_not_store_notes_or_quotes(prepared):
    vault, data, _, _, candidate = prepared
    key = propose_card(vault, data, candidate)["id"]
    review_card(vault, data, key, "reject", confirm=True, note="SYNTHETIC_PRIVATE_NOTE")
    log = vault.path(".brainhub/audit.jsonl").read_text(encoding="utf-8")
    assert "SYNTHETIC_PRIVATE_NOTE" not in log
    assert candidate["evidence"][0]["quote"] not in log
    assert all(json.loads(line)["action"] for line in log.splitlines())


def test_cli_end_to_end(prepared, tmp_path, capsys):
    vault, data, _, _, candidate = prepared
    file = tmp_path / "candidate.json"
    file.write_text(json.dumps(candidate, ensure_ascii=False), encoding="utf-8")
    options = ["--vault", str(vault.root), "--data-dir", str(data)]
    assert main(["propose", str(file), *options]) == 0
    key = json.loads(capsys.readouterr().out)["id"]
    assert main(["inbox", *options]) == 0
    capsys.readouterr()
    assert (
        main(["review", key, "--action", "verify", "--confirm", "--evidence-reviewed", *options])
        == 0
    )
    assert main(["review", key, "--action", "publish", "--confirm", *options]) == 0
    assert main(["index-sync", *options]) == 0
    assert main(["search", "边界", *options]) == 0
    capsys.readouterr()
    assert main(["card", key, *options]) == 0
    out = json.loads(capsys.readouterr().out)
    assert "body" not in out and "evidence" not in out["metadata"]


def test_cli_sanitizes_invalid_json(local, tmp_path, capsys):
    vault, data = local
    file = tmp_path / "bad.json"
    file.write_text('{"secret": SYNTHETIC_PRIVATE_VALUE}', encoding="utf-8")
    assert main(["propose", str(file), "--vault", str(vault.root), "--data-dir", str(data)]) == 1
    assert "SYNTHETIC_PRIVATE_VALUE" not in capsys.readouterr().out


def test_failed_publish_move_retains_verified_source(prepared, monkeypatch):
    vault, data, _, _, candidate = prepared
    key = propose_card(vault, data, candidate)["id"]
    review_card(vault, data, key, "verify", confirm=True, evidence_reviewed=True)
    source, _ = vault.find(key)
    original_unlink = Path.unlink

    def fail_source_unlink(self, *args, **kwargs):
        if self == source:
            raise PermissionError("Synthetic move failure")
        return original_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", fail_source_unlink)
    with pytest.raises(BrainHubError, match="original card retained"):
        review_card(vault, data, key, "publish", confirm=True)
    assert source.exists()
    assert vault.find(key)[1]["status"] == "verified"
    assert not vault.path("03_Knowledge/Methods/" + key + ".md").exists()


def test_index_update_transaction_rolls_back(prepared):
    import sqlite3

    vault, data, *_ = prepared
    key = publish(prepared)
    sync_index(vault, data)
    with sqlite3.connect(data / "index.sqlite3") as db:
        before = db.execute("SELECT file_hash FROM knowledge_cards").fetchone()[0]
        db.execute(
            "CREATE TRIGGER reject_update BEFORE INSERT ON knowledge_cards BEGIN SELECT RAISE(ABORT, 'synthetic'); END"
        )
    file, meta = vault.find(key)
    atomic_write(file, markdown(meta, body_of(file) + "\nUpdated synthetic body"), replace=True)
    with pytest.raises(sqlite3.IntegrityError):
        sync_index(vault, data)
    with sqlite3.connect(data / "index.sqlite3") as db:
        assert db.execute("SELECT file_hash FROM knowledge_cards").fetchone()[0] == before
        assert db.execute("SELECT file_hash FROM files").fetchone()[0] == before
    assert not search(vault, data, "边界")["matched_cards"]


def test_symlink_cannot_escape_vault(local, tmp_path):
    vault, _ = local
    outside = tmp_path / "outside.md"
    outside.write_text("Synthetic external file", encoding="utf-8")
    linked = vault.path("01_Inbox/Cards/linked.md")
    try:
        linked.symlink_to(outside)
    except OSError:
        pytest.skip("Host does not allow symlink creation")
    with pytest.raises(BrainHubError, match="escapes"):
        vault.path("01_Inbox/Cards/linked.md")
    assert validate_vault(vault.root).errors


def test_markdown_character_ranges_match_canonical_source(tmp_path):
    text = "# Heading\n\n   leading text   \n\n   tail text   \n"
    file = tmp_path / "positions.md"
    file.write_text(text, encoding="utf-8")
    parsed = parse_document(file)
    for paragraph in parsed["paragraphs"]:
        assert text[paragraph["character_start"] : paragraph["character_end"]] == paragraph["text"]


def test_trigger_is_searchable_in_fts_and_short_word_fallback(prepared):
    vault, data, _, _, candidate = prepared
    candidate["trigger"] = "灾备启动"
    key = publish(prepared)
    sync_index(vault, data)
    assert search(vault, data, "灾备启动")["matched_cards"][0]["id"] == key
    assert search(vault, data, "灾备")["matched_cards"][0]["id"] == key
