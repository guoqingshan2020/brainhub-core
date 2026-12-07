"""Local, locked, atomic Markdown asset operations. No network access."""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker
from importlib.resources import files

from brainhub.vault.validation import read_metadata

TYPE_DIRS = dict(
    zip(
        [f"K{i:02}" for i in range(1, 11)],
        (
            "Concepts",
            "Principles",
            "Methods",
            "Processes",
            "Evidence",
            "Cases",
            "Experiences",
            "Decisions",
            "Questions",
            "Insights",
        ),
    )
)


class BrainHubError(Exception):
    """Safe diagnostic message, never include document content or credentials."""


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def today() -> str:
    return date.today().isoformat()


def inside(root: Path, target: Path) -> Path:
    root = root.resolve()
    target = target.absolute()
    if not target.resolve().is_relative_to(root):
        raise BrainHubError("Path escapes the configured local root")
    for item in (target, *target.parents):
        if item == root:
            break
        if item.is_symlink() or (hasattr(item, "is_junction") and item.is_junction()):
            raise BrainHubError("Linked paths are not allowed for managed assets")
    return target


def atomic_write(target: Path, content: str | bytes, *, replace: bool = False):
    target.parent.mkdir(parents=True, exist_ok=True)
    temp = target.with_name(target.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temp.open("xb") as stream:
            stream.write(content if isinstance(content, bytes) else content.encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
        if replace:
            os.replace(temp, target)
        else:
            try:
                # Atomic no-replace publication. NTFS/ext4 support local hard links.
                os.link(temp, target)
            except FileExistsError:
                raise BrainHubError("Target already exists; overwrite refused") from None
    finally:
        temp.unlink(missing_ok=True)


def markdown(meta: dict, body: str) -> str:
    return (
        "---\n"
        + yaml.safe_dump(meta, allow_unicode=True, sort_keys=False)
        + "---\n\n"
        + body.strip()
        + "\n"
    )


def body_of(file: Path) -> str:
    lines = file.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    return "".join(lines[end + 1 :]).strip()


def check_schema(kind: str, data: dict):
    schema = json.loads(
        files("brainhub").joinpath("schemas", kind + ".schema.json").read_text(encoding="utf-8")
    )
    if next(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(data), None):
        raise BrainHubError("Metadata failed " + kind + " schema validation")


class Vault:
    def __init__(self, root: Path):
        self.root = root.resolve()
        if not (self.root / "00_System").is_dir():
            raise BrainHubError("Initialize a Vault with 00_System before writing")

    def path(self, relative: str) -> Path:
        return inside(self.root, self.root / relative)

    @contextmanager
    def lock(self):
        lock = self.path(".brainhub/write.lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        try:
            stream = lock.open("x", encoding="utf-8")
        except FileExistsError:
            raise BrainHubError(
                "Vault is locked; inspect .brainhub/write.lock before retrying"
            ) from None
        try:
            with stream:
                stream.write(str(os.getpid()))
            yield
        finally:
            lock.unlink(missing_ok=True)

    def assets(self):
        for folder in (
            "01_Inbox",
            "02_Sources",
            "03_Knowledge",
            "04_Topics",
            "05_Skills",
            "99_Archive",
        ):
            base = self.path(folder)
            for file in sorted(base.rglob("*")):
                if file.suffix.lower() != ".md":
                    continue
                inside(self.root, file)
                try:
                    meta = read_metadata(file)
                except (ValueError, yaml.YAMLError, RecursionError):
                    raise BrainHubError(
                        "An asset has invalid metadata; repair it before writing"
                    ) from None
                key = meta.get("id")
                if not isinstance(key, str) or not re.fullmatch(
                    r"(?:SRC|KNO|EVD|REL|TOP|SKL)-[0-9]{4}-[0-9]{6}", key
                ):
                    raise BrainHubError("An asset has an invalid business ID")
                yield file, meta

    def find(self, key: str):
        if not re.fullmatch(r"(?:SRC|KNO|EVD|REL|TOP|SKL)-[0-9]{4}-[0-9]{6}", key):
            raise BrainHubError("Invalid business ID")
        matches = [(p, m) for p, m in self.assets() if m.get("id") == key]
        if len(matches) != 1:
            raise BrainHubError("Asset not found or duplicate business ID detected")
        return matches[0]

    def allocate(self, prefix: str) -> str:
        # Caller holds lock. Tracked counters preserve consumed numbers after deletion.
        year = date.today().year
        stem = f"{prefix}-{year}-"
        counter_file = self.path("00_System/config/id-counters.json")
        counters = (
            json.loads(counter_file.read_text(encoding="utf-8")) if counter_file.exists() else {}
        )
        values = [
            int(m["id"].rsplit("-", 1)[1])
            for _, m in self.assets()
            if isinstance(m.get("id"), str) and re.fullmatch(stem + r"[0-9]{6}", m["id"])
        ]
        last = max([counters.get(stem, 0), *values]) + 1
        if last > 999999:
            raise BrainHubError("Annual ID capacity exhausted")
        counters[stem] = last
        atomic_write(counter_file, json.dumps(counters, indent=2) + "\n", replace=True)
        return stem + f"{last:06}"

    def audit(self, action: str, key: str, before: str, after: str, note: str = ""):
        # No document body, quote, user identity or arbitrary review note in audit.
        event = dict(
            at=datetime.now(timezone.utc).isoformat(),
            action=action,
            id=key,
            before=before,
            after=after,
            note_hash=digest(note.encode()) if note else None,
        )
        file = self.path(".brainhub/audit.jsonl")
        file.parent.mkdir(parents=True, exist_ok=True)
        with file.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(event) + "\n")
