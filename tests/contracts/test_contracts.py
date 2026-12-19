import pytest

pytest.importorskip("fastapi")

from brainhub.api.contracts import AccountStatus, ActorContext, UserRole, page_params
from brainhub.api.contracts.states import (
    SUBMISSION_TRANSITIONS,
    TASK_TRANSITIONS,
    assert_transition_sequence,
)


def test_actor_context_requires_membership_and_active_account():
    actor = ActorContext("u1", frozenset({UserRole.USER}), frozenset({"ws1"}))
    assert actor.can_access_workspace("ws1")
    assert not actor.can_access_workspace("ws2")
    disabled = ActorContext(
        "u1", frozenset({UserRole.USER}), frozenset({"ws1"}), AccountStatus.DISABLED
    )
    assert not disabled.can_access_workspace("ws1")


def test_pagination_contract_is_bounded():
    assert page_params(20, "next") == {"limit": 20, "cursor": "next"}
    with pytest.raises(ValueError):
        page_params(0)
    with pytest.raises(ValueError):
        page_params(101)


def test_task_and_submission_sequences_are_explicit():
    assert_transition_sequence(
        TASK_TRANSITIONS,
        ["created", "queued", "preparing", "parsing", "failed", "queued"],
    )
    assert_transition_sequence(
        SUBMISSION_TRANSITIONS,
        ["pending_auto_check", "pending_review", "in_review", "approved"],
    )
    with pytest.raises(ValueError):
        assert_transition_sequence(SUBMISSION_TRANSITIONS, ["approved", "in_review"])


def test_checked_in_openapi_matches_actual_routes():
    import runpy
    from pathlib import Path

    import yaml

    pytest.importorskip("psycopg")
    root = Path(__file__).resolve().parents[2]
    exporter = runpy.run_path(str(root / "scripts" / "export_platform_contract.py"))
    stored = yaml.safe_load(
        (root / "docs/api/openapi-v3-contract.yaml").read_text(encoding="utf-8")
    )
    assert stored == exporter["export_schema"]()


def test_deployment_yaml_has_no_duplicate_keys_or_live_vault_mounts():
    from pathlib import Path

    import yaml

    class UniqueKeysLoader(yaml.SafeLoader):
        pass

    def mapping(loader, node):
        result = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node)
            assert key not in result, f"Duplicate deployment key: {key}"
            result[key] = loader.construct_object(value_node)
        return result

    UniqueKeysLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, mapping)
    root = Path(__file__).resolve().parents[2]
    config = yaml.load(
        (root / "deploy/compose.yaml").read_text(encoding="utf-8"), Loader=UniqueKeysLoader
    )
    for name in ("api", "worker"):
        service = config["services"][name]
        assert service["read_only"] is True
        assert service["volumes"] == ["brainhub_objects:/objects"]
        assert service["cap_drop"] == ["ALL"]
    assert "BRAINHUB_MIGRATION_DSN" not in config["services"]["worker"]["environment"]

    standalone = yaml.load(
        (root / "deploy/compose.local-services.yaml").read_text(encoding="utf-8"),
        Loader=UniqueKeysLoader,
    )
    overlay = yaml.load(
        (root / "deploy/compose.platform-services.yaml").read_text(encoding="utf-8"),
        Loader=UniqueKeysLoader,
    )
    for service in standalone["services"].values():
        assert all(port.startswith("127.0.0.1:") for port in service.get("ports", []))
    for name in ("ollama", "clamav"):
        assert overlay["services"][name]["network_mode"] == "service:api"
        assert not overlay["services"][name].get("ports")
    assert overlay["services"]["api"]["environment"]["BRAINHUB_AV_MODE"] == "required"
