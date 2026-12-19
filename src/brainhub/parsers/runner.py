"""Isolated parsing worker; stdout is a local machine-readable pipe only."""

import json
import os
import sys
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from brainhub.parsers.documents import parse_document

if __name__ == "__main__":
    try:
        # Third-party table detection may print notices. Never contaminate the
        # JSON pipe or expose source-bearing diagnostics to parent logs.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            with redirect_stdout(sink), redirect_stderr(sink):
                result = parse_document(Path(sys.argv[1]))
    except Exception:
        # No third-party exception text; it can include document content or paths.
        raise SystemExit(2) from None
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
