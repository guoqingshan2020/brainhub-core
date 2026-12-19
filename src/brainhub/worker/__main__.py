from __future__ import annotations
import argparse
import os
from brainhub.worker.runtime import TaskWorker


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--once", action="store_true")
    p.add_argument("--interval", type=float, default=1)
    a = p.parse_args()
    dsn = os.environ.get("BRAINHUB_WORKER_DSN")
    if not dsn:
        raise SystemExit("BRAINHUB_WORKER_DSN is required")
    worker = TaskWorker(dsn)
    if a.once:
        print(worker.run_once() or "idle")
    else:
        worker.run_forever(a.interval)


if __name__ == "__main__":
    main()
