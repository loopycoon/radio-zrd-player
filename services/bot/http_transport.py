"""Telegram HTTPX uses a local proxy or a restricted gateway, never a direct pool."""

import re

import httpx

from .telegram_transport import proxy_url, tls_context


def telegram_http(transport: httpx.MockTransport | None = None) -> httpx.BaseTransport:
    if transport is not None:
        if not isinstance(transport, httpx.MockTransport):
            raise OSError("invalid_test_transport")
        return transport
    try:
        route = proxy_url()
        if route == "unix:///run/zrd-telegram/api.sock":
            # The gateway forwards a raw TLS stream. Keep Telegram as the HTTPS host and SNI.
            return httpx.HTTPTransport(
                uds="/run/zrd-telegram/api.sock", verify=tls_context(), trust_env=False, retries=0,
            )
        matched = re.fullmatch(r"socks5h://127\.0\.0\.1:([1-9][0-9]{0,4})", route)
        if matched and int(matched[1]) <= 65535:
            return httpx.HTTPTransport(
                proxy=route, verify=tls_context(), trust_env=False, retries=0,
            )
    except (OSError, ValueError, TypeError, ImportError, httpx.HTTPError, httpx.InvalidURL):
        pass
    # Do not expose a failed endpoint, credentials, or the exception chain.
    raise OSError("telegram_transport_unavailable")
