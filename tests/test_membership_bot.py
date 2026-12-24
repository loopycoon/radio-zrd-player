"""Two-community membership, including authorization faults, without a network."""

import hashlib
import logging
import traceback
from urllib.parse import parse_qs

import httpx
import pytest

from services.bot import membership
from services.bot.membership import InviteMismatch, MembershipClient, MembershipUnavailable

TOKEN = "123456:synthetic-test-credential"
BOT = 123456
USER = 4_000_000_321
CHATS = (-1_000_000_000_001, -1_997_852_516_352)
URL = f"https://api.telegram.org/bot{TOKEN}/getChatMember"


def record(uid, status, **extra):
    return {"user": {"id": uid, "is_bot": uid == BOT}, "status": status, **extra}


class Telegram:
    def __init__(self):
        self.calls = []
        self.records = [record(BOT, "administrator"), record(BOT, "administrator"),
                        record(USER, "member"), record(USER, "left")]

    def __call__(self, request):
        assert request.method == "POST" and str(request.url) == URL
        assert "authorization" not in request.headers and "cookie" not in request.headers
        assert request.headers["accept-encoding"] == "identity"
        assert all(0 < value <= 5.5 for value in request.extensions["timeout"].values())
        params = parse_qs(request.read().decode())
        assert params.keys() == {"chat_id", "user_id"}
        self.calls.append((int(params["chat_id"][0]), int(params["user_id"][0])))
        data = self.records[(len(self.calls) - 1) % 4]
        if isinstance(data, Exception):
            raise data
        if isinstance(data, httpx.Response):
            return data
        return httpx.Response(200, json={"ok": True, "result": data})


@pytest.fixture
def telegram(monkeypatch):
    fake = Telegram()
    monkeypatch.setattr(membership, "telegram_http", lambda: httpx.MockTransport(fake))
    return fake


def test_main_group_reconnects_once_without_caching_or_trying_another_chat(telegram):
    telegram.records = [httpx.ConnectTimeout("relay"), record(BOT, "administrator"),
                        record(USER, "administrator"), httpx.Response(429, headers={"Retry-After": "5"})]
    verifier = MembershipClient(TOKEN)
    assert verifier.check_first(USER, CHATS)
    with pytest.raises(MembershipUnavailable) as error:
        verifier.check_first(USER, CHATS)
    assert error.value.retry_after == 5
    assert telegram.calls == [(CHATS[0], uid) for uid in (BOT, BOT, USER, BOT)]


def test_group_invite_only_from_exact_group_and_read_only(monkeypatch, caplog):
    link = "https://t.me/+example_invite"
    payload = {"id": CHATS[0], "type": "supergroup", "invite_link": link}

    def respond(request):
        assert request.url.path.endswith("/getChat")
        assert parse_qs(request.read().decode()) == {"chat_id": [str(CHATS[0])]}
        return httpx.Response(200, json={"ok": True, "result": payload})

    monkeypatch.setattr(membership, "telegram_http", lambda: httpx.MockTransport(respond))
    client = MembershipClient(TOKEN)
    monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", "0" * 64)
    assert client.group_invite(CHATS[0]) is None
    monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", hashlib.sha256(link.encode()).hexdigest())
    assert client.group_invite(CHATS[0]) == link
    for field, value in [("id", CHATS[1]), ("type", "channel"),
                         ("invite_link", "https://example.invalid"), ("invite_link", None)]:
        old = payload[field]
        payload[field] = value
        assert client.group_invite(CHATS[0]) is None
        payload[field] = old
    assert client.group_invite(1) is None
    assert TOKEN not in caplog.text and link not in caplog.text


def test_both_communities_checked_each_time_in_order(telegram, caplog):
    caplog.set_level(logging.DEBUG)
    client = MembershipClient(TOKEN)
    assert client.check(USER, CHATS) == (True, False)
    telegram.records[2:] = [record(USER, "left"), record(USER, "member")]
    assert client.check(USER, CHATS) == (False, True)
    assert telegram.calls == [(c, uid) for uid in (BOT, USER) for c in CHATS] * 2
    assert TOKEN not in caplog.text + repr(client)
    assert "api.telegram.org" not in caplog.text


@pytest.mark.parametrize("status,fields,expected", [
    ("creator", {}, True), ("administrator", {}, True), ("member", {}, True),
    ("restricted", {"is_member": True}, True), ("restricted", {"is_member": False}, False),
    ("left", {}, False), ("kicked", {}, False), ("pending", {}, False),
    ("join_request", {}, False),
])
def test_user_membership(status, fields, expected, telegram):
    telegram.records[2] = record(USER, status, **fields)
    assert MembershipClient(TOKEN).check(USER, CHATS) == (expected, False)
    assert len(telegram.calls) == 4


@pytest.mark.parametrize("index,status", [(0, "member"), (1, "restricted"), (1, "kicked")])
def test_missing_bot_admin_in_either_community_blocks_user_lookup(telegram, index, status):
    telegram.records[index] = record(BOT, status, is_member=True)
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).check(USER, CHATS)
    assert telegram.calls == [(chat, BOT) for chat in CHATS]


