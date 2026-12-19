"""Only temporary files and fictional weights; never downloads test models."""

from hashlib import sha256
from io import BytesIO
from types import SimpleNamespace
import pytest
from scripts import prepare_local_embedding as prepare


@pytest.fixture
def data(monkeypatch):
    payload = b"fictional model bytes"
    monkeypatch.setattr(prepare, "FILES", {"fixture.onnx": sha256(payload).hexdigest()})
    monkeypatch.setattr(prepare, "SIZES", {"fixture.onnx": len(payload)})
    monkeypatch.setattr(
        prepare, "SOURCES", {"official": {"fixture.onnx": "https://fictional.invalid/public"}}
    )
    return payload


def test_verified_files_are_installed_atomically(tmp_path, data):
    calls = []

    def open_file(url, **kw):
        calls.append(url)
        return BytesIO(data)

    result = prepare.prepare(tmp_path, opener=SimpleNamespace(open=open_file))
    assert result == {"prepared": True, "files_verified": 1, "business_data_used": False}
    assert (tmp_path / "fixture.onnx").read_bytes() == data
    assert not list(tmp_path.glob("*.partial"))
    assert calls == ["https://fictional.invalid/public"]


def test_valid_local_files_do_not_trigger_http(tmp_path, data):
    (tmp_path / "fixture.onnx").write_bytes(data)
    opener = SimpleNamespace(open=lambda *a, **k: pytest.fail("No HTTP for verified files"))
    assert prepare.prepare(tmp_path, opener=opener)["prepared"]


@pytest.mark.parametrize("payload", [b"corrupted model bytes", b"x" * 500, b"short"])
def test_integrity_failure_cleans_partial_and_preserves_existing(tmp_path, data, payload):
    target = tmp_path / "fixture.onnx"
    target.write_bytes(b"old data")
    with pytest.raises(ValueError):
        prepare.prepare(tmp_path, opener=SimpleNamespace(open=lambda *a, **k: BytesIO(payload)))
    assert target.read_bytes() == b"old data"
    assert not list(tmp_path.glob("*.partial"))


def test_arbitrary_download_sources_are_forbidden(tmp_path, data):
    with pytest.raises(ValueError, match="PUBLIC_MODEL_PREPARATION_REJECTED"):
        prepare.prepare(tmp_path, "http://fictional.invalid")


def test_download_requires_confirmation(monkeypatch):
    monkeypatch.setattr("sys.argv", ["prepare_local_embedding.py"])
    monkeypatch.setattr(prepare, "prepare", lambda *a: pytest.fail("No implicit download"))
    with pytest.raises(SystemExit) as failure:
        prepare.main()
    assert failure.value.code == 2


def test_error_output_does_not_leak_details(monkeypatch, capsys):
    monkeypatch.setattr("sys.argv", ["prepare_local_embedding.py", "--confirm-public-download"])

    def fail(*a):
        raise RuntimeError("fictional private local path and key")

    monkeypatch.setattr(prepare, "prepare", fail)
    assert prepare.main() == 1
    assert "fictional private" not in capsys.readouterr().out
