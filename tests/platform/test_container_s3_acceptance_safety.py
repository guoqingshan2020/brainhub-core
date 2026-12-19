"""S3 fixture lifecycle tests: no Docker, MinIO or real credentials."""

from types import SimpleNamespace

import pytest

from test_service_scripts import ROOT, load


@pytest.fixture
def module(monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    return load("container_s3_acceptance")


def test_storage_mounts_only_application_keys_and_loopback(module, tmp_path, monkeypatch):
    monkeypatch.setattr(module, "ROOT", tmp_path)
    directory = tmp_path / ".local/services"
    directory.mkdir(parents=True)
    for name in ("minio_user", "minio_password", "minio_app_user", "minio_app_password"):
        (directory / name).write_text("fictional-" + name, encoding="ascii")
    temporary = tmp_path / "temporary"
    temporary.mkdir()
    fixture = module.NativeS3Acceptance(None, None)
    monkeypatch.setattr(fixture, "translated", lambda path: path.as_posix())
    monkeypatch.setattr(module, "build_bundle", lambda path: path.mkdir())
    monkeypatch.setattr(
        module, "sdk_mount_args", lambda *args: ["--mount", "fictional-readonly-sdk"]
    )
    environment, args = fixture.storage_configuration(temporary)
    assert environment["BRAINHUB_S3_ENDPOINT"] == "http://127.0.0.1:19000"
    assert environment["BRAINHUB_STORAGE_BACKEND"] == "s3"
    assert environment["PYTHONPATH"] == "/acceptance-src:/offline-sdk"
    assert set(p.name for p in temporary.iterdir()) == {
        "sdk",
        "minio_app_user",
        "minio_app_password",
    }
    assert not any(
        "dst=/run/secrets/minio_user" in arg or "dst=/run/secrets/minio_password" in arg
        for arg in args
    )
    for arg in args:
        if arg.startswith("type=bind"):
            assert arg.endswith(",readonly")
    assert not any("fictional-minio" in arg for arg in args)


def test_native_fixture_does_not_start_tunnel_for_foreign_container(module, monkeypatch):
    fixture = module.NativeS3Acceptance(None, None)
    monkeypatch.setattr(fixture, "inspect", lambda *a: {"Config": {"Labels": {}}})
    monkeypatch.setattr(
        module.subprocess, "Popen", lambda *a, **kw: pytest.fail("must not execute")
    )
    with pytest.raises(RuntimeError, match="S3_TUNNEL_CONTAINER_IDENTITY_INVALID"):
        fixture.after_api_start()


def test_startup_timeout_fails_closed_without_stdout_or_stderr(module, monkeypatch):
    fixture = module.NativeS3Acceptance(None, None)
    monkeypatch.setattr(
        fixture,
        "inspect",
        lambda *a: {"Config": {"Labels": {"com.brainhub.acceptance": fixture.run_id}}},
    )
    calls = []

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(stdout="fictional-output-pipe", stdin="fictional-input-pipe")

    monkeypatch.setattr(module.subprocess, "Popen", popen)
    monkeypatch.setattr(
        module,
        "Peer",
        lambda *a, **kw: SimpleNamespace(
            ready=SimpleNamespace(wait=lambda seconds: False), run=lambda: None
        ),
    )
    with pytest.raises(RuntimeError, match="S3_TUNNEL_NOT_READY"):
        fixture.after_api_start()
    command, kwargs = calls[0]
    assert command[-6:] == ["exec", "-i", fixture.api, "python", "-u", "/acceptance-tunnel.py"]
    assert kwargs == {
        "stdin": module.subprocess.PIPE,
        "stdout": module.subprocess.PIPE,
        "stderr": module.subprocess.DEVNULL,
    }
    assert "--publish" not in command and "--env" not in command


def test_cleanup_removes_containers_before_closing_tunnel(module, monkeypatch):
    fixture = module.NativeS3Acceptance(None, None)
    events = []
    monkeypatch.setattr(
        module.ContainerAcceptance, "cleanup", lambda *a: events.append("containers")
    )
    fixture.tunnel_peer = SimpleNamespace(stop=lambda: events.append("sockets"))
    fixture.tunnel_process = SimpleNamespace(
        wait=lambda timeout: events.append("wait"), stdin=None, stdout=None
    )
    fixture.tunnel_thread = SimpleNamespace(
        join=lambda timeout: events.append("join"), is_alive=lambda: False
    )
    fixture.cleanup()
    assert events == ["containers", "sockets", "wait", "join"]


def test_cleanup_failure_is_not_hidden_by_successful_tunnel_shutdown(module, monkeypatch):
    fixture = module.NativeS3Acceptance(None, None)
    events = []

    def fail(*args):
        raise RuntimeError("FICTIONAL_CLEANUP_FAILURE")

    monkeypatch.setattr(module.ContainerAcceptance, "cleanup", fail)
    fixture.tunnel_peer = SimpleNamespace(stop=lambda: events.append("sockets"))
    with pytest.raises(RuntimeError, match="FICTIONAL_CLEANUP_FAILURE"):
        fixture.cleanup()
    assert events == ["sockets"]


def test_stuck_tunnel_thread_is_not_reported_clean(module, monkeypatch):
    fixture = module.NativeS3Acceptance(None, None)
    monkeypatch.setattr(module.ContainerAcceptance, "cleanup", lambda *a: None)
    fixture.tunnel_thread = SimpleNamespace(join=lambda timeout: None, is_alive=lambda: True)
    with pytest.raises(RuntimeError, match="S3_TUNNEL_CLEANUP_UNVERIFIED"):
        fixture.cleanup()
