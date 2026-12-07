"""Time-bound subprocess interface for untrusted local documents."""

import json
import os
import subprocess
import sys
from pathlib import Path

from brainhub.parsers.documents import MAX_FILE
from brainhub.vault.store import BrainHubError


def parse_file(file: Path, timeout: int = 30) -> dict:
    if file.suffix.lower() not in {".md", ".txt", ".docx", ".pdf"}:
        raise BrainHubError("Unsupported format: use Markdown, TXT, DOCX or PDF")
    if not file.is_file() or file.stat().st_size > MAX_FILE:
        raise BrainHubError("File missing or exceeds 32 MiB import limit")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(str(p) for p in sys.path if p)
    try:
        process = subprocess.run(
            [sys.executable, "-m", "brainhub.parsers.runner", str(file)],
            capture_output=True,
            timeout=timeout,
            env=env,
        )
    except subprocess.TimeoutExpired:
        raise BrainHubError("Parser timed out; no asset was published") from None
    if process.returncode:
        raise BrainHubError(
            "Parsing failed: invalid/encrypted/unsupported document or missing parser dependency"
        )
    try:
        return json.loads(process.stdout.decode("utf-8"))
    except (ValueError, UnicodeError):
        raise BrainHubError("Parser returned an invalid result") from None
