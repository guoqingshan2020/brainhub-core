"""Synthetic temporary state only; never stops or starts an actual service."""

import hashlib
import json
import os
import subprocess

import pytest

from brainhub.platform.native_minio import ServiceRefusal, lifecycle_lock, validate_record
from test_service_scripts import load


@pytest.fixture
def guard(tmp_path, monkeypatch):
    module = load("guard_native_minio")
    binary = tmp_path / "fixture-minio.exe"
    binary.write_bytes(b"fictional executable fixture; never executed")
    (tmp_path / "minio-data").mkdir()
    for name in ("minio_user", "minio_password"):
        (tmp_path / name).write_text("fictional-test-only", encoding="utf-8")
    record = {
        "pid": 12345,
        "binary": str(binary),
        "data": str(tmp_path / "minio-data"),
        "binary_sha256": hashlib.sha256(binary.read_bytes()).hexdigest(),
        "started_at_epoch": 900.0,
    }
    (tmp_path / "minio-process.json").write_text(json.dumps(record), encoding="utf-8")
    process = [None]
    monkeypatch.setattr(module, "query_process", lambda pid: process[0])
    monkeypatch.setattr(module, "readiness", lambda: True)
    monkeypatch.setattr(module, "ports_free", lambda: True)
    monkeypatch.setattr(module.time, "time", lambda: 1000.0)
    return module, tmp_path, binary, record, process


def alive(record):
    return {
        "pid": record["pid"],
        "binary": record["binary"],
        "created": record["started_at_epoch"],
        "argv": [
            record["binary"],
            "server",
            record["data"],
            "--address",
            "127.0.0.1:19000",
            "--console-address",
            "127.0.0.1:19001",
        ],
    }


def test_guard_live_instance_is_noop_and_unhealthy_is_never_killed(guard, monkeypatch):
    module, directory, binary, record, process = guard
    process[0] = alive(record)

    def launch(binary):
        pytest.fail("must not launch another process")

    assert module.evaluate(directory, binary, recover=True, launch=launch) == "healthy"
    monkeypatch.setattr(module, "readiness", lambda: False)
    assert (
        module.evaluate(directory, binary, recover=True, launch=launch)
        == "SERVICE_RUNNING_NOT_READY"
    )
    assert not (directory / "minio-recovery-attempts.json").exists()


def test_recovery_is_explicit_and_maintenance_suppresses_it(guard):
    module, directory, binary, _, _ = guard
    assert module.evaluate(directory, binary) == "SERVICE_STOPPED"
    (directory / "minio-maintenance").touch()
    assert module.evaluate(directory, binary, recover=True) == "maintenance"
    assert not (directory / "minio-recovery-attempts.json").exists()


def test_dead_instance_recovers_once_with_same_private_handle(guard):
    module, directory, binary, record, process = guard
    calls = []

    def launch(approved):
        assert approved == binary
        calls.append(approved)
        updated = dict(record, pid=23456, started_at_epoch=1000.0)
        (directory / "minio-process.json").write_text(json.dumps(updated), encoding="utf-8")
        process[0] = alive(updated)
        return 0

    assert module.evaluate(directory, binary, recover=True, launch=launch) == "recovered"
    assert module.evaluate(directory, binary, recover=True, launch=launch) == "healthy"
    assert len(calls) == 1
    assert json.loads((directory / "minio-recovery-attempts.json").read_text()) == [1000.0]


@pytest.mark.parametrize("attempts", [[101, 200, 300], [970]])
def test_recovery_has_window_and_cooldown_limits(guard, attempts):
    module, directory, binary, _, _ = guard
    (directory / "minio-recovery-attempts.json").write_text(json.dumps(attempts))
    with pytest.raises(ServiceRefusal, match="RATE_LIMITED"):
        module.evaluate(directory, binary, recover=True)


@pytest.mark.parametrize("attempts", [[1001_000], ["private-text"], {"bad": True}])
def test_invalid_budget_cannot_reset_limits(guard, attempts):
    module, directory, binary, _, _ = guard
    (directory / "minio-recovery-attempts.json").write_text(json.dumps(attempts))
    with pytest.raises(ServiceRefusal, match="STATE_INVALID"):
        module.evaluate(directory, binary, recover=True)


def test_failure_reserves_attempt_and_cannot_loop(guard):
    module, directory, binary, _, _ = guard
    with pytest.raises(ServiceRefusal, match="RECOVERY_FAILED"):
        module.evaluate(directory, binary, recover=True, launch=lambda binary: 1)
    assert json.loads((directory / "minio-recovery-attempts.json").read_text()) == [1000.0]
    with pytest.raises(ServiceRefusal, match="RATE_LIMITED"):
        module.evaluate(directory, binary, recover=True)


