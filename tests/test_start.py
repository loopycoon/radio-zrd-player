"""Private launch button. An in-memory Bot API receives all outbound calls."""

import json
import os
import socket
from unittest.mock import Mock

import httpx
import pytest

from services.bot import start


NOW = 1_800_000_000
BOT = 123456
TOKEN = f"{BOT}:" + "x" * 24
USER = 99
HOOK = {"url": "", "pending_update_count": 1, "allowed_updates": ["message", "channel_post"]}
IDENTITY = {"id": BOT, "is_bot": True, "username": "radio_zrd_example_bot"}


def command(n=100, **values):
    message = {"chat": {"type": "private", "id": USER}, "from": {"id": USER, "is_bot": False},
               "text": "/start", "date": NOW, **values}
    return {"update_id": n, "message": message}


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(socket, "socket", lambda *a, **k: pytest.fail("No network"))
    monkeypatch.setattr(start.time, "time", lambda: NOW)
    monkeypatch.setattr(start.time, "sleep", Mock())


def bot(monkeypatch, *replies):
    events = []
    records = iter(replies)

    def handle(request):
        assert request.method == "POST"
        assert request.url.host == "api.telegram.org" and request.url.scheme == "https"
        assert request.headers["accept-encoding"] == "identity"
        method = request.url.path.rsplit("/", 1)[-1]
        events.append((method, json.loads(request.content)))
        reply = next(records)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, httpx.Response):
            return reply
        return httpx.Response(200, json={"ok": True, "result": reply})

    monkeypatch.setattr(start, "telegram_http", lambda: httpx.MockTransport(handle))
    return events


@pytest.mark.parametrize("text", ["/start", f"/start@{IDENTITY['username'].upper()}", "/start test"])
def test_private_start(text, tmp_path, monkeypatch):
    events = bot(monkeypatch, IDENTITY, HOOK, [command(text=text)], {"message_id": 1}, {})
    assert start.run(TOKEN, tmp_path) == "webhook_active_or_unknown"
    assert [name for name, _ in events] == [
        "getMe", "getWebhookInfo", "getUpdates", "sendMessage", "getWebhookInfo",
    ]
    assert events[2][1] == {"timeout": 20, "limit": start.LIMIT}
    assert events[3][1] == {"chat_id": USER, "text": start.TEXT, "reply_markup": {
        "inline_keyboard": [[{"text": "Открыть RADIO ZRD",
                              "web_app": {"url": "https://radio-zrd.example.invalid/closed/"}}]]}}
    assert start.load_offset(tmp_path, BOT) == 101
    assert (tmp_path / "cursor").read_text() == f"{BOT} 101 {NOW}"
    assert (tmp_path / "cursor").stat().st_mode & 0o777 == 0o600


def test_no_reply_to_old_foreign_or_group(tmp_path, monkeypatch):
    others = [{"date": NOW-1}, {"date": NOW+11}, {"text": "/starter"}, {"text": "/start@another"},
              {"text": "ignore"}, {"forward_origin": {}}, {"via_bot": {}}, {"edit_date": NOW},
              {"chat": {"type": "supergroup", "id": USER}},
              {"chat": {"type": "private", "id": USER+1}},
              {"from": {"id": USER, "is_bot": True}}, {"business_connection_id": "id"}]
    updates = [command(n=i+1, **values) for i, values in enumerate(others)]
    updates.append({"update_id": 90, "channel_post": command()["message"]})
    events = bot(monkeypatch, IDENTITY, HOOK, updates, HOOK, [], {})
    start.run(TOKEN, tmp_path)
    assert [name for name, _ in events].count("sendMessage") == 0
    assert events[4][1] == {"offset": 91, "timeout": 20, "limit": start.LIMIT}
    assert start.sender(command(date=NOW-121), NOW-999, NOW) is None


@pytest.mark.parametrize(("response", "delay"), [
    (httpx.ReadTimeout("private"), 2),
    (httpx.Response(503, text="hidden"), 2),
    (httpx.Response(429, json={"parameters": {"retry_after": 15}}), 15),
])
def test_uncertain_send_durable_commit(tmp_path, monkeypatch, response, delay, capsys):
    events = bot(monkeypatch, IDENTITY, HOOK, [command()], response, IDENTITY, HOOK,
                 [command(), command(), command(n=101)], {"message_id": 1}, {})
    start.run(TOKEN, tmp_path)
    start.time.sleep.assert_called_once_with(delay)
    assert [name for name, _ in events].count("sendMessage") == 2
    assert events[6][1]["offset"] == 101
    assert start.load_offset(tmp_path, BOT) == 102
    assert "private" not in (tmp_path / "cursor").read_text()
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(("replies", "reason"), [
    ([dict(IDENTITY, username="wrong")], "wrong_bot"),
    ([IDENTITY, dict(HOOK, url="https://example.invalid/")], "webhook_active_or_unknown"),
    ([IDENTITY, {"url": ""}], "webhook_active_or_unknown"),
    ([IDENTITY, dict(HOOK, allowed_updates=["channel_post"])], "message_filter_disabled"),
    ([IDENTITY, HOOK, httpx.Response(409)], "conflict"),
])
def test_conflict_requires_manual_action_even_after_restart(tmp_path, monkeypatch, replies, reason):
    events = bot(monkeypatch, *replies)
    assert start.run(TOKEN, tmp_path) == reason
    assert (tmp_path / "paused").read_text() == reason
    assert start.run(TOKEN, tmp_path) == "manual_review_required"
    assert len(events) == len(replies)
    assert all(name in {"getMe", "getWebhookInfo", "getUpdates"} for name, _ in events)
    assert sum(name == "getUpdates" for name, _ in events) == int(reason == "conflict")


def test_no_send_before_commit_or_second_consumer(tmp_path):
    with start.locked(tmp_path) as save:
        with pytest.raises(BlockingIOError):
            with start.locked(tmp_path):
                pytest.fail()
        save("cursor", f"{BOT} 345 {NOW-7*86400}")
        assert start.load_offset(tmp_path, BOT) == 0
        with pytest.raises(start.Pause, match="cursor_invalid"):
            start.load_offset(tmp_path, BOT+1)
    api = Mock(side_effect=[HOOK, [command()]])
    with pytest.raises(OSError):
        start.page(api, BOT, 0, NOW, Mock(side_effect=OSError()))
    assert len(api.call_args_list) == 2


@pytest.mark.parametrize(("args", "relay"), [
    ([], "unix:///run/zrd-telegram/api.sock"), (["--exclusive-polling"], ""),
    (["--exclusive-polling"], "socks5h://127.0.0.1:10808"),
])
def test_refuse_before_credentials(monkeypatch, args, relay):
    monkeypatch.setattr(start.sys, "argv", ["start", *args])
    monkeypatch.setattr(os, "geteuid", lambda: 10001)
    monkeypatch.setattr(os, "getegid", lambda: 10001)
    monkeypatch.setenv("TELEGRAM_PROXY_URL", relay)
    with pytest.raises(SystemExit, match="authorization_or_relay_required"):
        start.main()
