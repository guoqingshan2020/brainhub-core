"""ClamAV INSTREAM scanner: fail closed, loopback transport, no source in diagnostics."""

from __future__ import annotations
import ipaddress
import os
import socket
import struct
from datetime import datetime, timezone


class ScanRejected(Exception):
    pass


class ClamScanner:
    def __init__(self, host="127.0.0.1", port=3310, max_age_days=7):
        if not ipaddress.ip_address(host).is_loopback:
            raise ValueError("Scanner must be numeric loopback")
        self.host, self.port, self.max_age_days = host, int(port), max_age_days

    def _command(self, command, data=None):
        try:
            with socket.create_connection((self.host, self.port), timeout=15) as stream:
                stream.settimeout(30)
                stream.sendall(b"z" + command + b"\0")
                if data is not None:
                    for i in range(0, len(data), 65536):
                        part = data[i : i + 65536]
                        stream.sendall(struct.pack("!I", len(part)) + part)
                    stream.sendall(struct.pack("!I", 0))
                result = bytearray()
                while b"\0" not in result and len(result) < 4096:
                    chunk = stream.recv(4096 - len(result))
                    if not chunk:
                        break
                    result.extend(chunk)
                if not result.endswith(b"\0"):
                    raise ValueError("incomplete scanner response")
                return result[:-1].decode("ascii")
        except Exception:
            raise ScanRejected("SCANNER_UNAVAILABLE") from None

    def scan(self, data):
        if not 0 < len(data) <= 32 * 1024 * 1024:
            raise ScanRejected("SCAN_SIZE_INVALID")
        version = self._command(b"VERSION")
        try:
            engine, database, timestamp = version.split("/", 2)
            signature_date = datetime.strptime(timestamp.strip(), "%a %b %d %H:%M:%S %Y").replace(
                tzinfo=timezone.utc
            )
            age = (datetime.now(timezone.utc) - signature_date).total_seconds()
            if (
                not database.isdigit()
                or not -86400 <= age <= self.max_age_days * 86400
                or not engine.startswith("ClamAV ")
            ):
                raise ValueError("stale signatures")
        except ValueError:
            raise ScanRejected("SCANNER_SIGNATURES_STALE_OR_INVALID") from None
        result = self._command(b"INSTREAM", data)
        if result != "stream: OK":
            raise ScanRejected("MALWARE_OR_SCAN_ERROR")
        return {
            "engine": engine,
            "database_version": database,
            "signature_date": signature_date.isoformat(),
            "status": "clean",
        }


def scan_upload(data):
    mode = os.environ.get("BRAINHUB_AV_MODE", "required")
    if mode == "disabled":
        return {"status": "not_scanned", "engine": "none"}
    if mode != "required":
        raise ScanRejected("INVALID_SCAN_CONFIGURATION")
    return ClamScanner(
        os.environ.get("BRAINHUB_CLAMD_HOST", "127.0.0.1"),
        os.environ.get("BRAINHUB_CLAMD_PORT", "3310"),
    ).scan(data)
