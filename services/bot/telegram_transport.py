"""Telegram over a local Xray SOCKS5 listener or the dedicated API relay.

The local proxy resolves the destination. TLS and HTTP always terminate here.
This module is also loaded by the isolated Ubuntu operator scripts.
"""

import http.client
import math
import os
import re
import socket
import ssl
import time


_HOSTS = ("api.telegram.org", "telegram.org")
_DEFAULT = "socks5h://127.0.0.1:10808"
_RELAY = "unix:///run/zrd-telegram/api.sock"
_CA_FILE = "/etc/ssl/certs/ca-certificates.crt"


def proxy_url() -> str:
    """Only these exact local endpoints are supported. An empty override is an error."""
    url = os.environ.get("TELEGRAM_PROXY_URL", _DEFAULT)
    if url == _RELAY:
        return url
    match = re.fullmatch(r"socks5h://127\.0\.0\.1:([1-9][0-9]{0,4})", url)
    if not match or int(match[1]) > 65535:
        raise OSError("Invalid Telegram proxy configuration")
    return url


def _validate(host, timeout):
    if type(host) is not str or host not in _HOSTS:
        raise OSError("Invalid Telegram destination")
    if (type(timeout) not in (int, float) or not 0 < timeout <= 2**31
            or not math.isfinite(timeout)):
        raise OSError("Invalid Telegram timeout")


def _remaining(deadline):
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("Telegram tunnel timed out")
    return left


def _read(sock, size, deadline):
    data = bytearray()
    while len(data) < size:
        sock.settimeout(_remaining(deadline))
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("Telegram proxy closed the connection")
        data.extend(chunk)
    return bytes(data)


def _socks5(sock, host, deadline):
    sock.settimeout(_remaining(deadline))
    sock.sendall(b"\x05\x01\x00")  # SOCKS v5, one method, no authentication.
    if _read(sock, 2, deadline) != b"\x05\x00":
        raise OSError("Telegram proxy refused negotiation")
    name = host.encode("ascii")
    sock.settimeout(_remaining(deadline))
    sock.sendall(b"\x05\x01\x00\x03" + bytes([len(name)]) + name + b"\x01\xbb")
    header = _read(sock, 4, deadline)
    if header[:3] != b"\x05\x00\x00":
        raise OSError("Telegram proxy refused the tunnel")
    # Drain exactly BND.ADDR + BND.PORT, leaving the stream ready for TLS.
    size = {1: 4, 4: 16}.get(header[3])
    if header[3] == 3:
        size = _read(sock, 1, deadline)[0]
    if not size:
        raise OSError("Invalid Telegram proxy reply")
    _read(sock, size + 2, deadline)


def open_tunnel(host: str, timeout: float) -> socket.socket:
    """Open a blocking tunnel to the requested HTTPS endpoint, without wrapping TLS."""
    _validate(host, timeout)
    deadline = time.monotonic() + timeout
    url = proxy_url()
    if url == _RELAY and host != "api.telegram.org":
        raise OSError("Invalid Telegram relay destination")
    sock = None
    try:
        if url == _RELAY:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            address = _RELAY.removeprefix("unix://")
        else:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            address = ("127.0.0.1", int(url.rpartition(":")[2]))
        sock.settimeout(_remaining(deadline))
        sock.connect(address)
        if url != _RELAY:
            _socks5(sock, host, deadline)
        _remaining(deadline)
        sock.settimeout(timeout)
        connected, sock = sock, None
        return connected
    except TimeoutError:
        raise TimeoutError("Telegram tunnel timed out") from None
    except ConnectionError:
        raise ConnectionError("Telegram proxy connection failed") from None
    except (OSError, OverflowError, ValueError):
        raise OSError("Telegram tunnel unavailable") from None
    finally:
        if sock is not None:
            sock.close()


def tls_context() -> ssl.SSLContext:
    """Use the OS CA bundle without ambient trust overrides or TLS key logging."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_verify_locations(cafile=_CA_FILE)
    return context


class TelegramHTTPSConnection(http.client.HTTPSConnection):
    """HTTPSConnection with a fixed destination policy and no direct fallback."""

    def __init__(self, host, port=443, *, timeout=10, context=None):
        _validate(host, timeout)
        if type(port) is not int or port != 443:
            raise OSError("Invalid Telegram port")
        if context is None:
            context = tls_context()
        if (not context.check_hostname or context.verify_mode != ssl.CERT_REQUIRED
                or context.keylog_filename):
            raise OSError("Unsafe Telegram TLS configuration")
        super().__init__(host, port, timeout=timeout, context=context)

    def connect(self):
        if self._tunnel_host is not None or self.port != 443:
            raise OSError("Invalid Telegram destination")
        deadline = time.monotonic() + self.timeout
        sock = open_tunnel(self.host, self.timeout)
        try:
            sock.settimeout(_remaining(deadline))
            sock = self._context.wrap_socket(sock, server_hostname=self.host)
            _remaining(deadline)
            sock.settimeout(self.timeout)
            self.sock = sock
        except BaseException:
            sock.close()
            raise
