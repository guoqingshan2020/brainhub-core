"""Bootstrap a private bucket and bucket-scoped application identity on native MinIO.

Requires optional minio admin SDK only for local provisioning, never runtime.
All credentials are file/environment only; failures redact provider responses.
"""

import argparse
from uuid import uuid4

from start_native_minio import DIRECTORY, protect, secret_file


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--confirm-brainhub-only", action="store_true")
    args = parser.parse_args()
    if not args.confirm_brainhub_only:
        parser.error("Explicit BrainHub-only confirmation required")
    from minio import Minio, MinioAdmin
    from minio.credentials import StaticProvider
    from urllib3 import PoolManager, Timeout
    from io import BytesIO
    import urllib.request
    import urllib.error

    protect(DIRECTORY)
    user = (DIRECTORY / "minio_user").read_text(encoding="ascii").strip()
    password = (DIRECTORY / "minio_password").read_text(encoding="ascii").strip()
    http = PoolManager(timeout=Timeout(connect=3, read=15), retries=False)
    endpoint = "127.0.0.1:19000"
    bucket = "brainhub-private"
    root = Minio(endpoint, user, password, secure=False, http_client=http)
    if not root.bucket_exists(bucket):
        root.make_bucket(bucket)
    # Refuse an existing public/custom bucket policy, never silently delete an ACL.
    from minio.error import S3Error

    try:
        root.get_bucket_policy(bucket)
    except S3Error as error:
        if error.code != "NoSuchBucketPolicy":
            raise
    else:
        raise RuntimeError("EXISTING_BUCKET_POLICY_REQUIRES_REVIEW")
    admin = MinioAdmin(
        endpoint=endpoint,
        credentials=StaticProvider(user, password),
        secure=False,
        http_client=http,
    )
    app_user = secret_file("minio_app_user", "bh-app-")
    app_password = secret_file("minio_app_password")
    policy = {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": ["s3:GetBucketLocation", "s3:ListBucket"],
                "Resource": ["arn:aws:s3:::" + bucket],
            },
            {
                "Effect": "Allow",
                "Action": [
                    "s3:GetObject",
                    "s3:PutObject",
                    "s3:DeleteObject",
                    "s3:AbortMultipartUpload",
                    "s3:ListMultipartUploadParts",
                ],
                "Resource": ["arn:aws:s3:::" + bucket + "/*"],
            },
        ],
    }
    admin.policy_add("brainhub-private-objects", policy=policy)
    admin.user_add(app_user, app_password)
    admin.policy_set("brainhub-private-objects", user=app_user)
    app = Minio(endpoint, app_user, app_password, secure=False, http_client=http)
    key = "acceptance/" + uuid4().hex + ".txt"
    payload = b"Fictional BrainHub private storage acceptance."
    try:
        app.put_object(bucket, key, BytesIO(payload), len(payload))
        response = app.get_object(bucket, key)
        try:
            if response.read() != payload:
                raise RuntimeError("APPLICATION_ROUNDTRIP_FAILED")
        finally:
            response.close()
            response.release_conn()
        # MinIO may filter ListBuckets instead of returning a global denial.
        if any(item.name != bucket for item in app.list_buckets()):
            raise RuntimeError("APPLICATION_FOREIGN_BUCKET_ENUMERATION")
        foreign = "brainhub-test-" + uuid4().hex
        root.make_bucket(foreign)
        try:
            root.put_object(foreign, "fixture.txt", BytesIO(payload), len(payload))
            for action in (
                lambda: app.get_object(foreign, "fixture.txt"),
                lambda: app.put_object(foreign, "denied.txt", BytesIO(payload), len(payload)),
            ):
                try:
                    action()
                except S3Error as error:
                    if error.code != "AccessDenied":
                        raise
                else:
                    raise RuntimeError("APPLICATION_CROSS_BUCKET_ACCESS_NOT_DENIED")
        finally:
            root.remove_object(foreign, "fixture.txt")
            root.remove_object(foreign, "denied.txt")
            root.remove_bucket(foreign)
        try:
            admin_as_app = MinioAdmin(
                endpoint=endpoint,
                credentials=StaticProvider(app_user, app_password),
                secure=False,
                http_client=http,
            )
            admin_as_app.user_list()
        except Exception as error:
            # The specific API denial is checked without printing provider diagnostics.
            if getattr(error, "code", None) != "AccessDenied" and "AccessDenied" not in str(error):
                raise
        else:
            raise RuntimeError("APPLICATION_ADMIN_ACCESS_NOT_DENIED")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            opener.open("http://" + endpoint + "/" + bucket + "/" + key, timeout=5)
        except urllib.error.HTTPError as error:
            if error.code not in (401, 403):
                raise
        else:
            raise RuntimeError("ANONYMOUS_OBJECT_ACCESS_NOT_DENIED")
    finally:
        app.remove_object(bucket, key)
    runtime = DIRECTORY / "runtime.env"
    content = runtime.read_text(encoding="utf-8") if runtime.exists() else ""
    # Only the ignored overlay is changed; running API/.env/business DB are untouched.
    replacements = {
        "BRAINHUB_STORAGE_BACKEND": "s3",
        "BRAINHUB_S3_ENDPOINT": "http://" + endpoint,
        "BRAINHUB_S3_BUCKET": bucket,
        "BRAINHUB_S3_ACCESS_KEY_FILE": str(DIRECTORY / "minio_app_user"),
        "BRAINHUB_S3_SECRET_KEY_FILE": str(DIRECTORY / "minio_app_password"),
    }
    lines = [line for line in content.splitlines() if line.split("=", 1)[0] not in replacements]
    lines += [key + "=" + value for key, value in replacements.items()]
    runtime.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("Private bucket and scoped application identity provisioned.")
    print(
        "Synthetic read/write, anonymous denial, cross-bucket read/write and admin denial passed."
    )
    print("Ignored runtime overlay updated; running business services were not restarted.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print("MINIO_PROVISION_FAILED: diagnostics redacted; protected state preserved.")
        raise SystemExit(1) from None
