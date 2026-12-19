"""Export the opt-in platform's actual routes without database or network access."""

from pathlib import Path

import yaml

from brainhub.api.app import create_app


def export_schema() -> dict:
    # Only route/schema construction. No methods on this sentinel are called.
    schema = create_app(platform_service=object()).openapi()
    schema["info"]["description"] = (
        "Opt-in platform implementation candidate. PostgreSQL integration tests must pass "
        "before deployment. Default app remains health-only. No production Vault migration."
    )
    return schema


if __name__ == "__main__":
    destination = Path(__file__).resolve().parents[1] / "docs/api/openapi-v3-contract.yaml"
    destination.write_text(
        yaml.safe_dump(export_schema(), allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
