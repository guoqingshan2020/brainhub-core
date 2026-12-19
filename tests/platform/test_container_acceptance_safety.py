"""Container harness safety tests: fake Docker only, no services or real data."""

import json
from types import SimpleNamespace

import pytest

from test_service_scripts import load


@pytest.fixture
def harness():
    module = load("container_upload_acceptance")
    return module, module.ContainerAcceptance(SimpleNamespace(), "fictional")


def result(code=0, value=None, error=""):
    return SimpleNamespace(returncode=code, stdout=json.dumps(value), stderr=error)


def test_launch_is_cached_labelled_and_without_shell(harness, monkeypatch):
    module, fixture = harness
    calls = []
    monkeypatch.setattr(
        module.subprocess, "run", lambda command, **kw: calls.append((command, kw)) or result()
    )
    fixture.run(fixture.api, "--network", "none", "fictional-image")
    command, options = calls[0]
    assert command[:5] == ["wsl.exe", "-d", "DevHub-Ubuntu", "--", "docker"]
    assert command[5:12] == [
        "run",
        "--pull",
        "never",
        "--name",
        fixture.api,
        "--label",
        fixture.label,
    ]
    assert "shell" not in options


def test_foreign_name_cannot_be_launched(harness):
    _, fixture = harness
    with pytest.raises(RuntimeError, match="ACCEPTANCE_NAME_INVALID"):
        fixture.run("existing-business-api", "fictional")
    assert fixture.containers == []


@pytest.mark.parametrize("kind", ["container", "volume"])
def test_foreign_labels_prevent_cleanup(harness, monkeypatch, kind):
    _, fixture = harness
    name = fixture.stem + "-resource"
    (fixture.containers if kind == "container" else fixture.volumes).append(name)
    calls = []

    def docker(*args, **kw):
        calls.append(args)
        return result(value=[{"Config": {"Labels": {}}, "Labels": {}}])

    monkeypatch.setattr(fixture, "docker", docker)
    with pytest.raises(RuntimeError, match="ACCEPTANCE_RESOURCE_CLEANUP_INCOMPLETE"):
        fixture.cleanup()
    assert calls == [(kind, "inspect", name)]


def test_daemon_failure_is_not_successful_cleanup(harness, monkeypatch):
    _, fixture = harness
    fixture.containers.append(fixture.api)
    monkeypatch.setattr(fixture, "docker", lambda *a, **kw: result(1, error="daemon unavailable"))
    with pytest.raises(RuntimeError, match="ACCEPTANCE_RESOURCE_CLEANUP_INCOMPLETE"):
        fixture.cleanup()


def test_missing_resource_is_already_clean(harness, monkeypatch):
    _, fixture = harness
    fixture.containers.append(fixture.api)
    monkeypatch.setattr(fixture, "docker", lambda *a, **kw: result(1, error="No such container"))
    fixture.cleanup()


def test_cleanup_orders_owned_containers_before_volumes(harness, monkeypatch):
    _, fixture = harness
    fixture.containers.extend([fixture.api, fixture.scanner])
    volume = fixture.stem + "-objects"
    fixture.volumes.append(volume)
    calls = []
    labels = {"com.brainhub.acceptance": fixture.run_id}

    def docker(*args, **kw):
        calls.append(args)
        return result(value=[{"Config": {"Labels": labels}, "Labels": labels}])

    monkeypatch.setattr(fixture, "docker", docker)
    fixture.cleanup()
    assert [a for a in calls if a[1] == "rm"] == [
        ("container", "rm", "--force", fixture.scanner),
        ("container", "rm", "--force", fixture.api),
        ("volume", "rm", volume),
    ]


def test_scanner_stop_rejects_foreign_identity(harness, monkeypatch):
    _, fixture = harness
    monkeypatch.setattr(fixture, "inspect", lambda name: {"Config": {"Labels": {}}})
    monkeypatch.setattr(fixture, "docker", lambda *a, **kw: pytest.fail("must not stop"))
    with pytest.raises(RuntimeError, match="ACCEPTANCE_SCANNER_IDENTITY_MISMATCH"):
        fixture.stop_test_scanner()


def test_command_error_does_not_echo_sensitive_stderr(harness, monkeypatch):
    module, fixture = harness
    monkeypatch.setattr(
        module.subprocess, "run", lambda *a, **kw: result(1, error="fictional-sensitive-value")
    )
    with pytest.raises(RuntimeError) as caught:
        fixture.docker("inspect", fixture.api)
    assert str(caught.value) == "CONTAINER_ACCEPTANCE_COMMAND_FAILED"


def test_failed_setup_cleans_owned_resources_and_temporary_env(harness, monkeypatch, tmp_path):
    module, fixture = harness
    monkeypatch.setattr(module, "ROOT", tmp_path)
    directory = tmp_path / ".local" / "services"
    directory.mkdir(parents=True)
    cleaned = []

    def setup(path):
        (path / "api.env").write_text("FICTIONAL=temporary", encoding="utf-8")
        raise RuntimeError("FICTIONAL_SETUP_FAILURE")

    monkeypatch.setattr(fixture, "setup", setup)
    monkeypatch.setattr(fixture, "cleanup", lambda: cleaned.append(True))
    with pytest.raises(RuntimeError, match="FICTIONAL_SETUP_FAILURE"):
        with fixture.provision():
            pytest.fail("failed setup must not yield")
    assert cleaned == [True]
    assert list(directory.iterdir()) == []
