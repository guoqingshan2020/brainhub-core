import argparse
import os
from pathlib import Path

from brainhub.platform.exporting import archive_bundle
from brainhub.platform.knowledge_service import KnowledgeService
from brainhub.platform.security import token_hash
from brainhub.platform.settings import PlatformSettings


def archive_root(root, vault):
    root, vault = Path(root).resolve(), Path(vault).resolve()
    if root == vault or vault in root.parents:
        raise ValueError("Use a separate archive staging directory, not the live Vault tree")
    return root


def main():
    parser = argparse.ArgumentParser(
        description="Stage a published DB revision in a separate local archive (never push)"
    )
    parser.add_argument("--workspace", required=True)
    parser.add_argument("--card", required=True)
    parser.add_argument("--root", required=True)
    parser.add_argument("--confirm", action="store_true")
    args = parser.parse_args()
    if not args.confirm:
        parser.error("--confirm is required")
    from uuid import UUID

    workspace, card = UUID(args.workspace), UUID(args.card)
    try:
        root = archive_root(
            args.root,
            os.environ.get("BRAINHUB_VAULT_PATH")
            or Path(__file__).resolve().parents[2] / "brainhub-vault",
        )
    except ValueError as exc:
        parser.error(str(exc))
    try:
        service = KnowledgeService(PlatformSettings.from_environment())
        export = service.export_revision(
            token_hash(os.environ["BRAINHUB_ARCHIVE_TOKEN"]), workspace, card
        )
        result = archive_bundle(export, root)
    except Exception:
        print("Archive staging failed; diagnostics redacted.")
        return 1
    print("Local archive staged; no Git command or network synchronization was executed.")
    print("Bundle checksum:", result["bundle_sha256"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
