"""No real configuration, network, Telegram accounts or side effects."""

from dataclasses import replace
import json
import socket
import ssl
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from services.bot import topic_probe as p

GROUP = -1000000000099
CHANNEL = GROUP - 1
BOT = 12345
OWNER = 92
TOKEN = f"{BOT}:" + "x" * 24
TOPIC = p.Target(TOKEN, "FixtureBot", OWNER, GROUP, 32, "32")
PRIVATE = replace(TOPIC, chat=CHANNEL, thread=None, name="")
NOW = 1_800_000_000
COMMAND = f"TEST {GROUP} 32"


@pytest.fixture(autouse=True)
def local(monkeypatch):
    monkeypatch.setattr(socket, "socket", lambda *a, **k: pytest.fail("network forbidden"))
    monkeypatch.setattr(p.time, "time", lambda: NOW)
    monkeypatch.setattr(p.time, "sleep", lambda _: None)
    monkeypatch.setattr(p.secrets, "token_hex", lambda _: "nonce")


def marker(target, *, send=False):
    purpose = "РАЗРЕШАЮ ОДИН ТЕСТ ДОСТАВКИ" if send else "ПРОВЕРКА ПРИЁМА"
    msg = {"message_id": 9, "date": NOW, "text": f"ZRD {purpose} nonce"}
    if target.thread is None:
        msg["chat"] = {"id": target.chat, "type": "channel"}
        return {"update_id": 8, "channel_post": msg}
    msg["text"] = f"/zrd_probe@{target.username.removeprefix('@')} {msg['text']}"
    msg.update({"from": {"id": OWNER, "is_bot": False},
                "chat": {"id": target.chat, "type": "supergroup"},
                "is_topic_message": True, "message_thread_id": target.thread})
    return {"update_id": 10, "message": msg}


class Client:
    def __init__(self, t=TOPIC, send=False):
        self.t = t
        self.calls = []
        self.bot = {"id": BOT, "username": "fixturebot", "is_bot": True}
        self.chat = {"id": t.chat, "type": "channel" if not t.thread else "supergroup",
                     "is_forum": bool(t.thread)}
        self.member = {"user": self.bot, "status": "administrator"}
        self.updates = [{"update_id": 1, "message": {"text": "unrelated-private"}},
                        marker(t, send=send)]
        self.hook = {"url": "", "pending_update_count": len(self.updates)}
        self.receipt = {"message_id": 12, "text": p.TEXT, "chat": self.chat,
                        "message_thread_id": t.thread, "is_topic_message": True}

    def call(self, method, params):
        self.calls.append((method, params))
        if method == "getUpdates":
            assert self.calls[-2] == ("getWebhookInfo", {})
            assert params == {"timeout": 0, "limit": 100}
        return {"getMe": self.bot, "getChat": self.chat, "getChatMember": self.member,
                "getWebhookInfo": self.hook, "getUpdates": self.updates,
                "sendMessage": self.receipt}[method]

    def run(self, *, send=False, answers=("EXCLUSIVE", "", COMMAND), **opts):
        inputs = iter(answers)
        p.probe(self, self.t, exclusive=opts.get("exclusive", True), send=send,
                prompt=lambda _: next(inputs), reload_target=opts.get("read", lambda: self.t))


def test_settings_from_helper_only():
    env = {"api": {"TELEGRAM_BOT_TOKEN": TOKEN}, "owner": {"OWNER_TELEGRAM_ID": str(OWNER)},
           "telegram": {"TELEGRAM_STORAGE_CHAT_ID": str(CHANNEL),
                        "TELEGRAM_GROUP_CHAT_ID": str(GROUP), "TELEGRAM_BOT_USERNAME": "FixtureBot"}}
    data = {"schema_version": 1, "community_group_id": GROUP,
            "topics": [{"name": "32", "message_thread_id": 32}]}
    helper = SimpleNamespace(read_env=lambda _, name: env[name], read_topics=lambda _: data)
    assert p.settings(helper, None) == PRIVATE
    assert p.settings(helper, 32) == TOPIC
    assert TOKEN not in repr(TOPIC)
    for bad in (0, -20, 33, True):
        with pytest.raises(p.Stop):
            p.settings(helper, bad)
    data["community_group_id"] = CHANNEL
    with pytest.raises(p.Stop):
        p.settings(helper, 32)


