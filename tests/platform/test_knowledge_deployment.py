"""Local deployment guards: fictional configuration and subprocesses only."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest


def load(name):
    source = Path(__file__).resolve().parents[2] / "scripts" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_only_additive_knowledge_tables_and_migration_history_can_change():
    module = load("upgrade_local_knowledge")
    before = {"books": {"count": 1, "sha256": "fixture"}, "schema_migrations": {"count": 22}}
    after = {**before, **{key: {"count": 0} for key in module.NEW_TABLES},
             "schema_migrations": {"count": 23}}
    assert module.preserved(before, after)
    assert not module.preserved(before, {**after, "books": {"count": 0}})
    assert not module.preserved(before, {key: value for key, value in after.items() if key != "books"})
    assert not module.preserved(before, {**after, "unexpected": {}})
    assert not module.preserved(before, before)


def test_upgrade_requires_explicit_confirmation_before_reading_state(monkeypatch):
    module = load("upgrade_local_knowledge")
    monkeypatch.setattr("sys.argv", ["upgrade_local_knowledge.py"])
    with pytest.raises(ValueError, match="confirmation"):
        module.main()


def test_database_tool_failure_never_echoes_private_output(monkeypatch):
    module = load("upgrade_local_knowledge")
    calls = []

    def run(command, **kwargs):
        calls.append((command, kwargs))
        return SimpleNamespace(returncode=1, stdout=b"fixture-private", stderr=b"fixture-private")

    monkeypatch.setattr(module.subprocess, "run", run)
    with pytest.raises(RuntimeError) as caught:
        module.tool(["pg_restore", "--list"], b"fixture-backup")
    assert "fixture-private" not in str(caught.value)
    assert calls[0][0][-3:] == ["deploy-postgres-1", "pg_restore", "--list"]
    assert "-i" in calls[0][0]
    assert "shell" not in calls[0][1]


def test_services_only_does_not_start_worker(tmp_path, monkeypatch):
    module = load("start_local_platform")
    monkeypatch.setattr(module, "LOGS", tmp_path)
    (tmp_path / "state.json").write_text("{}", encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["start_local_platform.py", "--services-only"])
    monkeypatch.setattr(module, "listening", lambda port: False)
    calls = []
    monkeypatch.setattr(module.subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(module.subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200, raising=False)
    monkeypatch.setattr(module.subprocess, "Popen", lambda args, **kwargs: calls.append((args, kwargs)))

    class Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(module.urllib.request, "urlopen", lambda *args, **kwargs: Response())
    module.main()
    assert [args[-1] for args, _ in calls] == ["api", "web"]
    assert all("shell" not in kwargs for _, kwargs in calls)
    assert all(kwargs["creationflags"] & module.subprocess.CREATE_NO_WINDOW for _, kwargs in calls)
