"""Offline SDK bundling safety tests, using synthetic package sources only."""

from contextlib import contextmanager
import json
from types import SimpleNamespace

import pytest

from test_service_scripts import ROOT, load


@pytest.fixture
def sdk(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT / "scripts"))
    module = load("container_s3_sdk")
    source = tmp_path / "sources"
    source.mkdir()
    paths = {}
    for name in module.PACKAGES:
        path = source / name
        if name == "six":
            path = source / "six.py"
            path.write_text("# fictional pure module", encoding="utf-8")
        else:
            path.mkdir()
            (path / "__init__.py").write_text("# fictional package", encoding="utf-8")
        paths[name] = path
    monkeypatch.setattr(module, "source_path", lambda name: paths[name])
    monkeypatch.setattr(module.importlib.metadata, "version", lambda name: "0.0.0-fixture")
    return module, paths, tmp_path / "bundle"


def test_bundle_only_copies_allowlisted_packages_and_data(sdk):
    module, sources, target = sdk
    (sources["botocore"] / "data").mkdir()
    (sources["botocore"] / "data/s3.json.gz").write_bytes(b"fictional-model-data")
    (sources["boto3"].parent / "unrelated-secret.env").write_text(
        "fictional-secret", encoding="utf-8"
    )
    manifest = module.build_bundle(target)
    assert set(manifest["packages"]) == set(module.PACKAGES)
    assert (target / "six.py").is_file()
    assert not (target / "six" / "six.py").exists()
    assert (target / "botocore/data/s3.json.gz").read_bytes() == b"fictional-model-data"
    assert not (target / "unrelated-secret.env").exists()
    assert "sources" not in json.dumps(manifest)
    module.verify_bundle(target)


def test_bytecode_is_not_exported(sdk):
    module, sources, target = sdk
    (sources["boto3"] / "__pycache__").mkdir()
    (sources["boto3"] / "__pycache__/fictional.pyc").write_bytes(b"fixture")
    (sources["boto3"] / "legacy.pyc").write_bytes(b"fixture")
    module.build_bundle(target)
    assert not list(target.rglob("*.pyc"))


@pytest.mark.parametrize("suffix", [".pyd", ".so", ".dll", ".dylib", ".exe"])
def test_native_extensions_are_not_copied(sdk, suffix):
    module, sources, target = sdk
    (sources["boto3"] / ("fictional" + suffix)).write_bytes(b"not-executable")
    with pytest.raises(RuntimeError, match="OFFLINE_SDK_NATIVE_CODE_REJECTED"):
        module.build_bundle(target)


@pytest.mark.parametrize("change", ["tamper", "extra", "missing"])
def test_modified_bundle_is_rejected(sdk, change):
    module, _, target = sdk
    module.build_bundle(target)
    path = target / "six.py"
    if change == "tamper":
        path.write_text("changed", encoding="utf-8")
    elif change == "extra":
        (target / "unexpected.env").write_text("fictional", encoding="utf-8")
    else:
        path.unlink()
    with pytest.raises(RuntimeError, match="OFFLINE_SDK_CONTENT_MISMATCH"):
        module.verify_bundle(target)


def test_module_layout_cannot_copy_entire_site_packages(sdk):
    module, sources, target = sdk
    sources["boto3"] = sources["six"]
    with pytest.raises(RuntimeError, match="OFFLINE_SDK_PACKAGE_LAYOUT_INVALID"):
        module.build_bundle(target)


def test_probe_is_networkless_nonroot_readonly_and_uses_cached_image(sdk):
    module, _, target = sdk
    module.build_bundle(target)
    calls = []
    fixture = SimpleNamespace(
        stem="fictional-acceptance",
        translated=lambda path: "/fictional/sdk",
        inspect=lambda name, kind: {"Id": "sha256:" + "a" * 64},
        run=lambda *args: calls.append(args),
    )
    module.probe(fixture, target)
    args = calls[0]
    assert args[args.index("--network") + 1] == "none"
    assert "--read-only" in args and "--rm" in args
    assert "--user" not in args  # retain cached image's non-root USER
    assert "type=bind,src=/fictional/sdk,dst=/offline-sdk,readonly" in args
    assert "PYTHONPATH=/offline-sdk" in args
    assert "AWS_EC2_METADATA_DISABLED=true" in args
    assert args[-3] == "sha256:" + "a" * 64
    assert "generate_presigned_url" in args[-1] and "operation_model" in args[-1]
    assert "os.geteuid()!=0" in args[-1]


def test_bundle_context_removes_partial_export_on_error(sdk, tmp_path, monkeypatch):
    module, sources, _ = sdk
    monkeypatch.setattr(module, "ROOT", tmp_path)
    directory = tmp_path / ".local/services"
    directory.mkdir(parents=True)
    (sources["boto3"] / "fictional.pyd").write_bytes(b"not-executable")
    with pytest.raises(RuntimeError, match="OFFLINE_SDK_NATIVE_CODE_REJECTED"):
        with module.temporary_bundle():
            pytest.fail("invalid bundle must not yield")
    assert list(directory.iterdir()) == []


def test_main_failure_is_redacted_and_cleans_containers(sdk, monkeypatch, capsys):
    module, _, target = sdk
    cleaned = []
    monkeypatch.setattr("sys.argv", ["container_s3_sdk.py", "--confirm-local-container-check"])
    monkeypatch.setattr(
        module,
        "ContainerAcceptance",
        lambda *a: SimpleNamespace(cleanup=lambda: cleaned.append(True)),
    )

    @contextmanager
    def bundle():
        try:
            yield target
        finally:
            assert cleaned == [True]  # stop/remove before deleting bind-mounted files

    def fail(*a):
        raise RuntimeError("fictional-sensitive-diagnostic")

    monkeypatch.setattr(module, "temporary_bundle", bundle)
    monkeypatch.setattr(module, "probe", fail)
    assert module.main() == 1
    assert cleaned == [True]
    assert (
        capsys.readouterr().out
        == '{"ready": false, "code": "OFFLINE_CONTAINER_SDK_CHECK_FAILED"}\n'
    )


def test_confirmation_required_before_any_copy_or_docker(sdk, monkeypatch):
    module, _, _ = sdk
    monkeypatch.setattr("sys.argv", ["container_s3_sdk.py"])
    monkeypatch.setattr(module, "temporary_bundle", lambda: pytest.fail("must not run"))
    with pytest.raises(SystemExit):
        module.main()


@pytest.mark.parametrize("filename", ["unrelated.env", "boto3/native.pyd", "boto3/cache.pyc"])
def test_rewritten_manifest_cannot_include_nonallowlisted_content(sdk, filename):
    import hashlib

    module, _, target = sdk
    module.build_bundle(target)
    data = b"fictional"
    (target / filename).write_bytes(data)
    path = target / "bundle-manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["files"][filename] = hashlib.sha256(data).hexdigest()
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RuntimeError, match="OFFLINE_SDK_MANIFEST_INVALID"):
        module.verify_bundle(target)