@pytest.mark.parametrize("target,verified", [(TOPIC, "topic_message"), (PRIVATE, "channel_post")])
def test_read_only_one_page(target, verified, capsys):
    client = Client(target)
    client.run()
    assert [m for m, _ in client.calls] == [
        "getMe", "getChat", "getWebhookInfo", "getWebhookInfo", "getUpdates"
    ]
    out = capsys.readouterr().out
    assert f"{verified}=verified" in out
    assert TOKEN not in out and "unrelated-private" not in out
    assert ("/zrd_probe@FixtureBot " in out) == (target.thread is not None)


@pytest.mark.parametrize("hook", [
    {"url": "https://private.invalid/hidden"}, {"url": None}, {"pending_update_count": 100},
    {"pending_update_count": -1}, {"allowed_updates": ["channel_post"]}, {"allowed_updates": None},
])
def test_existing_or_unknown_receiver_never_polled(hook):
    client = Client()
    client.hook.update(hook)
    with pytest.raises(p.Stop):
        client.run()
    assert "getUpdates" not in dict(client.calls)


def test_unauthorized_invocations_never_call_telegram(capsys):
    client = Client()
    with pytest.raises(p.Stop):
        client.run(exclusive=False)
    with pytest.raises(p.Stop):
        client.run(answers=("",))
    assert not client.calls
    for args in (["observe"], ["send-test", "--exclusive-polling"],
                 ["observe", "--exclusive-polling", TOKEN]):
        with pytest.raises(SystemExit):
            p.main(args)
    assert TOKEN not in capsys.readouterr().err


def test_webhook_appeared_while_waiting():
    client = Client()

    def changed():
        client.hook["url"] = "https://private.invalid/hidden"
        return TOPIC

    with pytest.raises(p.Stop, match="webhook_active"):
        client.run(read=changed)
    assert "getUpdates" not in dict(client.calls)


@pytest.mark.parametrize("patch", [
    {"from": {"id": OWNER + 1, "is_bot": False}}, {"from": {"id": OWNER, "is_bot": True}},
    {"sender_chat": {"id": GROUP}}, {"chat": {"type": "supergroup", "id": GROUP - 1}},
    {"message_thread_id": 33}, {"is_topic_message": False}, {"date": NOW - 1},
    {"date": NOW + 50}, {"edit_date": NOW}, {"forward_origin": {}}, {"text": "other"},
    {"via_bot": {}}, {"message_id": 0},
])
def test_wrong_marker_or_author_never_permits_send(patch):
    client = Client(send=True)
    client.updates[-1]["message"].update(patch)
    with pytest.raises(p.Stop, match="marker_unconfirmed"):
        client.run(send=True)
    assert "sendMessage" not in dict(client.calls)


def test_wrong_or_duplicated_channel_marker():
    client = Client(PRIVATE)
    client.updates.append(marker(PRIVATE))
    with pytest.raises(p.Stop, match="marker_unconfirmed"):
        client.run()
    assert sum(name == "getUpdates" for name, _ in client.calls) == 1
    client.updates.pop()
    client.updates[-1]["channel_post"]["chat"]["id"] = GROUP
    with pytest.raises(p.Stop, match="marker_unconfirmed"):
        client.run()


def test_expired_or_changed_configuration(monkeypatch):
    client = Client(send=True)
    with pytest.raises(p.Stop, match="configuration_changed"):
        client.run(send=True, read=lambda: replace(TOPIC, name="changed"))

    def delayed():
        monkeypatch.setattr(p.time, "time", lambda: NOW + p.TTL)
        return TOPIC

    with pytest.raises(p.Stop, match="expired"):
        client.run(send=True, read=delayed)
    assert "getUpdates" not in dict(client.calls)


def test_send_has_separate_opt_in_and_receipt(capsys):
    client = Client(send=True)
    client.run(send=True)
    writes = [body for name, body in client.calls if name == "sendMessage"]
    assert writes == [{"chat_id": GROUP, "message_thread_id": 32, "text": p.TEXT,
                       "protect_content": True, "disable_notification": True}]
    assert "topic_delivery=verified" in capsys.readouterr().out
    client = Client(send=True)
    client.receipt["message_thread_id"] = 99
    with pytest.raises(p.Stop, match="delivery_unknown"):
        client.run(send=True)
    assert sum(m == "sendMessage" for m, _ in client.calls) == 1