@pytest.mark.parametrize("uid,chats,token", [
    (0, CHATS, TOKEN), (True, CHATS, TOKEN), (2**52, CHATS, TOKEN), (BOT, CHATS, TOKEN),
    (USER, (CHATS[0], CHATS[0]), TOKEN), (USER, (CHATS[0], 1), TOKEN),
    (USER, (CHATS[0], -1_997_852_516_353), TOKEN), (USER, (CHATS[0],), TOKEN),
    (USER, CHATS, ""), (USER, CHATS, "1234:../getMe"), (USER, CHATS, "0:token"),
    (USER, CHATS, f"{2**52}:test"),
])
def test_invalid_identifiers_never_touch_transport(telegram, uid, chats, token):
    with pytest.raises(MembershipUnavailable):
        MembershipClient(token).check(uid, chats)
    assert not telegram.calls


@pytest.mark.parametrize("index,result", [
    (0, {"user": {"id": BOT}, "status": "administrator"}),
    (2, {"user": {"id": USER}, "status": "member"}),
    (0, record(USER, "administrator")), (1, {"user": {"id": BOT, "is_bot": False},
                                            "status": "administrator"}),
    (2, record(USER+1, "member")), (3, record(float(USER), "member")),
    (2, record(USER, "restricted")), (2, record(USER, "restricted", is_member=1)),
    (2, record(USER, "unknown")), (2, None), (2, []), (2, {}),
    (3, {"status": "member", "user": {"id": USER, "is_bot": True}}),
])
def test_invalid_result_never_grants_or_mislabels(telegram, index, result):
    telegram.records[index] = result
    with pytest.raises(MembershipUnavailable) as error:
        MembershipClient(TOKEN).check(USER, CHATS)
    assert error.value.retry_after is None


@pytest.mark.parametrize("status,delay,expected", [
    (429, 13, 13), (200, 8, 8), (429, 0, None), (429, True, None), (429, "9", None),
])
def test_rate_limit_no_automatic_retries(telegram, status, delay, expected):
    telegram.records[3] = httpx.Response(status, json={
        "ok": False, "error_code": 429, "description": URL, "parameters": {"retry_after": delay},
    })
    with pytest.raises(MembershipUnavailable) as error:
        MembershipClient(TOKEN).check(USER, CHATS)
    assert error.value.retry_after == expected
    assert len(telegram.calls) == 4


def test_rate_limit_header(telegram):
    telegram.records[0] = httpx.Response(429, headers={"Retry-After": "24"}, content=b"busy")
    with pytest.raises(MembershipUnavailable) as error:
        MembershipClient(TOKEN).check(USER, CHATS)
    assert error.value.retry_after == 24 and len(telegram.calls) == 1


@pytest.mark.parametrize("failure", [
    httpx.Response(302, headers={"Location": "https://other.invalid/" + TOKEN}),
    httpx.Response(403, json={"ok": False, "description": URL}),
    httpx.Response(503, text=TOKEN), httpx.Response(200, text=TOKEN),
    httpx.Response(200, json={"ok": 1, "result": record(USER, "member")}),
    httpx.Response(200, content=b" " * 65537), httpx.ReadTimeout(URL), httpx.ConnectError(URL),
    OSError(URL),
])
def test_no_redirect_retry_or_secret_in_exceptions_and_logs(failure, telegram, caplog):
    caplog.set_level(logging.DEBUG)
    telegram.records[2] = failure
    with pytest.raises(MembershipUnavailable) as error:
        MembershipClient(TOKEN).check(USER, CHATS)
    assert len(telegram.calls) == 3
    details = "".join(traceback.format_exception(error.value)) + caplog.text + repr(error.value)
    assert TOKEN not in details and "api.telegram.org" not in details
    assert error.value.__context__ is None


def test_total_deadline_stops_stale_result(telegram, monkeypatch):
    clock = iter([1.0, 1.0, 9.1])
    monkeypatch.setattr(membership, "monotonic", lambda: next(clock))
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).check(USER, CHATS)
    assert len(telegram.calls) == 1


PUBLIC = "https://t.me/SyntheticNews"
PRIVATE = "https://t.me/+DoNotTransmit_abc-1"


@pytest.fixture
def lookup(monkeypatch):
    registry = {
        "@SyntheticNews": {"id": CHATS[1], "type": "channel", "username": "syntheticNEWS"},
        str(CHATS[0]): {"id": CHATS[0], "type": "supergroup", "invite_link": PRIVATE},
    }
    seen = []

    def handle(request):
        assert str(request.url) == f"https://api.telegram.org/bot{TOKEN}/getChat"
        assert request.method == "POST"
        assert b"DoNotTransmit" not in request.read()
        assert "DoNotTransmit" not in str(request.headers)
        params = parse_qs(request.read().decode())
        assert params.keys() == {"chat_id"} and len(params["chat_id"]) == 1
        destination = params["chat_id"][0]
        seen.append(destination)
        result = registry[destination]
        if isinstance(result, Exception):
            raise result
        if isinstance(result, httpx.Response):
            return result
        return httpx.Response(200, json={"ok": True, "result": result})

    monkeypatch.setattr(membership, "telegram_http", lambda: httpx.MockTransport(handle))
    return registry, seen


