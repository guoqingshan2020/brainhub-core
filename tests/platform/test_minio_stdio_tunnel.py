"""Protocol tests with fictional bytes, in-memory streams and ephemeral loopback sockets."""

from io import BytesIO
import socket
import threading

import pytest

from test_service_scripts import load


@pytest.fixture
def module():
    return load("minio_stdio_tunnel")


def test_fixed_numeric_loopback_and_bounded_frames(module):
    assert module.TARGET == ("127.0.0.1", 19000)
    assert module.MAX_FRAME == 65536 and module.MAX_CONNECTIONS == 16


@pytest.mark.parametrize("raw", [b"", b"truncated"])
def test_truncated_frames_fail_closed(module, raw):
    peer = module.Peer(BytesIO(raw), BytesIO(), host=True)
    peer.run()
    assert peer.stopped.is_set() and not peer.connections


def test_oversized_frame_never_reads_body(module):
    source = BytesIO(module.HEADER.pack(b"D", 1, module.MAX_FRAME + 1) + b"not-read")
    peer = module.Peer(source, BytesIO())
    peer.run()
    assert source.tell() == module.HEADER.size


@pytest.mark.parametrize(
    "kind,ident,payload",
    [
        (b"O", 1, b"external.invalid:9000"),
        (b"R", 1, b""),
        (b"C", 0, b""),
        (b"X", 1, b""),
    ],
)
def test_protocol_cannot_negotiate_arbitrary_destination(module, kind, ident, payload):
    peer = module.Peer(BytesIO(), BytesIO(), host=True)
    with pytest.raises(ValueError, match="TUNNEL_PROTOCOL_INVALID"):
        peer.dispatch(kind, ident, payload)


def test_container_side_cannot_receive_open_command(module):
    peer = module.Peer(BytesIO(), BytesIO())
    with pytest.raises(ValueError, match="TUNNEL_PROTOCOL_INVALID"):
        peer.dispatch(b"O", 1, b"")


def test_upstream_failure_closes_only_connection_without_diagnostic(module, monkeypatch):
    sink = BytesIO()
    peer = module.Peer(BytesIO(), sink, host=True)

    def fail(target, timeout):
        assert target == ("127.0.0.1", 19000) and timeout == 3
        raise OSError("fictional-sensitive-diagnostic")

    monkeypatch.setattr(module.socket, "create_connection", fail)
    peer.dispatch(b"O", 7, b"")
    assert sink.getvalue() == module.HEADER.pack(b"C", 7, 0)
    assert not peer.connections


def test_connection_limit_closes_new_socket(module):
    peer = module.Peer(BytesIO(), BytesIO())
    left, right = socket.socketpair()
    try:
        peer.connections = {i: None for i in range(module.MAX_CONNECTIONS)}
        with pytest.raises(ValueError, match="TUNNEL_CONNECTION_LIMIT"):
            peer.add(99, left)
        assert left.fileno() == -1
    finally:
        left.close()
        right.close()


def test_bidirectional_multiframe_transfer_and_disconnect(module, monkeypatch):
    data = b"Fictional S3 bytes." * 10000
    errors = []
    upstream = socket.socket()
    upstream.bind(("127.0.0.1", 0))
    upstream.listen(1)
    upstream.settimeout(5)
    monkeypatch.setattr(module, "TARGET", upstream.getsockname())

    def server():
        try:
            with upstream.accept()[0] as connection:
                connection.settimeout(5)
                received = module.read_exact(connection.makefile("rb"), len(data))
                assert received == data
                connection.sendall(received)
        except Exception:
            errors.append("fictional-server-failed")

    thread = threading.Thread(target=server, daemon=True)
    thread.start()
    channel_a, channel_b = socket.socketpair()
    streams = [channel_a.makefile("rwb", buffering=0), channel_b.makefile("rwb", buffering=0)]
    host = module.Peer(streams[0], streams[0], host=True)
    remote = module.Peer(streams[1], streams[1])
    peers = [threading.Thread(target=p.run, daemon=True) for p in (host, remote)]
    app, relay = socket.socketpair()
    app.settimeout(5)
    try:
        for worker in peers:
            worker.start()
        remote.send(b"R", 0)
        assert host.ready.wait(3)
        remote.add(1, relay)
        remote.send(b"O", 1)
        remote.start_pump(1, relay)
        app.sendall(data)
        with app.makefile("rb") as stream:
            assert module.read_exact(stream, len(data)) == data
            assert stream.read(1) == b""
        thread.join(5)
        assert not errors and not thread.is_alive()
    finally:
        host.stop()
        remote.stop()
        for channel in (channel_a, channel_b):
            channel.shutdown(socket.SHUT_RDWR)
        for worker in peers:
            worker.join(5)
            assert not worker.is_alive()
        for stream in streams:
            stream.close()
        for connection in (channel_a, channel_b, app, relay, upstream):
            connection.close()


def test_stop_closes_all_active_connections(module):
    peer = module.Peer(BytesIO(), BytesIO())
    left, right = socket.socketpair()
    peer.add(1, left)
    peer.stop()
    try:
        assert peer.stopped.is_set() and not peer.connections
        assert right.recv(1) == b""
    finally:
        right.close()


def test_partial_pipe_writes_preserve_frame(module):
    class PartialSink(BytesIO):
        def write(self, data):
            return super().write(data[:3])

    sink = PartialSink()
    peer = module.Peer(BytesIO(), sink)
    peer.send(b"D", 3, b"fictional-fragmented-pipe")
    assert (
        sink.getvalue()
        == module.HEADER.pack(b"D", 3, len(b"fictional-fragmented-pipe"))
        + b"fictional-fragmented-pipe"
    )


def test_failed_pipe_write_fails_closed(module):
    class FailedSink(BytesIO):
        def write(self, data):
            return 0

    peer = module.Peer(BytesIO(), FailedSink())
    with pytest.raises(EOFError, match="TUNNEL_WRITE_FAILED"):
        peer.send(b"R", 0)


def test_stopped_peer_rejects_new_connection(module):
    peer = module.Peer(BytesIO(), BytesIO())
    peer.stop()
    left, right = socket.socketpair()
    try:
        with pytest.raises(ValueError, match="TUNNEL_CONNECTION_LIMIT"):
            peer.add(1, left)
        assert left.fileno() == -1
    finally:
        left.close()
        right.close()


def test_container_listener_rejects_root_before_socket_creation(module, monkeypatch):
    monkeypatch.setattr(module.os, "geteuid", lambda: 0, raising=False)
    monkeypatch.setattr(module.socket, "socket", lambda: pytest.fail("must not bind"))
    with pytest.raises(RuntimeError, match="TUNNEL_NON_ROOT_REQUIRED"):
        module.container_listener()
