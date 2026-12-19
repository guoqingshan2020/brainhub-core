"""Offline deployment guards, synthetic secrets in temporary directories only."""

import copy
from pathlib import Path

import pytest
import yaml

from test_service_scripts import load

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def module():
    return load("check_platform_storage_config")


@pytest.fixture
def layout():
    return yaml.safe_load(
        (ROOT / "deploy/compose.platform-services.yaml").read_text(encoding="utf-8")
    )


@pytest.fixture
def secrets_dir(tmp_path):
    for name in ("minio_user", "minio_password", "minio_app_user", "minio_app_password"):
        (tmp_path / name).write_text("fictional-" + name, encoding="ascii")
    return tmp_path


def test_tracked_overlay_separates_root_and_runtime(module, layout):
    module.check_layout(layout)
    for name in ("api", "worker"):
        env = layout["services"][name]["environment"]
        assert env["BRAINHUB_S3_BUCKET"] == "${BRAINHUB_S3_BUCKET:-brainhub-private}"
        # Keep existing storage selection, no implicit business migration.
        assert env["BRAINHUB_STORAGE_BACKEND"] == "${BRAINHUB_STORAGE_BACKEND:-local}"
    base = yaml.safe_load((ROOT / "deploy/compose.yaml").read_text(encoding="utf-8"))
    for name in ("api", "worker"):
        assert not base["services"][name].get("secrets")


@pytest.mark.parametrize("service", ["api", "worker"])
def test_root_mount_regression_rejected(module, layout, service):
    layout["services"][service]["secrets"] = ["minio_user", "minio_password"]
    with pytest.raises(module.PreflightError, match="APPLICATION_SECRET_MOUNTS_INVALID"):
        module.check_layout(layout)


@pytest.mark.parametrize(
    "field,value",
    [
        ("BRAINHUB_S3_ACCESS_KEY_FILE", "/run/secrets/minio_user"),
        ("BRAINHUB_S3_SECRET_KEY_FILE", "/run/secrets/minio_password"),
        ("BRAINHUB_S3_ENDPOINT", "http://external.invalid:9000"),
    ],
)
def test_runtime_storage_regression_rejected(module, layout, field, value):
    layout["services"]["api"]["environment"][field] = value
    with pytest.raises(module.PreflightError, match="APPLICATION_STORAGE_CONFIG_INVALID"):
        module.check_layout(layout)


def test_other_service_cannot_receive_root_mount(module, layout):
    layout["services"]["unrelated"] = {"secrets": [{"source": "minio_user", "target": "innocent"}]}
    with pytest.raises(module.PreflightError, match="ADMIN_SECRET_EXPOSED_TO_APPLICATION"):
        module.check_layout(layout)


def test_app_secret_cannot_alias_root_source(module, layout):
    layout["secrets"]["minio_app_user"] = copy.deepcopy(layout["secrets"]["minio_user"])
    with pytest.raises(module.PreflightError, match="STORAGE_SECRET_SOURCE_INVALID"):
        module.check_layout(layout)


def test_independent_synthetic_credentials_pass(module, secrets_dir):
    module.check_files(secrets_dir)


@pytest.mark.parametrize("value", ["", "contains whitespace", "fictional-minio_user"])
def test_empty_malformed_or_root_identity_reuse_rejected(module, secrets_dir, value):
    (secrets_dir / "minio_app_user").write_text(value, encoding="ascii")
    with pytest.raises(module.PreflightError):
        module.check_files(secrets_dir)


def test_missing_application_identity_does_not_fall_back_to_root(module, secrets_dir):
    (secrets_dir / "minio_app_user").unlink()
    with pytest.raises(OSError):
        module.check_files(secrets_dir)


def test_hardlinked_secret_is_not_separate(module, secrets_dir):
    app = secrets_dir / "minio_app_user"
    app.unlink()
    app.hardlink_to(secrets_dir / "minio_user")
    with pytest.raises(module.PreflightError, match="STORAGE_SECRET_FILE_ALIAS"):
        module.check_files(secrets_dir)


def test_oversized_secret_rejected_before_read(module, secrets_dir):
    (secrets_dir / "minio_app_password").write_text("x" * 4097, encoding="ascii")
    with pytest.raises(module.PreflightError, match="STORAGE_SECRET_FILE_INVALID"):
        module.check_files(secrets_dir)


def test_cli_error_never_outputs_secret_or_exception(module, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["check_platform_storage_config.py", "--check-secret-files"])

    def fail(directory):
        raise OSError("fictional-sensitive-path-and-credential")

    monkeypatch.setattr(module, "check_files", fail)
    assert module.main() == 1
    assert (
        capsys.readouterr().out == '{"ready": false, "code": "STORAGE_PREFLIGHT_INPUT_INVALID"}\n'
    )


def test_cli_default_is_static_only(module, monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["check_platform_storage_config.py"])
    monkeypatch.setattr(module, "check_files", lambda path: pytest.fail("must not read secrets"))
    assert module.main() == 0
    output = capsys.readouterr().out
    assert '"secret_separation_checked": false' in output
    assert '"iam_verified": false' in output and '"container_s3_verified": false' in output
