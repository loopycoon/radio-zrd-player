"""Offline relay tests. All network peers are local Unix socket pairs."""

import os
import socket
import stat
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from queue import Queue
from threading import Event
from unittest.mock import Mock

import pytest

if sys.platform == "linux":
    from services.bot import xray_relay as relay

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="Linux SO_PEERCRED and flock")
PROXY = "socks5h://127.0.0.1:10808"


@pytest.fixture
def local(tmp_path, monkeypatch):
    assert str(relay.SOCKET) == "/run/zrd-telegram/api.sock" and relay.UID == 10001
    assert relay.CONNECT == 5.0 and relay.IDLE > 60 and relay.LIFETIME > 240
    tmp_path.chmod(0o700)
    monkeypatch.setattr(relay, "SOCKET", tmp_path / "api.sock")
    monkeypatch.setattr(relay, "UID", os.getuid())
    monkeypatch.setattr(relay, "POLL", 0.02)
    monkeypatch.setenv("TELEGRAM_PROXY_URL", PROXY)
    peers = Queue()

    def tunnel(host, timeout):
        assert (host, timeout) == ("api.telegram.org", 5.0)
        sock, other = socket.socketpair()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        other.settimeout(4)
        peers.put(other)
        return sock

    monkeypatch.setattr(relay, "open_tunnel", Mock(side_effect=tunnel))
    original = socket.socket

    def no_network(family, *args, **kwargs):
        if family != socket.AF_UNIX:
            pytest.fail("unexpected TCP socket")
        return original(family, *args, **kwargs)

    monkeypatch.setattr(socket, "socket", no_network)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_: pytest.fail("unexpected DNS"))
    yield peers
    while not peers.empty():
        peers.get_nowait().close()


@contextmanager
def running():
    stop = Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        server = pool.submit(relay._serve, stop)
        try:
            until = time.monotonic() + 2
            while relay.main(["--health"]):
                if server.done():
                    server.result()
                assert time.monotonic() < until
                time.sleep(0.01)
            yield
        finally:
            stop.set()
            server.result(timeout=3)
    assert not relay.SOCKET.exists()


def client():
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(4)
    sock.connect(str(relay.SOCKET))
    return sock


def receive(sock):
    return b"".join(iter(lambda: sock.recv(65536), b""))


@pytest.mark.parametrize("proxy", [
    None, "", "unix:///run/zrd-telegram/api.sock", "socks5://127.0.0.1:80",
    "socks5h://localhost:80", "socks5h://127.0.0.2:80", "socks5h://127.0.0.1:80/",
    "socks5h://127.0.0.1:0", "socks5h://127.0.0.1:65536", "socks5h://127.0.0.1:0005",
    "socks5h://test@127.0.0.1:80", "socks5h://127.0.0.1:80\n",
])
def test_relay_requires_explicit_loopback_socks(local, monkeypatch, proxy):
    if proxy is None:
        monkeypatch.delenv("TELEGRAM_PROXY_URL")
    else:
        monkeypatch.setenv("TELEGRAM_PROXY_URL", proxy)
    assert relay.main([]) == 2
    assert relay.main(["--health"]) == 1
    assert not relay.SOCKET.exists()
    relay.open_tunnel.assert_not_called()