def test_send_rejects_channel_public_group_wrong_bot_and_wrong_destination():
    tests = [Client(PRIVATE, True), Client(send=True), Client(send=True),
             Client(send=True), Client(send=True), Client()]
    tests[1].chat["username"] = "public"
    tests[2].bot["username"] = "different"
    tests[3].member["status"] = "left"
    for client in tests:
        with pytest.raises(p.Stop):
            client.run(send=True, answers=("EXCLUSIVE", "", "TEST wrong"))
        assert "sendMessage" not in dict(client.calls)


def test_changed_settings_after_manual_confirmation_block_sending():
    client = Client(send=True)
    targets = iter([TOPIC, replace(TOPIC, thread=40)])
    with pytest.raises(p.Stop, match="configuration_changed"):
        client.run(send=True, read=lambda: next(targets))
    assert "sendMessage" not in dict(client.calls)


def test_linked_storage_channel_blocked_before_marker():
    client = Client(PRIVATE)
    client.chat["linked_chat_id"] = GROUP
    with pytest.raises(p.Stop, match="private_channel_required"):
        client.run()
    assert "getUpdates" not in dict(client.calls)


@pytest.mark.parametrize("status,delay,error", [
    (429, 14, "rate_limited retry_after=14"), (429, "not-a-number", "rate_limited"),
    (409, None, "conflict"), (503, None, "delivery_unknown"), (403, None, "rejected"),
    (302, None, "delivery_unknown"), (0, None, "delivery_unknown"),
])
def test_safe_transport_no_send_retry(status, delay, error):
    requests = []

    class Connection:
        def __init__(self, host, timeout):
            assert host == "api.telegram.org" and timeout == 12

        def request(self, method, path, data, headers):
            requests.append(method)
            assert path.endswith("/sendMessage")
            assert json.loads(data) == TOPIC.payload()
            if not status:
                raise OSError("private " + TOKEN)

        def getresponse(self):
            response = {"ok": False, "parameters": {"retry_after": delay}, "description": TOKEN}
            return SimpleNamespace(status=status, read=lambda _: json.dumps(response).encode())

        def close(self):
            pass

    api = p.Telegram(TOPIC, send=True, transport=SimpleNamespace(TelegramHTTPSConnection=Connection))
    with pytest.raises(p.Stop) as exc:
        api.call("sendMessage", TOPIC.payload())
    assert str(exc.value) == error and TOKEN not in str(exc.value)
    with pytest.raises(p.Stop, match="unsupported_request"):
        api.call("sendMessage", TOPIC.payload())
    assert requests == ["POST"]


def test_transport_blocks_destructive_or_filter_changing_requests():
    api = p.Telegram(TOPIC, send=False, transport=None)
    for method, data in [
        ("deleteWebhook", {}), ("setWebhook", {}), ("getUpdates", {"offset": -1}),
        ("getUpdates", {"allowed_updates": []}), ("sendMessage", TOPIC.payload()),
    ]:
        with pytest.raises(p.Stop, match="unsupported_request"):
            api.call(method, data)


@pytest.mark.parametrize("method,params,error,attempts", [
    ("getMe", {}, TimeoutError(TOKEN), 2),
    ("getMe", {}, ssl.SSLError(TOKEN), 1),
    ("getChat", {"chat_id": GROUP}, ConnectionError(TOKEN), 2),
    ("getUpdates", p.PAGE, TimeoutError(TOKEN), 1),
    ("sendMessage", TOPIC.payload(), TimeoutError(TOKEN), 1),
])
def test_only_safe_reads_may_retry(method, params, error, attempts):
    transport = Mock()
    connection = transport.TelegramHTTPSConnection
    connection.return_value.request.side_effect = error
    api = p.Telegram(TOPIC, send=True, transport=transport)
    with pytest.raises(p.Stop) as exc:
        api.call(method, params)
    assert TOKEN not in str(exc.value)
    assert connection.call_count == connection.return_value.close.call_count == attempts