def test_launcher_success_does_not_hide_immediate_exit(guard):
    module, directory, binary, _, _ = guard
    with pytest.raises(ServiceRefusal, match="RECOVERY_FAILED"):
        module.evaluate(directory, binary, recover=True, launch=lambda binary: 0)


def test_port_conflict_and_missing_secrets_never_bootstrap(guard, monkeypatch):
    module, directory, binary, _, _ = guard
    monkeypatch.setattr(module, "ports_free", lambda: False)
    with pytest.raises(ServiceRefusal, match="PORT_CONFLICT"):
        module.evaluate(directory, binary, recover=True)
    monkeypatch.setattr(module, "ports_free", lambda: True)
    (directory / "minio_password").unlink()
    with pytest.raises(ServiceRefusal, match="CREDENTIAL_FILES_REQUIRED"):
        module.evaluate(directory, binary, recover=True)
    assert not (directory / "minio-recovery-attempts.json").exists()


@pytest.mark.parametrize(
    "field,value", [("pid", True), ("data", "unapproved"), ("binary_sha256", "bad")]
)
def test_corrupt_handle_is_refused_before_process_query(guard, monkeypatch, field, value):
    module, directory, binary, record, _ = guard
    record[field] = value
    (directory / "minio-process.json").write_text(json.dumps(record))
    monkeypatch.setattr(module, "query_process", lambda pid: pytest.fail("untrusted PID query"))
    with pytest.raises(ServiceRefusal, match="IDENTITY_MISMATCH"):
        module.evaluate(directory, binary, recover=True)


@pytest.mark.parametrize("change", ["pid", "created", "args", "binary"])
def test_reused_pid_or_command_mismatch_is_never_touched(guard, change):
    _, directory, binary, record, _ = guard
    process = alive(record)
    if change == "pid":
        process["pid"] = 999
    elif change == "created":
        process["created"] = 999
    elif change == "args":
        process["argv"][-1] = "0.0.0.0:19001"
    else:
        process["binary"] = str(directory / "unapproved.exe")
    with pytest.raises(ServiceRefusal, match="IDENTITY_MISMATCH"):
        validate_record(record, directory, binary, record["binary_sha256"], process)


@pytest.mark.skipif(os.name != "nt", reason="Windows service lifecycle lock")
def test_lifecycle_lock_rejects_another_opener(tmp_path):
    with lifecycle_lock(tmp_path):
        with pytest.raises(ServiceRefusal, match="LOCK_BUSY"):
            with lifecycle_lock(tmp_path):
                pytest.fail("concurrent lifecycle operation")
    with lifecycle_lock(tmp_path):
        pass


@pytest.mark.skipif(os.name != "nt", reason="Windows cross-runtime locking")
def test_powershell_stop_lock_cannot_overlap_guard(tmp_path):
    lock = str(tmp_path / "minio-lifecycle.lock").replace("'", "''")
    code = (
        f"try {{$f=[IO.File]::Open('{lock}',[IO.FileMode]::OpenOrCreate,"
        "[IO.FileAccess]::ReadWrite,[IO.FileShare]::None); $f.Dispose(); exit 2}"
        " catch {exit 0}"
    )
    with lifecycle_lock(tmp_path):
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
            capture_output=True,
            timeout=10,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        assert result.returncode == 0


@pytest.mark.skipif(os.name != "nt", reason="Windows command line parser")
def test_process_command_line_parser_preserves_exact_quoted_paths():
    from brainhub.platform.native_minio import command_argv

    args = [r"C:\fictional program\minio.exe", "server", r"C:\fictional data\store"]
    assert command_argv(subprocess.list2cmdline(args)) == args


def test_launcher_does_not_pass_unrelated_credentials_to_service(monkeypatch):
    module = load("start_native_minio")
    monkeypatch.setenv("BRAINHUB_PLATFORM_DSN", "fictional-private-database")
    monkeypatch.setenv("NEXUS_PASSWORD", "fictional-registry-password")
    monkeypatch.setenv("OLLAMA_LOCAL_API_KEY", "fictional-model-key")
    monkeypatch.setenv("MINIO_ROOT_PASSWORD", "unapproved-caller-value")
    monkeypatch.setenv("SystemRoot", "fictional-system-root")
    environment = module.service_environment()
    for key in (
        "BRAINHUB_PLATFORM_DSN",
        "NEXUS_PASSWORD",
        "OLLAMA_LOCAL_API_KEY",
        "MINIO_ROOT_PASSWORD",
    ):
        assert key not in environment
    assert (
        next(value for key, value in environment.items() if key.lower() == "systemroot")
        == "fictional-system-root"
    )