def test_relay_health_and_overlap(local):
    assert relay.main(["--health"]) == 1
    assert relay.main(["--other"]) == 2
    with running():
        info = relay.SOCKET.stat()
        assert stat.S_ISSOCK(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
        for _ in range(3):
            assert relay.main(["--health"]) == 0
        with pytest.raises(BlockingIOError), relay._listen():
            pytest.fail("a concurrent listener replaced the first")
        assert os.path.samestat(info, relay.SOCKET.stat())
        assert relay.main(["--health"]) == 0
    assert relay.main(["--health"]) == 1
    relay.open_tunnel.assert_not_called()


def test_reader_cannot_prevent_relay_recovery(local, monkeypatch):
    # Hold a real shared lock just until the first exclusive attempt has failed.
    with relay._directory() as reader:
        flock = relay.fcntl.flock
        flock(reader, relay.fcntl.LOCK_SH)
        attempts = []
        def lock(fd, operation):
            attempts.append(operation)
            try:
                return flock(fd, operation)
            except BlockingIOError:
                flock(reader, relay.fcntl.LOCK_UN)
                raise
        monkeypatch.setattr(relay.fcntl, "flock", lock)
        with relay._listen():
            assert len(attempts) == 2


def test_relay_stale_recovery_and_busy_socket(local):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as other:
        other.bind(str(relay.SOCKET))
        relay.SOCKET.chmod(0o600)
        other.listen(2)
        info = relay.SOCKET.stat()
        with pytest.raises(FileExistsError), relay._listen():
            pytest.fail("an uncoordinated active listener was displaced")
        assert os.path.samestat(info, relay.SOCKET.stat())
    assert relay.main(["--health"]) == 1
    with running():
        assert relay.main(["--health"]) == 0
    relay.open_tunnel.assert_not_called()


def test_relay_protects_existing_files_and_socket_replacements(local):
    relay.SOCKET.parent.chmod(0o755)
    with pytest.raises(PermissionError), relay._listen():
        pytest.fail("unsafe directory")
    relay.SOCKET.parent.chmod(0o700)
    relay.SOCKET.write_bytes(b"untouched")
    with pytest.raises(PermissionError), relay._listen():
        pytest.fail("existing file")
    assert relay.SOCKET.read_bytes() == b"untouched"
    original = relay.SOCKET.rename(relay.SOCKET.with_name("original"))
    relay.SOCKET.symlink_to(original)
    with pytest.raises(PermissionError), relay._listen():
        pytest.fail("symlink")
    assert relay.SOCKET.is_symlink() and original.read_bytes() == b"untouched"
    relay.SOCKET.unlink()
    with relay._listen():
        relay.SOCKET.unlink()
        relay.SOCKET.write_bytes(b"new")
    assert relay.SOCKET.read_bytes() == b"new"


def test_relay_audio_size_backpressure_and_half_close(local):
    data = bytes(range(256)) * 78125
    assert len(data) == 20_000_000
    with running(), client() as api, ThreadPoolExecutor(max_workers=1) as pool:
        sender = pool.submit(api.sendall, data)
        with local.get(timeout=2) as remote:
            # The forward path is full. A small reply must still pass immediately.
            remote.sendall(b"\x00\xff")
            assert api.recv(2, socket.MSG_WAITALL) == b"\x00\xff"
            assert not sender.done()
            reader = bytearray()
            while len(reader) < len(data):
                block = remote.recv(65536)
                assert block
                reader.extend(block)
            sender.result(timeout=1)
            assert reader == data
            api.shutdown(socket.SHUT_WR)
            assert remote.recv(1) == b""
            remote.sendall(b"after half-close")
            remote.shutdown(socket.SHUT_WR)
            assert receive(api) == b"after half-close"
    relay.open_tunnel.assert_called_once_with("api.telegram.org", 5.0)


def test_relay_proxy_failure_never_falls_back_or_logs(local, capsys):
    with running():
        relay.open_tunnel.side_effect = OSError("sensitive exception")
        with client() as api:
            api.sendall(b"private payload")
            try:
                assert api.recv(1) == b""
            except ConnectionResetError:
                pass
        assert relay.main(["--health"]) == 0
    relay.open_tunnel.assert_called_once_with("api.telegram.org", 5.0)
    assert capsys.readouterr() == ("", "")


def test_relay_stops_before_upstream_when_peer_is_untrusted(local, monkeypatch):
    with running():
        monkeypatch.setattr(relay, "_trusted_peer", lambda _: False)
        with client() as api:
            try:
                api.sendall(b"ignored")
                assert api.recv(1) == b""
            except (ConnectionResetError, BrokenPipeError):
                pass
    relay.open_tunnel.assert_not_called()


def test_relay_pool_exhaustion_and_abrupt_close(local, monkeypatch):
    monkeypatch.setattr(relay, "WORKERS", 1)
    with running(), client() as first:
        first.sendall(b"first")
        with local.get(timeout=2) as remote, client() as second:
            assert remote.recv(5) == b"first"
            second.sendall(b"second")
            time.sleep(0.08)
            assert relay.open_tunnel.call_count == 1
            first.close()
            remote.close()
            with local.get(timeout=2) as next_remote:
                assert next_remote.recv(6) == b"second"
    assert relay.open_tunnel.call_count == 2


@pytest.mark.parametrize("limit", ["IDLE", "LIFETIME"])
def test_relay_ends_idle_and_busy_sessions(local, monkeypatch, limit):
    monkeypatch.setattr(relay, limit, 0.18)
    with running(), client() as api:
        api.sendall(b"hello")
        with local.get(timeout=2) as remote:
            assert remote.recv(5) == b"hello"
            if limit == "LIFETIME":
                until = time.monotonic()+1
                while time.monotonic() < until:
                    time.sleep(0.02)
                    try:
                        remote.sendall(b"x")
                        if api.recv(1) == b"":
                            break
                    except (ConnectionResetError, BrokenPipeError):
                        break
                else:
                    pytest.fail("active traffic bypassed the lifetime limit")
            else:
                api.settimeout(1)
                assert api.recv(1) == b""
                assert remote.recv(1) == b""


def test_relay_shutdown_with_active_stream(local):
    with running():
        api = client()
        api.sendall(b"start")
        remote = local.get(timeout=2)
        assert remote.recv(5) == b"start"
    with api, remote:
        assert api.recv(1) == remote.recv(1) == b""