def test_read_transient_gateway_failure_recovered_once():
    transport = Mock()
    connection = transport.TelegramHTTPSConnection
    response = Mock(status=200)
    response.read.return_value = b'{"ok": true, "result": {"url": ""}}'
    connection.return_value.getresponse.side_effect = [Mock(status=503), response]
    api = p.Telegram(TOPIC, send=False, transport=transport)
    assert api.call("getWebhookInfo", {}) == {"url": ""}
    assert connection.call_count == 2


@pytest.mark.parametrize("count", [99, 100, 101])
def test_reserves_room_for_marker_before_prompt(count, capsys):
    client = Client()
    client.hook["pending_update_count"] = count
    with pytest.raises(p.Stop, match="queue_full_or_unknown"):
        client.run(answers=("EXCLUSIVE",))
    assert "nonce" not in capsys.readouterr().out
    assert "getUpdates" not in dict(client.calls)


def test_one_slot_left_after_marker():
    client = Client()
    client.hook["pending_update_count"] = 98

    def arrived():
        client.hook["pending_update_count"] = 99
        return TOPIC

    client.run(read=arrived)
    assert sum(m == "getUpdates" for m, _ in client.calls) == 1


def test_privacy_mode_requires_exact_addressed_command(capsys):
    client = Client()
    client.bot["can_read_all_group_messages"] = False
    client.member["status"] = "member"
    client.run()
    assert "/zrd_probe@FixtureBot ZRD ПРОВЕРКА ПРИЁМА nonce" in capsys.readouterr().out
    for wrong in ("ZRD ПРОВЕРКА ПРИЁМА nonce", "/zrd_probe@OtherBot ZRD ПРОВЕРКА ПРИЁМА nonce"):
        client.updates[-1]["message"]["text"] = wrong
        with pytest.raises(p.Stop, match="marker_unconfirmed"):
            client.run()


def test_delayed_marker_rechecks_queue_and_sends_only_once(monkeypatch):
    client = Client(send=True)
    late = client.updates.pop()
    waits = []

    def wait(seconds):
        waits.append(seconds)
        if len(waits) == 2:
            client.updates.append(late)

    monkeypatch.setattr(p.time, "sleep", wait)
    client.run(send=True)
    assert waits == [1, 2]
    assert sum(m == "getWebhookInfo" for m, _ in client.calls) == 5
    assert [body for m, body in client.calls if m == "getUpdates"] == [
        {"timeout": 0, "limit": 100}
    ] * 3
    assert sum(m == "sendMessage" for m, _ in client.calls) == 1


@pytest.mark.parametrize("change,code", [
    ("webhook", "webhook_active_or_unknown"), ("queue", "queue_full_or_unknown"),
    ("filter", "update_filter_excludes_marker"), ("config", "configuration_changed"),
    ("ttl", "expired"),
])
def test_delay_cannot_bypass_checks(change, code, monkeypatch):
    client = Client(send=True)
    client.updates.clear()
    current = TOPIC

    def wait(_):
        nonlocal current
        if change == "webhook":
            client.hook["url"] = "https://private.invalid/"
        if change == "queue":
            client.hook["pending_update_count"] = 100
        if change == "filter":
            client.hook["allowed_updates"] = ["channel_post"]
        if change == "config":
            current = replace(TOPIC, thread=42)
        if change == "ttl":
            monkeypatch.setattr(p.time, "time", lambda: NOW + p.TTL)
        client.updates.append(marker(TOPIC, send=True))

    monkeypatch.setattr(p.time, "sleep", wait)
    with pytest.raises(p.Stop, match=code):
        client.run(send=True, read=lambda: current)
    assert sum(m == "getUpdates" for m, _ in client.calls) == 1
    assert "sendMessage" not in dict(client.calls)


def test_missing_marker_stops_after_three_reads_without_new_prompt(capsys):
    client = Client(PRIVATE)
    client.updates.clear()
    with pytest.raises(p.Stop, match="marker_unconfirmed"):
        client.run(answers=("EXCLUSIVE", ""))
    assert sum(m == "getUpdates" for m, _ in client.calls) == 3
    assert capsys.readouterr().out.count("nonce") == 1
