"""Acceptance-only fixed MinIO loopback tunnel over local docker-exec stdio.

No host listener, address negotiation, credentials or logging. Not a production proxy.
Only the Windows endpoint opens a fixed 127.0.0.1:19000 upstream socket.
"""

import os
import socket
import struct
import sys
import threading

HEADER = struct.Struct("!cII")
MAX_FRAME = 65536
MAX_CONNECTIONS = 16
TARGET = ("127.0.0.1", 19000)


def read_exact(stream, size):
    data = bytearray()
    while len(data) < size:
        part = stream.read(size - len(data))
        if not part:
            raise EOFError("TUNNEL_EOF")
        data.extend(part)
    return bytes(data)


class Peer:
    def __init__(self, source, sink, host=False):
        self.source, self.sink, self.host = source, sink, host
        self.connections = {}
        self.lock = threading.Lock()
        self.write_lock = threading.Lock()
        self.stopped = threading.Event()
        self.ready = threading.Event()

    def send(self, kind, ident, payload=b""):
        if kind not in {b"O", b"D", b"C", b"R"} or len(payload) > MAX_FRAME:
            raise ValueError("TUNNEL_FRAME_INVALID")
        with self.write_lock:
            if self.stopped.is_set():
                raise EOFError("TUNNEL_STOPPED")
            frame = memoryview(HEADER.pack(kind, ident, len(payload)) + payload)
            while frame:
                written = self.sink.write(frame)
                if not written:
                    raise EOFError("TUNNEL_WRITE_FAILED")
                frame = frame[written:]
            self.sink.flush()

    def add(self, ident, connection):
        connection.settimeout(30)
        with self.lock:
            if (
                self.stopped.is_set()
                or ident == 0
                or ident in self.connections
                or len(self.connections) >= MAX_CONNECTIONS
            ):
                connection.close()
                raise ValueError("TUNNEL_CONNECTION_LIMIT")
            self.connections[ident] = connection

    def close_connection(self, ident, notify=False):
        with self.lock:
            connection = self.connections.pop(ident, None)
        if connection:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            connection.close()
            if notify and not self.stopped.is_set():
                try:
                    self.send(b"C", ident)
                except (OSError, EOFError):
                    self.stop()

    def pump(self, ident, connection):
        try:
            while not self.stopped.is_set():
                data = connection.recv(MAX_FRAME)
                if not data:
                    break
                self.send(b"D", ident, data)
        except (OSError, EOFError):
            pass
        finally:
            self.close_connection(ident, notify=True)

    def start_pump(self, ident, connection):
        threading.Thread(target=self.pump, args=(ident, connection), daemon=True).start()

    def dispatch(self, kind, ident, payload):
        if kind == b"R" and self.host and ident == 0 and not payload:
            self.ready.set()
        elif kind == b"O" and self.host and ident and not payload:
            with self.lock:
                if ident in self.connections or len(self.connections) >= MAX_CONNECTIONS:
                    raise ValueError("TUNNEL_CONNECTION_LIMIT")
            try:
                connection = socket.create_connection(TARGET, timeout=3)
            except OSError:
                self.send(b"C", ident)
                return
            self.add(ident, connection)
            self.start_pump(ident, connection)
        elif kind == b"D" and ident and payload:
            with self.lock:
                connection = self.connections.get(ident)
            if connection:
                try:
                    connection.sendall(payload)
                except OSError:
                    self.close_connection(ident, notify=True)
        elif kind == b"C" and ident and not payload:
            self.close_connection(ident)
        else:
            raise ValueError("TUNNEL_PROTOCOL_INVALID")

    def run(self):
        try:
            while not self.stopped.is_set():
                kind, ident, length = HEADER.unpack(read_exact(self.source, HEADER.size))
                if length > MAX_FRAME:
                    raise ValueError("TUNNEL_FRAME_TOO_LARGE")
                self.dispatch(kind, ident, read_exact(self.source, length))
        except (EOFError, OSError, ValueError):
            pass  # No payloads, credentials, provider responses or raw diagnostics.
        finally:
            self.stop()

    def stop(self):
        self.stopped.set()
        with self.lock:
            identifiers = list(self.connections)
        for ident in identifiers:
            self.close_connection(ident)


def container_listener():
    if os.geteuid() == 0:
        raise RuntimeError("TUNNEL_NON_ROOT_REQUIRED")
    peer = Peer(sys.stdin.buffer, sys.stdout.buffer)
    with socket.socket() as listener:
        listener.bind(TARGET)
        listener.listen(MAX_CONNECTIONS)
        listener.settimeout(1)
        threading.Thread(target=peer.run, daemon=True).start()
        peer.send(b"R", 0)
        ident = 0
        try:
            while not peer.stopped.is_set():
                try:
                    connection, _ = listener.accept()
                except socket.timeout:
                    continue
                ident += 1
                try:
                    peer.add(ident, connection)
                    peer.send(b"O", ident)
                    peer.start_pump(ident, connection)
                except (ValueError, EOFError, OSError):
                    connection.close()
                    peer.close_connection(ident)
        finally:
            peer.stop()


if __name__ == "__main__":
    try:
        container_listener()
    except Exception:
        raise SystemExit(1) from None
