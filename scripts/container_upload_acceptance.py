"""Disposable container API/scanner/worker fixture; cached images, no pulls/builds."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from uuid import uuid4

import httpx
from psycopg.conninfo import make_conninfo

ROOT = Path(__file__).resolve().parents[1]


class ContainerAcceptance:
    def __init__(self, settings, worker_dsn, distro="DevHub-Ubuntu"):
        self.settings, self.worker_dsn = settings, worker_dsn
        self.prefix = ["wsl.exe", "-d", distro, "--", "docker"]
        self.run_id = uuid4().hex
        self.stem = "brainhub-acceptance-" + self.run_id
        self.label = "com.brainhub.acceptance=" + self.run_id
        self.containers, self.volumes = [], []
        self.api = self.stem + "-api"
        self.scanner = self.stem + "-scanner"

    def docker(self, *args, allow_missing=False, timeout=180):
        result = subprocess.run(
            self.prefix + list(args), capture_output=True, text=True, timeout=timeout
        )
        if result.returncode and not allow_missing:
            raise RuntimeError("CONTAINER_ACCEPTANCE_COMMAND_FAILED")
        return result

    def inspect(self, name, kind="container"):
        result = self.docker(kind, "inspect", name)
        return json.loads(result.stdout)[0]

    def translated(self, path):
        result = subprocess.run(
            self.prefix[:-1] + ["wslpath", "-a", Path(path).as_posix()],
            capture_output=True,
            text=True,
            timeout=15,
        )
        if result.returncode:
            raise RuntimeError("ACCEPTANCE_PATH_UNAVAILABLE")
        return result.stdout.strip()

    def create_volume(self, suffix):
        name = self.stem + "-" + suffix
        self.volumes.append(name)
        self.docker("volume", "create", "--label", self.label, name)
        return name

    def run(self, name, *args):
        if not name.startswith(self.stem + "-"):
            raise RuntimeError("ACCEPTANCE_NAME_INVALID")
        self.containers.append(name)
        return self.docker("run", "--pull", "never", "--name", name, "--label", self.label, *args)

    def cleanup(self):
        failures = 0
        for kind, names in (("container", self.containers), ("volume", self.volumes)):
            for name in reversed(names):
                try:
                    result = self.docker(kind, "inspect", name, allow_missing=True)
                    if result.returncode:
                        # Only a verified not-found is absent; daemon errors are not success.
                        if "No such" not in result.stderr:
                            raise RuntimeError("ACCEPTANCE_CLEANUP_UNVERIFIED")
                        continue
                    value = json.loads(result.stdout)[0]
                    labels = (
                        value["Config"].get("Labels", {})
                        if kind == "container"
                        else value.get("Labels", {})
                    )
                    if (
                        not name.startswith(self.stem + "-")
                        or labels.get("com.brainhub.acceptance") != self.run_id
                    ):
                        raise RuntimeError("ACCEPTANCE_CLEANUP_IDENTITY_MISMATCH")
                    command = [kind, "rm"]
                    if kind == "container":
                        command.append("--force")
                    self.docker(*command, name)
                except Exception:
                    failures += 1
        if failures:
            raise RuntimeError("ACCEPTANCE_RESOURCE_CLEANUP_INCOMPLETE")

    @contextmanager
    def provision(self):
        directory = ROOT / ".local" / "services"
        if not directory.is_dir() or directory.resolve() != ROOT / ".local" / "services":
            raise RuntimeError("PROTECTED_LOCAL_DIRECTORY_REQUIRED")
        # Created inside the existing ACL-protected ignored directory, not a shared temp path.
        with tempfile.TemporaryDirectory(
            prefix="container-acceptance-", dir=directory
        ) as temporary:
            try:
                self.setup(Path(temporary))
                yield self
            finally:
                self.cleanup()

    def storage_configuration(self, temporary):
        return {}, []

    def after_api_start(self):
        pass

    def setup(self, temporary):
        root = self.translated(ROOT)
        pg = self.inspect("deploy-postgres-1")
        labels = pg["Config"].get("Labels", {})
        if (
            labels.get("com.docker.compose.project.working_dir") != root + "/deploy"
            or labels.get("com.docker.compose.service") != "postgres"
        ):
            raise RuntimeError("BRAINHUB_POSTGRES_CONTAINER_IDENTITY_REQUIRED")
        networks = list(pg["NetworkSettings"]["Networks"])
        if networks != ["deploy_default"]:
            raise RuntimeError("BRAINHUB_POSTGRES_NETWORK_REQUIRED")
        self.network = networks[0]
        # Resolve mutable local API tag once; all launches use the immutable local ID.
        self.image = self.inspect("deploy-api", "image")["Id"]
        pin = (ROOT / ".local/services/clamav-image.txt").read_text(encoding="utf-8").strip()
        if not re.fullmatch(r"[a-zA-Z0-9._:/-]+@sha256:[0-9a-f]{64}", pin):
            raise RuntimeError("APPROVED_CACHED_SCANNER_PIN_REQUIRED")
        self.scanner_image = self.inspect(pin, "image")["Id"]
        existing = self.inspect("brainhub-antivirus-clamav-1")
        if (
            existing["Config"].get("Labels", {}).get("com.docker.compose.project")
            != "brainhub-antivirus"
        ):
            raise RuntimeError("SCANNER_SEED_IDENTITY_INVALID")
        seeds = [
            m
            for m in existing["Mounts"]
            if m["Type"] == "volume" and m["Destination"] == "/var/lib/clamav"
        ]
        if len(seeds) != 1 or seeds[0]["Name"] != "brainhub-antivirus_clamav_signatures":
            raise RuntimeError("SCANNER_SEED_VOLUME_INVALID")
        self.objects = self.create_volume("objects")
        signatures = self.create_volume("signatures")
        copy = (
            "import os,shutil;os.chown('/objects',1000,1000);"
            "[shutil.copyfile('/seed/'+x,'/signatures/'+x) "
            "for x in ('main.cvd','daily.cld','bytecode.cvd')]"
        )
        self.run(
            self.stem + "-seed",
            "--rm",
            "--network",
            "none",
            "--user",
            "0:0",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--cap-add",
            "CHOWN",
            "--security-opt",
            "no-new-privileges:true",
            "--mount",
            f"type=volume,src={seeds[0]['Name']},dst=/seed,readonly",
            "--mount",
            f"type=volume,src={signatures},dst=/signatures",
            "--mount",
            f"type=volume,src={self.objects},dst=/objects",
            "--entrypoint",
            "python",
            self.image,
            "-c",
            copy,
        )
        connection = {"host": "deploy-postgres-1", "port": "5432"}
        api_env = {
            "BRAINHUB_PLATFORM_DSN": make_conninfo(self.settings.business_dsn, **connection),
            "BRAINHUB_AUTH_DSN": make_conninfo(self.settings.auth_dsn, **connection),
        }
        worker_env = {"BRAINHUB_WORKER_DSN": make_conninfo(self.worker_dsn, **connection)}
        common = {
            "PYTHONPATH": "/acceptance-src",
            "PYTHONDONTWRITEBYTECODE": "1",
            "BRAINHUB_STORAGE_BACKEND": "local",
            "BRAINHUB_STORAGE_PATH": "/objects",
            "BRAINHUB_AV_MODE": "required",
            "BRAINHUB_CLAMD_HOST": "127.0.0.1",
            "BRAINHUB_CLAMD_PORT": "3310",
        }
        storage_env, storage_mounts = self.storage_configuration(temporary)
        common.update(storage_env)
        self.envs = {}
        for name, values in (("api", api_env), ("worker", worker_env)):
            path = temporary / (name + ".env")
            path.write_text(
                "".join(k + "=" + v + "\n" for k, v in (common | values).items()), encoding="utf-8"
            )
            self.envs[name] = self.translated(path)
        self.common_args = [
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--mount",
            f"type=bind,src={root}/src,dst=/acceptance-src,readonly",
            "--mount",
            f"type=volume,src={self.objects},dst=/objects",
            *storage_mounts,
        ]
        self.run(
            self.api,
            "-d",
            "--network",
            self.network,
            "--publish",
            "127.0.0.1::8000",
            "--env-file",
            self.envs["api"],
            *self.common_args,
            "--entrypoint",
            "python",
            self.image,
            "-m",
            "uvicorn",
            "brainhub.api.app:create_platform_app",
            "--factory",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--no-access-log",
        )
        self.after_api_start()
        self.run(
            self.scanner,
            "-d",
            "--network",
            "container:" + self.api,
            "--env",
            "CLAMAV_NO_FRESHCLAMD=true",
            "--memory",
            "2g",
            "--cpus",
            "2",
            "--pids-limit",
            "256",
            "--security-opt",
            "no-new-privileges:true",
            "--mount",
            f"type=volume,src={signatures},dst=/var/lib/clamav",
            self.scanner_image,
        )
        value = self.inspect(self.api)
        bindings = value["NetworkSettings"]["Ports"]["8000/tcp"]
        if len(bindings) != 1 or bindings[0]["HostIp"] != "127.0.0.1":
            raise RuntimeError("API_LOOPBACK_BINDING_REQUIRED")
        self.url = "http://127.0.0.1:" + bindings[0]["HostPort"]
        self.wait_ready()

    def wait_ready(self):
        check = (
            "from brainhub.platform.scanning import ClamScanner;"
            "assert ClamScanner().scan(b'Fictional container readiness.')['status']=='clean'"
        )
        for _ in range(90):
            try:
                with httpx.Client(base_url=self.url, trust_env=False, timeout=2) as client:
                    response = client.get("/health")
                if response.status_code == 200:
                    result = self.docker(
                        "exec", self.api, "python", "-c", check, allow_missing=True, timeout=40
                    )
                    if result.returncode == 0:
                        return
            except Exception:
                pass
            time.sleep(2)
        raise RuntimeError("CONTAINER_API_OR_SCANNER_NOT_READY")

    def parse_once(self):
        check = (
            "import os;from brainhub.worker.runtime import TaskWorker;"
            "assert TaskWorker(os.environ['BRAINHUB_WORKER_DSN']).run_once()=='succeeded'"
        )
        self.run(
            self.stem + "-worker",
            "--rm",
            "--network",
            "container:" + self.api,
            "--env-file",
            self.envs["worker"],
            *self.common_args,
            "--entrypoint",
            "python",
            self.image,
            "-c",
            check,
        )

    def stop_test_scanner(self):
        # Never stops the existing deployed scanner; only this fixture's labelled sidecar.
        value = self.inspect(self.scanner)
        if value["Config"].get("Labels", {}).get("com.brainhub.acceptance") != self.run_id:
            raise RuntimeError("ACCEPTANCE_SCANNER_IDENTITY_MISMATCH")
        self.docker("stop", "--time", "10", self.scanner)