@pytest.mark.parametrize("name_field", [
    {"username": "syntheticNEWS"},
    {"username": "alternate", "active_usernames": ["Alternate", "SYNTHETICNEWS"]},
    {"active_usernames": ["sYNThETICnews"]},
])
def test_public_first_then_exact_private_comparison(lookup, name_field, caplog):
    registry, seen = lookup
    registry["@SyntheticNews"] = {"id": CHATS[1], "type": "channel", **name_field}
    caplog.set_level(logging.DEBUG)
    assert MembershipClient(TOKEN).verify_links(CHATS, (PRIVATE, PUBLIC)) is True
    assert seen == ["@SyntheticNews", str(CHATS[0])]
    assert all(secret not in caplog.text for secret in (PRIVATE, PUBLIC, TOKEN, "DoNotTransmit"))


def test_invite_deletion_no_lookup_and_legacy_link(lookup):
    registry, seen = lookup
    assert MembershipClient("").verify_links(CHATS, ("", "")) is True
    assert not seen
    link = "https://t.me/joinchat/DoNotTransmit"
    registry[str(CHATS[0])]["invite_link"] = link
    assert MembershipClient(TOKEN).verify_links(CHATS, (link, "")) is True
    assert MembershipClient(TOKEN).verify_links(CHATS, ("", PUBLIC)) is True
    assert seen == [str(CHATS[0]), "@SyntheticNews"]


def test_foreign_public_id_stops_before_private_lookup(lookup):
    registry, seen = lookup
    registry["@SyntheticNews"]["id"] = CHATS[0]
    with pytest.raises(InviteMismatch) as failure:
        MembershipClient(TOKEN).verify_links(CHATS, (PRIVATE, PUBLIC))
    assert seen == ["@SyntheticNews"]
    assert str(failure.value) == "invite_mismatch"


@pytest.mark.parametrize("result", [
    {"type": "channel", "username": "SyntheticNews"},
    {"id": str(CHATS[1]), "type": "channel", "username": "SyntheticNews"},
    {"id": CHATS[1], "type": "channel", "username": "other"},
    {"id": CHATS[1], "type": "channel", "active_usernames": "SyntheticNews"},
    {"id": CHATS[1], "type": "channel", "active_usernames": [None]},
    {"id": CHATS[1], "username": "SyntheticNews"},
    {"id": CHATS[1], "type": "channel"},
])
def test_incomplete_or_unconfirmed_public_chat(lookup, result):
    registry, seen = lookup
    registry["@SyntheticNews"] = result
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).verify_links(CHATS, (PRIVATE, PUBLIC))
    assert seen == ["@SyntheticNews"]


@pytest.mark.parametrize("invitation", [None, PRIVATE.lower(), PRIVATE + "A", "", 123])
def test_other_or_absent_primary_invite_is_not_foreign_id(lookup, invitation):
    registry, seen = lookup
    chat = registry[str(CHATS[0])]
    chat.pop("invite_link")
    if invitation is not None:
        chat["invite_link"] = invitation
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).verify_links(CHATS, (PRIVATE, PUBLIC))
    assert seen == ["@SyntheticNews", str(CHATS[0])]


@pytest.mark.parametrize("bad", [
    "http://t.me/SyntheticNews", "https://t.me.invalid/SyntheticNews", PUBLIC + "?redirect=1",
    PRIVATE + "/path", "https://t.me/joinchat", "https://t.me/c/123/4", None,
])
def test_malformed_links_never_reach_telegram(lookup, bad):
    with pytest.raises(MembershipUnavailable):
        MembershipClient(TOKEN).verify_links(CHATS, (bad, PUBLIC))
    assert not lookup[1]


@pytest.mark.parametrize("failure,wait", [
    (httpx.ConnectTimeout(PRIVATE + TOKEN), None),
    (httpx.Response(302, headers={"Location": PRIVATE}), None),
    (httpx.Response(429, json={"ok": False, "description": PRIVATE,
                              "parameters": {"retry_after": 11}}), 11),
])
def test_link_lookup_failures_never_echo_secrets(lookup, failure, wait, caplog):
    registry, seen = lookup
    caplog.set_level(logging.DEBUG)
    registry[str(CHATS[0])] = failure
    with pytest.raises(MembershipUnavailable) as error:
        MembershipClient(TOKEN).verify_links(CHATS, (PRIVATE, PUBLIC))
    assert seen == ["@SyntheticNews", str(CHATS[0])]
    assert error.value.retry_after == wait
    report = "".join(traceback.format_exception(error.value)) + caplog.text
    assert all(secret not in report for secret in (TOKEN, PRIVATE, PUBLIC, "api.telegram.org"))
    assert error.value.__context__ is None
