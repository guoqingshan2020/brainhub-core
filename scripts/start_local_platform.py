"""Start local services; --services-only never launches the model Worker."""
import argparse
from datetime import datetime
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
LOGS = ROOT / ".local/book-acceptance"


def listening(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            return True
    except OSError:
        return False


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--services-only", action="store_true",
                        help="Start only API/Web; do not consume queued model jobs")
    args = parser.parse_args()
    if not (LOGS / "state.json").is_file():
        raise RuntimeError("Existing local platform state required")
    stamp = datetime.now().strftime("%Y%m%d%H%M%S")
    services = [("api", 18090), ("web", 15174)]
    if not args.services_only:
        services.append(("platform-worker", None))
    for mode, port in services:
        if port and listening(port):
            print("ALREADY_LISTENING", mode)
            continue
        with (LOGS / f"flow-{mode}-{stamp}.out.log").open("ab") as out, (LOGS / f"flow-{mode}-{stamp}.err.log").open("ab") as err:
            subprocess.Popen([sys.executable, "-m", "scripts.run_authorized_book", mode],
                cwd=ROOT, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        print("START_REQUESTED", mode)
    for _ in range(15):
        try:
            with urllib.request.urlopen("http://127.0.0.1:15174/api/v1/health", timeout=3) as response:
                if response.status == 200:
                    print("WEB http://127.0.0.1:15174/")
                    return
        except OSError:
            pass
        time.sleep(1)
    raise RuntimeError("Local API/proxy health failed")


if __name__ == "__main__":
    main()
