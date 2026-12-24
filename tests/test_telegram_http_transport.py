"""Offline checks for both HTTPX entry points and mandatory proxy routing."""

import logging

import httpx
import pytest

from services.bot import http_transport
from services.bot.membership import MembershipClient, MembershipUnavailable
from services.bot.storage import BotAPI, StorageError

TOKEN = "712:synthetic-bot-token"
CHATS = (-1_000_000_000_001, -1_000_000_000_002)
SOCKS = "socks5h://127.0.0.1:10808"
UNIX = "unix:///run/zrd-telegram/api.sock"


@pytest.mark.parametrize("route,kwargs", [
    (SOCKS, {"proxy": SOCKS}), (UNIX, {"uds": "/run/zrd-telegram/api.sock"}),
])
def test_telegram_routes_preserve_https(monkeypatch, route, kwargs, caplog):
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("TELEGRAM_PROXY_URL", route)
    monkeypatch.setenv("HTTPS_PROXY", "http://untrusted.invalid")
    monkeypatch.setenv("NO_PROXY", "*")
    verify = object()
    monkeypatch.setattr(http_transport, "tls_context", lambda: verify)
    calls = []

    def respond(request):
        assert request.url.host == "api.telegram.org" and request.url.scheme == "https"
        calls.append(request.url.path.rsplit("/", 1)[1])
        if calls[-1] == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 712, "is_bot": True}})
        return httpx.Response(302, headers={"Location": "https://untrusted.invalid"})

    def create(**options):
        assert options == dict(kwargs, verify=verify, trust_env=False, retries=0)
        return httpx.MockTransport(respond)

    monkeypatch.setattr(httpx, "HTTPTransport", create)
    with BotAPI(TOKEN) as api:
        assert api.identity()["id"] == 712
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).check(123, CHATS)
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).verify_links(CHATS, ("https://t.me/Synthetic", ""))
    assert calls == ["getMe", "getChatMember", "getChat"]
    assert TOKEN not in caplog.text and "api.telegram.org" not in caplog.text


@pytest.mark.parametrize("route", [
    "", "direct", "https://remote.invalid", "socks5h://127.0.0.1:65536",
    "socks5h://remote.invalid:10808", "unix:///tmp/other.sock", TOKEN, SOCKS,
])
def test_unavailable_proxy_or_missing_socks_library_no_direct_fallback(monkeypatch, route, caplog):
    monkeypatch.setenv("TELEGRAM_PROXY_URL", route)
    monkeypatch.setattr(http_transport, "tls_context", object)
    attempts = []

    def fail(**options):
        attempts.append(options["proxy"])
        raise ImportError(TOKEN)

    monkeypatch.setattr(httpx, "HTTPTransport", fail)
    with pytest.raises(StorageError, match="proxy_unavailable") as storage:
        BotAPI(TOKEN)
    with pytest.raises(MembershipUnavailable) as membership:
        MembershipClient(TOKEN).check(123, CHATS)
    assert attempts == ([SOCKS, SOCKS] if route == SOCKS else [])
    for error in (storage, membership):
        assert error.value.__context__ is None and TOKEN not in str(error.value)
    assert TOKEN not in caplog.text


def test_injection_accepts_only_mock_transport():
    with pytest.raises(StorageError, match="proxy_unavailable"):
        BotAPI(TOKEN, transport=object())
    mock = httpx.MockTransport(lambda request: httpx.Response(200))
    assert http_transport.telegram_http(mock) is mock
