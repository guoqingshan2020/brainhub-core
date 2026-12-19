"""Disposable S3 acceptance against existing native Windows MinIO; no new listeners."""

import shutil
import subprocess
import threading

from container_s3_sdk import build_bundle, sdk_mount_args
from container_upload_acceptance import ContainerAcceptance, ROOT
from minio_stdio_tunnel import Peer


class NativeS3Acceptance(ContainerAcceptance):
    def storage_configuration(self, temporary):
        from check_platform_storage_config import check_files

        directory = ROOT / ".local/services"
        check_files(directory)
        sdk = temporary / "sdk"
        build_bundle(sdk)
        mounts = sdk_mount_args(self, sdk)
        for name in ("minio_app_user", "minio_app_password"):
            destination = temporary / name
            shutil.copyfile(directory / name, destination)
            mounts += [
                "--mount",
                f"type=bind,src={self.translated(destination)},dst=/run/secrets/{name},readonly",
            ]
        bridge = self.translated(ROOT / "scripts/minio_stdio_tunnel.py")
        mounts += ["--mount", f"type=bind,src={bridge},dst=/acceptance-tunnel.py,readonly"]
        return {
            "PYTHONPATH": "/acceptance-src:/offline-sdk",
            "AWS_EC2_METADATA_DISABLED": "true",
            "BRAINHUB_STORAGE_BACKEND": "s3",
            "BRAINHUB_S3_ENDPOINT": "http://127.0.0.1:19000",
            "BRAINHUB_S3_BUCKET": "brainhub-private",
            "BRAINHUB_S3_ACCESS_KEY_FILE": "/run/secrets/minio_app_user",
            "BRAINHUB_S3_SECRET_KEY_FILE": "/run/secrets/minio_app_password",
        }, mounts

    def after_api_start(self):
        value = self.inspect(self.api)
        if value["Config"].get("Labels", {}).get("com.brainhub.acceptance") != self.run_id:
            raise RuntimeError("S3_TUNNEL_CONTAINER_IDENTITY_INVALID")
        # Binary pipes: no PTY, shell, remote synchronization, or arbitrary target argument.
        self.tunnel_process = subprocess.Popen(
            self.prefix + ["exec", "-i", self.api, "python", "-u", "/acceptance-tunnel.py"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        self.tunnel_peer = Peer(self.tunnel_process.stdout, self.tunnel_process.stdin, host=True)
        self.tunnel_thread = threading.Thread(target=self.tunnel_peer.run, daemon=True)
        self.tunnel_thread.start()
        if not self.tunnel_peer.ready.wait(30) or self.tunnel_peer.stopped.is_set():
            raise RuntimeError("S3_TUNNEL_NOT_READY")

    def cleanup(self):
        try:
            super().cleanup()  # removes only this UUID's containers; remote listener exits too
        finally:
            peer = getattr(self, "tunnel_peer", None)
            if peer:
                peer.stop()
            process = getattr(self, "tunnel_process", None)
            if process:
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.terminate()  # only our local wsl client, never existing service PID
                    process.wait(timeout=10)
                for stream in (process.stdin, process.stdout):
                    if stream:
                        stream.close()
            thread = getattr(self, "tunnel_thread", None)
            if thread:
                thread.join(timeout=5)
                if thread.is_alive():
                    raise RuntimeError("S3_TUNNEL_CLEANUP_UNVERIFIED")
