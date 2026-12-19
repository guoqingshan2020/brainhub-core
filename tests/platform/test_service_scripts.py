"""Deployment command isolation, using temporary settings and fake subprocesses only."""

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_runtime_overlay_never_rewrites_database_or_spawns_a_shell(tmp_path, monkeypatch):
    module = load("run_with_services")
    module.__file__ = str(tmp_path / "scripts" / "run_with_services.py")
    directory = tmp_path / ".local" / "services"
    directory.mkdir(parents=True)
    runtime = directory / "runtime.env"
    runtime.write_text("BRAINHUB_AV_MODE=required\n", encoding="utf-8")
    monkeypatch.setenv("BRAINHUB_PLATFORM_DSN", "fictional-database-setting")
    monkeypatch.setattr("sys.argv", ["run_with_services.py", "--", "fixture-command"])
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(module.subprocess, "run", run)
    assert module.main() == 0
    assert calls[0][0] == ["fixture-command"]
    assert calls[0][1]["env"]["BRAINHUB_PLATFORM_DSN"] == "fictional-database-setting"
    assert calls[0][1]["env"]["BRAINHUB_AV_MODE"] == "required"
    assert "shell" not in calls[0][1]
    runtime.write_text("BRAINHUB_PLATFORM_DSN=forbidden\n", encoding="utf-8")
    with pytest.raises(ValueError, match="UNSUPPORTED_SERVICE_SETTING"):
        module.main()
    assert len(calls) == 1


def test_scanner_starter_is_single_service_cached_digest_only(monkeypatch):
    module = load("start_clamav")
    monkeypatch.setattr("sys.argv", ["start_clamav.py", "--confirm-brainhub-only"])
    monkeypatch.setenv("BRAINHUB_CLAMAV_IMAGE", "example.invalid/security/clamav:latest")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="/synthetic/repo\n")

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(SystemExit):
        module.main()
    assert not calls
    monkeypatch.setenv(
        "BRAINHUB_CLAMAV_IMAGE", "example.invalid:5443/security/clamav@sha256:" + "a" * 64
    )
    assert module.main() == 0
    assert "\\" not in calls[0][-1]
    command = calls[-1]
    assert "brainhub-antivirus" in command
    assert command[-4:] == ["up", "-d", "--pull", "never"]
    assert any(value.endswith("/deploy/compose.clamav.yaml") for value in command)
    assert not any(value in command for value in ["login", "push", "down", "--build"])


@pytest.mark.parametrize(
    "code,expected",
    [
        ("SCANNER_UNAVAILABLE", "SCANNER_UNAVAILABLE"),
        ("SCANNER_SIGNATURES_STALE_OR_INVALID", "SCANNER_SIGNATURES_STALE_OR_INVALID"),
        ("fictional-private-diagnostic", "SCANNER_CHECK_FAILED"),
    ],
)
def test_readiness_scanner_fails_closed_without_echoing_diagnostics(monkeypatch, code, expected):
    from brainhub.platform.scanning import ScanRejected

    module = load("check_service_health")

    class Unavailable:
        def __init__(self, *args):
            pass

        def scan(self, data):
            raise ScanRejected(code)

    monkeypatch.setattr(module, "ClamScanner", Unavailable)
    result = module.check_clamav()
    assert result == {"service": "clamav", "ready": False, "code": expected}


def test_readiness_minio_never_uses_proxy_or_credentials(monkeypatch):
    module = load("check_service_health")

    class Ready:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def open(self, url, timeout):
            assert url == "http://127.0.0.1:19000/minio/health/ready" and timeout == 3
            return self

    def build(*handlers):
        assert handlers[0].proxies == {}
        assert isinstance(handlers[1], module.NoRedirect)
        return Ready()

    monkeypatch.setattr(module.urllib.request, "build_opener", build)
    assert module.check_minio() == {"service": "minio", "ready": True}


def test_readiness_checks_real_scan_gate_even_when_upload_scan_disabled(monkeypatch):
    module = load("check_service_health")
    monkeypatch.setenv("BRAINHUB_AV_MODE", "disabled")
    calls = []

    class Scanner:
        def __init__(self, *args):
            pass

        def scan(self, content):
            calls.append(content)
            return {"database_version": "12345", "signature_date": "fixture-date"}

    monkeypatch.setattr(module, "ClamScanner", Scanner)
    assert module.check_clamav() == {
        "service": "clamav",
        "ready": True,
        "database_version": "12345",
        "signature_date": "fixture-date",
    }
    assert calls == [b"Fictional local scanner readiness probe."]


def test_readiness_exit_code_and_no_raw_exception_output(monkeypatch, capsys):
    module = load("check_service_health")
    monkeypatch.setattr("sys.argv", ["check_service_health.py", "--service", "minio"])

    def fail(*args):
        raise RuntimeError("fictional-private-diagnostic")

    monkeypatch.setattr(module.urllib.request, "build_opener", fail)
    assert module.main() == 1
    output = capsys.readouterr().out
    assert "MINIO_NOT_READY" in output and "fictional-private-diagnostic" not in output


def test_scanner_starter_reads_only_ignored_local_image_pin(tmp_path, monkeypatch):
    module = load("start_clamav")
    module.__file__ = str(tmp_path / "scripts" / "start_clamav.py")
    monkeypatch.delenv("BRAINHUB_CLAMAV_IMAGE", raising=False)
    monkeypatch.setattr("sys.argv", ["start_clamav.py", "--confirm-brainhub-only"])
    directory = tmp_path / ".local" / "services"
    directory.mkdir(parents=True)
    pin = "example.invalid/fixture/clamav@sha256:" + "b" * 64
    image_file = directory / "clamav-image.txt"
    image_file.write_text(pin + "\n", encoding="utf-8")
    calls = []

    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=0, stdout="/synthetic/repo\n")

    monkeypatch.setattr(module.subprocess, "run", run)
    assert module.main() == 0
    assert "BRAINHUB_CLAMAV_IMAGE=" + pin in calls[-1]
    image_file.write_text("example.invalid/fixture/clamav:mutable", encoding="utf-8")
    calls.clear()
    with pytest.raises(SystemExit):
        module.main()
    assert not calls
