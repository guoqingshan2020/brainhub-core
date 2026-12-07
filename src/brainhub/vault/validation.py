"""Read-only metadata checks. Not a factual or evidence-integrity audit."""

from __future__ import annotations

import datetime
import json
from dataclasses import dataclass, field
from importlib.resources import files
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator, FormatChecker

# Managed templates/config/prompts and outputs are not scanned; archived IDs remain unique.
SCOPES = {
    "01_Inbox/Sources": "source",
    "01_Inbox/Cards": "knowledge",
    "01_Inbox/Relations": "relation",
    "02_Sources": "source",
    "03_Knowledge": "knowledge",
    "04_Topics": "topic",
    "05_Skills": "skill",
    "99_Archive": "archive",
}


class UniqueSafeLoader(yaml.SafeLoader):
    """Reject ambiguous duplicate fields instead of silently replacing provenance."""

    def construct_mapping(self, node, deep=False):
        self.flatten_mapping(node)
        result = {}
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                if key in result:
                    raise yaml.constructor.ConstructorError(
                        None, None, "Duplicate metadata field", node.start_mark
                    )
                result[key] = self.construct_object(value_node, deep=deep)
            except TypeError:
                raise yaml.constructor.ConstructorError(
                    None, None, "Invalid metadata key", node.start_mark
                ) from None
        return result


@dataclass
class Report:
    checked: int = 0
    errors: list[str] = field(default_factory=list)


def _normalize(value):
    if isinstance(value, (datetime.date, datetime.datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {k: _normalize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_normalize(v) for v in value]
    return value


def read_metadata(file: Path) -> dict:
    lines = file.read_text(encoding="utf-8-sig").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError("missing frontmatter")
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise ValueError("unclosed frontmatter")
    data = yaml.load("\n".join(lines[1:end]), Loader=UniqueSafeLoader)
    if not isinstance(data, dict):
        raise ValueError("frontmatter must be a mapping")
    return _normalize(data)


def validate_vault(vault: Path) -> Report:
    report = Report()
    root = vault.resolve()
    if not root.is_dir():
        report.errors.append("Vault directory does not exist")
        return report
    validators = {}
    for name in (set(SCOPES.values()) - {"archive"}) | {"evidence"}:
        schema = json.loads(
            files("brainhub").joinpath("schemas", name + ".schema.json").read_text(encoding="utf-8")
        )
        validators[name] = Draft202012Validator(schema, format_checker=FormatChecker())
    seen: set[str] = set()
    for scope, default_schema in SCOPES.items():
        base = root / scope
        if not base.is_dir():
            report.errors.append(scope + ": missing directory")
            continue
        for file in sorted(base.rglob("*")):
            if file.suffix.lower() != ".md":
                continue
            label = file.relative_to(root).as_posix()
            if not file.resolve().is_relative_to(root) or file.is_symlink():
                report.errors.append(label + ": symbolic/outside path rejected")
                continue
            report.checked += 1
            try:
                data = read_metadata(file)
            except (ValueError, OSError, yaml.YAMLError, RecursionError):
                # Never print YAML values or source content, including parser exceptions.
                report.errors.append(label + ": invalid or unreadable frontmatter")
                continue
            key = data.get("id")
            if default_schema == "archive":
                prefix = key.split("-", 1)[0] if isinstance(key, str) else ""
                kind = {
                    "SRC": "source",
                    "KNO": "knowledge",
                    "EVD": "evidence",
                    "REL": "relation",
                    "TOP": "topic",
                    "SKL": "skill",
                }.get(prefix, "knowledge")
            else:
                kind = (
                    "evidence"
                    if default_schema == "source"
                    and isinstance(key, str)
                    and key.startswith("EVD-")
                    else default_schema
                )
            for error in validators[kind].iter_errors(data):
                # Only schema location and rule; error.message may contain private field values.
                location = "/".join(str(x) for x in error.schema_path)
                report.errors.append(label + ": schema rule failed at " + location)
            if isinstance(key, str):
                if key in seen:
                    report.errors.append(label + ": duplicate business ID")
                seen.add(key)
            if scope == "03_Knowledge" and data.get("status") not in {
                "published",
                "contested",
                "deprecated",
            }:
                report.errors.append(label + ": unpublished card must stay in Inbox or Archive")
    return report
