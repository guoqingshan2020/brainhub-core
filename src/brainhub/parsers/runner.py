"""Isolated parsing worker; stdout is a local machine-readable pipe only."""

import json
import sys
from pathlib import Path

from brainhub.parsers.documents import parse_document

if __name__ == "__main__":
    try:
        result = parse_document(Path(sys.argv[1]))
    except Exception:
        # No third-party exception text; it can include document content or paths.
        raise SystemExit(2) from None
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf-8"))
