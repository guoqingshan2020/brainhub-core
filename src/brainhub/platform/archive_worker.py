"""Transactional Outbox consumer and dedicated local Git single writer. No remote commands."""

from __future__ import annotations
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row
from brainhub.platform.exporting import render_bundle


@contextmanager
def directory_lock(root):
    root.mkdir(parents=True, exist_ok=True)
    stream = (root / ".writer.lock").open("a+b")
    try:
        stream.seek(0)
        stream.write(b"0")
        stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
    finally:
        stream.close()


class LocalGitArchive:
    def __init__(self, root, vault=None):
        self.root = Path(root).resolve()
        protected = Path(
            vault
            or os.environ.get("BRAINHUB_VAULT_PATH")
            or Path(__file__).resolve().parents[4] / "brainhub-vault"
        ).resolve()
        if self.root == protected or protected in self.root.parents:
            raise ValueError("Archive must be outside the live Vault")
        self.repo = self.root / "repo"

    def git(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env.update(
            {
                "GIT_CONFIG_NOSYSTEM": "1",
                "GIT_ATTR_NOSYSTEM": "1",
                "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0",
                "GIT_AUTHOR_NAME": "BrainHub Archive",
                "GIT_AUTHOR_EMAIL": "archive@example.invalid",
                "GIT_COMMITTER_NAME": "BrainHub Archive",
                "GIT_COMMITTER_EMAIL": "archive@example.invalid",
            }
        )
        cmd = [
            "git",
            "--git-dir",
            str(self.repo / ".git"),
            "--work-tree",
            str(self.repo),
            "-c",
            "core.hooksPath=" + str(self.root / "disabled-hooks"),
            "-c",
            "core.fsmonitor=false",
            "-c",
            "core.bare=false",
            "-c",
            "core.attributesFile=" + os.devnull,
            "-c",
            "core.longpaths=true",
            "-c",
            "commit.gpgsign=false",
            *args,
        ]
        result = subprocess.run(cmd, env=env, capture_output=True, timeout=20)
        if result.returncode:
            raise RuntimeError("LOCAL_ARCHIVE_GIT_FAILED")
        return result.stdout.decode("utf-8", errors="strict").strip()

    def _initialize(self):
        marker = self.repo / ".brainhub-local-archive"
        if not self.repo.exists():
            self.repo.mkdir(parents=True)
            # Explicit directory, never a pre-existing arbitrary checkout.
            self.git("init", "--quiet")
            marker.write_text("brainhub-local-archive-v1\n", encoding="ascii")
        if (
            not marker.is_file()
            or marker.read_text(encoding="ascii") != "brainhub-local-archive-v1\n"
            or not (self.repo / ".git").is_dir()
        ):
            raise ValueError("Dedicated archive repository marker required")
        if (
            (self.root / "disabled-hooks").exists()
            or (self.repo / ".git" / "info" / "attributes").exists()
            or any(self.repo.rglob(".gitattributes"))
        ):
            raise ValueError("Archive executable hooks/filters are prohibited")
        if self.repo.resolve() != self.repo or (self.repo / ".git").resolve() != self.repo / ".git":
            raise ValueError("Archive symlinks/junctions are prohibited")
        if self.git("remote"):
            raise ValueError("Local archive must have no remotes")

    def write_locked(self, job):
        # Caller holds directory lock and a database advisory lock throughout.
        self._initialize()
        workspace, card, revision = [
            str(UUID(str(job[k]))) for k in ("workspace_id", "card_id", "revision_id")
        ]
        directory = self.repo / workspace / card
        directory.mkdir(parents=True, exist_ok=True)
        if self.repo not in directory.resolve().parents:
            raise ValueError("Invalid archive path")
        latest = directory / "latest.json"
        if latest.exists():
            previous = json.loads(latest.read_text(encoding="utf-8"))
            if previous["resource_version"] > job["resource_version"]:
                raise ValueError("STALE_ARCHIVE_VERSION")
            if (
                previous["resource_version"] == job["resource_version"]
                and previous["revision_id"] != revision
            ):
                raise ValueError("ARCHIVE_VERSION_CONFLICT")
        data = render_bundle(job["snapshot"])
        digest = hashlib.sha256(data).hexdigest()
        destination = directory / (revision + ".zip")
        temporary = directory / (".pending-" + uuid4().hex)
        try:
            temporary.write_bytes(data)
            os.replace(temporary, destination)
            temporary.write_text(
                json.dumps(
                    {
                        "revision_id": revision,
                        "resource_version": job["resource_version"],
                        "bundle_sha256": digest,
                    },
                    sort_keys=True,
                ),
                encoding="utf-8",
            )
            os.replace(temporary, latest)
        finally:
            temporary.unlink(missing_ok=True)
        relative = destination.relative_to(self.repo).as_posix()
        self.git(
            "add",
            "--",
            relative,
            latest.relative_to(self.repo).as_posix(),
            ".brainhub-local-archive",
        )
        # Crash replay is content-idempotent; no duplicate empty commits.
        staged = self.git("diff", "--cached", "--name-only", "--no-renames").splitlines()
        allowed = {relative, latest.relative_to(self.repo).as_posix(), ".brainhub-local-archive"}
        if not set(staged) <= allowed:
            raise ValueError("Unexpected staged archive paths")
        if staged:
            self.git("commit", "--quiet", "-m", "Archive published revision " + revision)
        return {"bundle_sha256": digest, "commit_oid": self.git("rev-parse", "HEAD")}


class ArchiveWorker:
    def __init__(self, dsn, root):
        self.dsn, self.archive = dsn, LocalGitArchive(root)

    @contextmanager
    def connection(self):
        with psycopg.connect(self.dsn, row_factory=dict_row, connect_timeout=5) as c:
            role = c.execute("""SELECT rolsuper,rolbypassrls,rolcreatedb,rolcreaterole,rolreplication,
                pg_has_role(current_user,'brainhub_owner','MEMBER') AS owner_member,
                pg_has_role(current_user,'brainhub_app','MEMBER') AS app_member,
                pg_has_role(current_user,'brainhub_auth','MEMBER') AS auth_member,
                pg_has_role(current_user,'brainhub_task_worker','MEMBER') AS task_member,
                pg_has_role(current_user,'brainhub_archive_worker','MEMBER') AS archive_member FROM pg_roles WHERE rolname=current_user""").fetchone()
            if (
                not role
                or not role["archive_member"]
                or any(v for k, v in role.items() if k != "archive_member")
            ):
                raise RuntimeError("Unsafe archive worker database role")
            c.execute("SET LOCAL ROLE brainhub_archive_worker")
            c.execute("SET LOCAL statement_timeout='10s'")
            yield c

    def claim(self):
        with self.connection() as c:
            c.execute(
                "UPDATE brainhub.archive_jobs SET status='failed',error_code='ATTEMPTS_EXHAUSTED',lease_token=NULL,lease_expires_at=NULL,finished_at=now() WHERE ((status='running' AND lease_expires_at<now()) OR status='queued') AND attempt>=max_attempts"
            )
            row = c.execute(
                "SELECT * FROM brainhub.archive_jobs WHERE (status='queued' AND available_at<=now() OR status='running' AND lease_expires_at<now()) AND attempt<max_attempts ORDER BY resource_version,created_at FOR UPDATE SKIP LOCKED LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return c.execute(
                "UPDATE brainhub.archive_jobs SET status='running',attempt=attempt+1,lease_token=%s,lease_expires_at=now()+interval '90 seconds' WHERE id=%s RETURNING *",
                (uuid4(), row["id"]),
            ).fetchone()

    def run_once(self):
        row = self.claim()
        if not row:
            return None
        try:
            with directory_lock(self.archive.root), self.connection() as c:
                if not c.execute("SELECT pg_try_advisory_xact_lock(81362002) AS ok").fetchone()[
                    "ok"
                ]:
                    raise RuntimeError("ARCHIVE_WRITER_BUSY")
                # Authorization phases: Outbox snapshot enqueue, before generation, before commit.
                locked = c.execute(
                    "SELECT *,brainhub.archive_authorized(id) AS authorized FROM brainhub.archive_jobs WHERE id=%s AND lease_token=%s AND lease_expires_at>now() AND status='running' FOR UPDATE",
                    (row["id"], row["lease_token"]),
                ).fetchone()
                if not locked:
                    return "lease_lost"
                if not locked["authorized"]:
                    c.execute(
                        "UPDATE brainhub.archive_jobs SET status='cancelled',error_code='AUTHORITY_REVOKED',lease_token=NULL,lease_expires_at=NULL,finished_at=now() WHERE id=%s",
                        (row["id"],),
                    )
                    return "cancelled"
                # Local writes contain only this immutable published snapshot. No remote URLs.
                if not c.execute(
                    "SELECT brainhub.archive_authorize_locked(%s) AS ok", (row["id"],)
                ).fetchone()["ok"]:
                    raise RuntimeError("ARCHIVE_AUTHORITY_REVOKED")
                result = self.archive.write_locked(locked)
                # statement_timestamp prevents a transaction-start clock from hiding an expired lease.
                changed = c.execute(
                    "UPDATE brainhub.archive_jobs SET status='succeeded',bundle_sha256=%s,commit_oid=%s,lease_token=NULL,lease_expires_at=NULL,finished_at=now() WHERE id=%s AND lease_token=%s AND lease_expires_at>statement_timestamp() AND brainhub.archive_authorized(id) RETURNING id",
                    (result["bundle_sha256"], result["commit_oid"], row["id"], row["lease_token"]),
                ).fetchone()
                if not changed:
                    raise RuntimeError("ARCHIVE_FINAL_AUTHORIZATION_FAILED")
            return "succeeded"
        except Exception:
            # Fresh transaction after a DB or local Git failure. Never log paths/content/DSN.
            with self.connection() as c:
                failed = c.execute(
                    "UPDATE brainhub.archive_jobs SET status=CASE WHEN attempt>=max_attempts THEN 'failed' ELSE 'queued' END,error_code='LOCAL_ARCHIVE_FAILED',lease_token=NULL,lease_expires_at=NULL,available_at=now()+interval '30 seconds',finished_at=CASE WHEN attempt>=max_attempts THEN now() ELSE NULL END WHERE id=%s AND lease_token=%s AND status='running' AND lease_expires_at>now() RETURNING status",
                    (row["id"], row["lease_token"]),
                ).fetchone()
            return (
                "lease_lost"
                if not failed
                else ("retrying" if failed["status"] == "queued" else "failed")
            )


def main():
    parser = argparse.ArgumentParser(
        description="Consume published Outbox into a dedicated LOCAL Git archive; never push"
    )
    parser.add_argument("--root", required=True)
    parser.add_argument("--confirm-local-archive", action="store_true")
    args = parser.parse_args()
    if not args.confirm_local_archive:
        parser.error("--confirm-local-archive required")
    try:
        print(ArchiveWorker(os.environ["BRAINHUB_ARCHIVE_DSN"], args.root).run_once() or "idle")
    except Exception:
        print("Archive worker failed (diagnostics redacted)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
