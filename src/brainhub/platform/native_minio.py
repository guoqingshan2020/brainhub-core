"""Local Windows service lifecycle primitives; no credentials or process diagnostics emitted."""

from contextlib import contextmanager
import ctypes
import json
import math
import os
from pathlib import Path
import subprocess
from uuid import uuid4


class ServiceRefusal(Exception):
    pass


@contextmanager
def lifecycle_lock(directory):
    """Shared with the PowerShell stop command; never delete the lock file."""
    import msvcrt

    try:
        stream = (directory / "minio-lifecycle.lock").open("a+b")
        stream.seek(0)
        if not stream.read(1):
            stream.write(b"0")
            stream.flush()
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        if "stream" in locals():
            stream.close()
        raise ServiceRefusal("SERVICE_LOCK_BUSY") from None
    try:
        yield
    finally:
        stream.seek(0)
        msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        stream.close()


def atomic_json(path, value):
    if path.is_symlink():
        raise ServiceRefusal("SERVICE_STATE_INVALID")
    temporary = path.with_name(path.name + "." + uuid4().hex + ".tmp")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(value, stream)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def command_argv(command):
    argc = ctypes.c_int()
    shell = ctypes.WinDLL("shell32", use_last_error=True)
    shell.CommandLineToArgvW.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_int)]
    shell.CommandLineToArgvW.restype = ctypes.POINTER(ctypes.c_wchar_p)
    argv = shell.CommandLineToArgvW(command, ctypes.byref(argc))
    if not argv:
        raise ServiceRefusal("SERVICE_IDENTITY_UNAVAILABLE")
    try:
        return [argv[i] for i in range(argc.value)]
    finally:
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        kernel.LocalFree.restype = ctypes.c_void_p
        kernel.LocalFree(ctypes.cast(argv, ctypes.c_void_p))


def query_process(pid):
    if type(pid) is not int or not 0 < pid < 2**32:
        raise ServiceRefusal("SERVICE_STATE_INVALID")
    code = (
        "$ErrorActionPreference='Stop'; "
        f"$p=Get-CimInstance Win32_Process -Filter 'ProcessId={pid}'; "
        "if($p){[pscustomobject]@{pid=[int]$p.ProcessId;binary=$p.ExecutablePath;"
        "command=$p.CommandLine;created=([DateTimeOffset]$p.CreationDate).ToUnixTimeSeconds()}"
        " | ConvertTo-Json -Compress}"
    )
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", code],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        if not result.stdout.strip():
            return None
        value = json.loads(result.stdout)
        value["argv"] = command_argv(value.pop("command"))
        return value
    except Exception:
        raise ServiceRefusal("SERVICE_IDENTITY_UNAVAILABLE") from None


def same_path(left, right):
    return os.path.normcase(str(Path(left).resolve())) == os.path.normcase(
        str(Path(right).resolve())
    )


def validate_record(record, directory, binary, digest, process):
    """A dead PID is recoverable only with an intact approved handle and binary."""
    try:
        started = record["started_at_epoch"]
        valid = (
            type(record["pid"]) is int
            and 0 < record["pid"] < 2**32
            and type(started) in {int, float}
            and math.isfinite(started)
            and started > 0
            and same_path(record["binary"], binary)
            and same_path(record["data"], directory / "minio-data")
            and record["binary_sha256"] == digest
        )
        if process is not None:
            args = process["argv"]
            valid = valid and (
                process["pid"] == record["pid"]
                and same_path(process["binary"], binary)
                and abs(process["created"] - started) <= 10
                and len(args) == 7
                and same_path(args[0], binary)
                and args[1] == "server"
                and same_path(args[2], directory / "minio-data")
                and args[3:]
                == ["--address", "127.0.0.1:19000", "--console-address", "127.0.0.1:19001"]
            )
        if not valid:
            raise ValueError("mismatch")
    except Exception:
        raise ServiceRefusal("SERVICE_IDENTITY_MISMATCH") from None
