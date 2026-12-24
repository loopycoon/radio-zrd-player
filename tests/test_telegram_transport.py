"""Offline protocol tests with fragmented replies. No DNS, sockets or bot credentials."""

import socket
import ssl
import subprocess
import sys
from unittest.mock import Mock

import pytest

from services.bot import telegram_transport as t


API = "api.telegram.org"
SOCKS = "socks5h://127.0.0.1:10808"
UNIX = "unix:///run/zrd-telegram/api.sock"
OK = b"\x05\x00\x05\x00\x00"


class Stream:
    def __init__(self):
        self.reply = bytearray()
        self.sent = []
        self.addresses = []
        self.timeouts = []
        self.closed = False

    def settimeout(self, value):
        self.timeouts.append(value)

    def connect(self, address):
        self.addresses.append(address)

    def sendall(self, value):
        self.sent.append(value)

    def recv(self, size):
        assert size > 0
        data = bytes(self.reply[:1])
        del self.reply[:1]
        return data

    def close(self):
        self.closed = True


@pytest.fixture(autouse=True)
def stream(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("No direct connections or DNS")

    fake = Stream()
    monkeypatch.delenv("TELEGRAM_PROXY_URL", raising=False)
    for key in ("HTTPS_PROXY", "ALL_PROXY", "HTTP_PROXY", "SSL_CERT_FILE", "SSLKEYLOGFILE"):
        monkeypatch.setenv(key, "/nonexistent/synthetic-credential")
    monkeypatch.setenv("NO_PROXY", "*")
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "socket", Mock(return_value=fake))
    return fake


@pytest.mark.parametrize("value", [
    "", " ", SOCKS + "/", SOCKS + "\n", SOCKS + "?token=private", "socks5h://127.0.0.1:0",
    "socks5h://127.0.0.1:65536", "socks5h://127.0.0.1:01080", "socks5h://127.0.0.1:１２３",
    "socks5h://localhost:1080", "socks5h://[::1]:10808", "socks5h://127.0.0.2:1",
    "socks5h://user:private@127.0.0.1:10808", "socks5://127.0.0.1:10808",
    "http://127.0.0.1:10808", "unix:///tmp/api.sock", UNIX + "/", UNIX + "#private",
])
def test_invalid_or_empty_proxy_fails_closed(value, monkeypatch):
    monkeypatch.setenv("TELEGRAM_PROXY_URL", value)
    for func in (t.proxy_url, lambda: t.open_tunnel(API, 1)):
        with pytest.raises(OSError) as exc:
            func()
        assert str(exc.value) == "Invalid Telegram proxy configuration"
    socket.socket.assert_not_called()


@pytest.mark.parametrize("host", ["bad.invalid", API + ":443", API + ".", API.upper(), None, 123])
def test_destination_allowlist(host):
    with pytest.raises(OSError):
        t.open_tunnel(host, 2)
    with pytest.raises(OSError):
        t.TelegramHTTPSConnection(host, timeout=2)
    socket.socket.assert_not_called()


@pytest.mark.parametrize("timeout", [0, -1, True, float("nan"), float("inf"), "2", None])
def test_finite_positive_timeout_only(timeout):
    with pytest.raises(OSError):
        t.open_tunnel(API, timeout)
    socket.socket.assert_not_called()


@pytest.mark.parametrize("host,port", [(API, None), ("telegram.org", 1), (API, 65535)])
@pytest.mark.parametrize("address", [b"\x01" + bytes(4), b"\x04" + bytes(16), b"\x03\x03xyz"])
def test_remote_dns_only_with_fragmented_proxy_reply(stream, host, port, address, monkeypatch):
    if port:
        monkeypatch.setenv("TELEGRAM_PROXY_URL", f"socks5h://127.0.0.1:{port}")
    else:
        assert t.proxy_url() == SOCKS
    stream.reply.extend(OK + address + b"\x08\x09next")
    assert t.open_tunnel(host, 3) is stream
    socket.socket.assert_called_once_with(socket.AF_INET, socket.SOCK_STREAM)
    assert stream.addresses == [("127.0.0.1", port or 10808)]
    assert stream.sent == [b"\x05\x01\x00",
                           b"\x05\x01\x00\x03"+bytes([len(host)])+host.encode()+b"\x01\xbb"]
    assert stream.reply == b"next" and not stream.closed
    assert all(0 < v <= 3 for v in stream.timeouts) and stream.timeouts[-1] == 3


