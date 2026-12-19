"""Keep the local Vault writer and the platform database writer apart."""

import ast
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1] / "src" / "brainhub"


def modules(path: Path) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.append(node.module)
    return found


def test_platform_does_not_import_vault_writer():
    offenders = []
    for path in (ROOT / "platform").rglob("*.py"):
        for name in modules(path):
            if name == "brainhub.vault" or name.startswith("brainhub.vault."):
                offenders.append(f"{path.name}:{name}")
            if name == "brainhub.cli" or name.startswith("brainhub.cli."):
                offenders.append(f"{path.name}:{name}")
    assert offenders == []


def test_cli_does_not_import_platform_writer():
    names = modules(ROOT / "cli.py")
    assert [name for name in names if name.startswith("brainhub.platform")] == []
    assert [name for name in names if name.startswith("brainhub.api")] == []
