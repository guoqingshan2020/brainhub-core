"""Local-only BrainHub workflow. No network or model requests."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
from pathlib import Path

import yaml

from brainhub.vault.store import BrainHubError, Vault
from brainhub.vault.validation import validate_vault

REQUIRED_DIRS = (
    "00_System",
    "01_Inbox/Sources",
    "01_Inbox/Cards",
    "01_Inbox/Relations",
    "02_Sources",
    "03_Knowledge",
    "04_Topics",
    "05_Skills",
    "06_Maps",
    "07_Reviews/Weekly",
    "07_Reviews/Monthly",
    "08_Outputs",
    "99_Archive",
)


def doctor(vault: Path) -> int:
    missing = [name for name in REQUIRED_DIRS if not (vault / name).is_dir()]
    fts_ok = False
    try:
        with sqlite3.connect(":memory:") as db:
            db.execute("CREATE VIRTUAL TABLE probe USING fts5(content, tokenize='trigram')")
        fts_ok = True
    except sqlite3.Error:
        pass
    print("Vault: " + str(vault))
    print("SQLite FTS5/trigram: " + ("available" if fts_ok else "unavailable"))
    for name in missing:
        print("Missing directory: " + name)
    print("Network/model calls: disabled (local-only workflow)")
    return 0 if not missing and fts_ok else 1


def dispatch(args, root: Path, data: Path):
    vault = Vault(root)
    if args.command == "source-import":
        from brainhub.capture.service import import_source

        return import_source(vault, data, args.file, args.title, args.rights)
    if args.command == "source-parse":
        from brainhub.capture.service import reparse_source

        return reparse_source(vault, data, args.id)
    if args.command == "source-chunks":
        from brainhub.capture.service import load_chunks

        _, payload = load_chunks(vault, data, args.id)
        return [
            {k: v for k, v in c.items() if k != "text" or args.show_text} for c in payload["chunks"]
        ]
    if args.command == "propose":
        from brainhub.distiller.service import propose_card

        if args.file.stat().st_size > 64_000:
            raise BrainHubError("Candidate JSON file exceeds size limit")
        return propose_card(vault, data, json.loads(args.file.read_text(encoding="utf-8-sig")))
    if args.command == "inbox":
        from brainhub.review.service import list_inbox

        return list_inbox(vault)
    if args.command == "review":
        from brainhub.review.service import review_card

        return review_card(
            vault,
            data,
            args.id,
            args.action,
            confirm=args.confirm,
            evidence_reviewed=args.evidence_reviewed,
            note=args.note,
        )
    if args.command in {"index-sync", "index-rebuild"}:
        from brainhub.indexer.service import sync_index

        return sync_index(vault, data, rebuild=args.command == "index-rebuild")
    if args.command == "search":
        from brainhub.retriever.service import search

        return search(vault, data, args.query, args.limit)
    if args.command == "card":
        from brainhub.retriever.service import get_card

        result = get_card(vault, args.id)
        if not args.show_body:
            result.pop("body")
            # Short evidence fragments are only emitted on explicit body retrieval.
            result["metadata"].pop("evidence", None)
        return result
    raise BrainHubError("Unsupported command")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="BrainHub local knowledge workflow")
    commands = parser.add_subparsers(dest="command", required=True)
    for name in (
        "doctor",
        "validate",
        "source-import",
        "source-parse",
        "source-chunks",
        "propose",
        "inbox",
        "review",
        "index-sync",
        "index-rebuild",
        "search",
        "card",
    ):
        sub = commands.add_parser(name)
        sub.add_argument("--vault", type=Path)
        sub.add_argument("--data-dir", type=Path)
        if name == "source-import":
            sub.add_argument("file", type=Path)
            sub.add_argument("--title", required=True)
            sub.add_argument("--rights", required=True)
        if name in {"source-parse", "source-chunks", "review", "card"}:
            sub.add_argument("id")
        if name == "source-chunks":
            sub.add_argument("--show-text", action="store_true")
        if name == "propose":
            sub.add_argument("file", type=Path)
        if name == "review":
            from brainhub.review.service import TRANSITIONS

            sub.add_argument("--action", choices=TRANSITIONS, required=True)
            sub.add_argument("--confirm", action="store_true")
            sub.add_argument("--evidence-reviewed", action="store_true")
            sub.add_argument("--note", default="")
        if name == "search":
            sub.add_argument("query")
            sub.add_argument("--limit", type=int, default=5)
        if name == "card":
            sub.add_argument("--show-body", action="store_true")
    args = parser.parse_args(argv)
    root = (
        (args.vault or Path(os.environ.get("BRAINHUB_VAULT_PATH", "../brainhub-vault")))
        .expanduser()
        .resolve()
    )
    data = (
        (args.data_dir or Path(os.environ.get("BRAINHUB_DATA_DIR", "./var"))).expanduser().resolve()
    )
    try:
        if args.command == "doctor":
            return doctor(root)
        if args.command == "validate":
            report = validate_vault(root)
            print("Checked assets: " + str(report.checked))
            for error in report.errors:
                print("ERROR: " + error)
            print("Validation: " + ("FAILED" if report.errors else "OK"))
            return 1 if report.errors else 0
        print(json.dumps(dispatch(args, root, data), ensure_ascii=False, indent=2))
        return 0
    except BrainHubError as error:
        print("ERROR: " + str(error))
    except (
        OSError,
        ValueError,
        KeyError,
        TypeError,
        sqlite3.Error,
        yaml.YAMLError,
        RecursionError,
    ):
        # Parser/JSON/YAML exceptions may echo sensitive content; keep diagnostics generic.
        print("ERROR: Invalid local data or storage operation failed; inspect files locally")
    return 1