@pytest.mark.parametrize("response", [
    b"", b"\x05", b"\x05\x02", b"\x04\x00", b"\x05\xff", b"\x05\x00\x05\x01\x00\x01",
    b"\x05\x00\x04\x00\x00\x01", b"\x05\x00\x05\x00\x01\x01",
    OK + b"\x01\x01", OK + b"\x03\x00", OK + b"\x04", OK + b"\xff",
])
def test_refused_or_truncated_socks_reply_has_no_fallback(response, stream):
    stream.reply.extend(response)
    with pytest.raises(OSError):
        t.open_tunnel(API, 2)
    assert stream.closed and len(stream.addresses) == 1
    assert socket.socket.call_count == 1


def test_whole_handshake_uses_one_budget(stream, monkeypatch):
    stream.reply.extend(OK + b"\x04" + bytes(18))
    times = iter(n / 10 for n in range(50))
    monkeypatch.setattr(t.time, "monotonic", lambda: next(times))
    with pytest.raises(TimeoutError):
        t.open_tunnel(API, 1)
    assert stream.closed and stream.reply
    assert stream.timeouts == sorted(stream.timeouts, reverse=True)


def test_unix_relay_accepts_only_bot_api_and_expects_raw_tls(stream, monkeypatch):
    monkeypatch.setenv("TELEGRAM_PROXY_URL", UNIX)
    assert t.proxy_url() == UNIX
    with pytest.raises(OSError):
        t.open_tunnel("telegram.org", 1)
    socket.socket.assert_not_called()
    assert t.open_tunnel(API, 1) is stream
    socket.socket.assert_called_once_with(socket.AF_UNIX, socket.SOCK_STREAM)
    assert stream.addresses == ["/run/zrd-telegram/api.sock"] and not stream.sent


@pytest.mark.parametrize("proxy", [UNIX, SOCKS])
def test_unreachable_proxy_does_not_disclose_addresses(proxy, stream, monkeypatch):
    monkeypatch.setenv("TELEGRAM_PROXY_URL", proxy)
    stream.connect = Mock(side_effect=ConnectionRefusedError("private"))
    with pytest.raises(OSError) as exc:
        t.open_tunnel(API, 1)
    assert stream.closed and "private" not in str(exc.value) and proxy not in str(exc.value)
    assert socket.socket.call_count == 1


def test_verified_tls_stays_inside_tunnel_and_ignores_environment(stream, monkeypatch):
    ctx = t.tls_context()
    assert ctx.check_hostname and ctx.verify_mode == ssl.CERT_REQUIRED
    assert ctx.cert_store_stats()["x509_ca"] > 0 and not ctx.keylog_filename
    wrapper = Mock(return_value=Mock())
    monkeypatch.setattr(ctx, "wrap_socket", wrapper)
    tunnel = Mock(return_value=stream)
    monkeypatch.setattr(t, "open_tunnel", tunnel)
    connection = t.TelegramHTTPSConnection(API, timeout=3, context=ctx)
    connection.connect()
    tunnel.assert_called_once_with(API, 3)
    wrapper.assert_called_once_with(stream, server_hostname=API)
    assert connection.sock is wrapper.return_value
    connection.close()


def test_https_rejects_retargeting_and_unverified_tls():
    with pytest.raises(OSError):
        t.TelegramHTTPSConnection(API, 80)
    ctx = t.tls_context()
    ctx.check_hostname = False
    with pytest.raises(OSError):
        t.TelegramHTTPSConnection(API, context=ctx)
    connection = t.TelegramHTTPSConnection(API)
    connection.set_tunnel("untrusted.invalid")
    with pytest.raises(OSError):
        connection.connect()
    socket.socket.assert_not_called()


def test_failed_tls_closes_tunnel_without_direct_attempt(stream, monkeypatch):
    ctx = t.tls_context()
    monkeypatch.setattr(ctx, "wrap_socket", Mock(side_effect=ssl.SSLCertVerificationError()))
    tunnel = Mock(return_value=stream)
    monkeypatch.setattr(t, "open_tunnel", tunnel)
    with pytest.raises(ssl.SSLError):
        t.TelegramHTTPSConnection(API, context=ctx).connect()
    assert stream.closed and tunnel.call_count == 1


def test_isolated_script_has_no_application_import_or_network_dependency():
    script = """
import runpy, socket, ssl
def deny(*a, **k):
    raise AssertionError
socket.socket = socket.getaddrinfo = deny
module = runpy.run_path("services/bot/telegram_transport.py")
assert module["proxy_url"]() == "socks5h://127.0.0.1:10808"
"""
    result = subprocess.run([sys.executable, "-I", "-B", "-c", script],
                            capture_output=True, timeout=5, env={})
    assert result.returncode == 0 and not result.stdout and not result.stderr
