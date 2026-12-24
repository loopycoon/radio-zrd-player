"""Closed admissions with actual PostgreSQL, signed fixtures and offline Telegram."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
from sqlalchemy import text

from services.api import listen
from tests import test_closed_access, test_live_uploads
from tests.fixtures import OWNER_ID, signed
from tests.test_api import URL
from tests.test_closed_access import ADMIN_ID, COOKIE, OTHER, PAIR, approvals, open_session
from tests.test_closed_group import build
from tests.test_membership_api import AUTH, CHATS, CHECK, auth

stage_engine = test_closed_access.stage_engine
icecast = test_live_uploads.icecast
TESTERS = URL + "/admin/testers"
ENTRY = {"telegram_id": str(OTHER)}
ENTRY_PATH = TESTERS + "/" + str(OTHER)
GROUP = TESTERS + "/group-beta"
ENABLE = {"enabled": True, "expected_revision": 1}
DISABLE = {"enabled": False, "expected_revision": 2}


def test_only_owner_can_manage_strict_additional_ids(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    with build(stage_engine, key, verifier) as api:
        owner, _ = open_session(api, key, OWNER_ID)
        admin, _ = open_session(api, key, ADMIN_ID)
        assert api.get(TESTERS).status_code == 401
        assert api.get(TESTERS, headers=admin).status_code == 403
        assert api.post(TESTERS, headers=admin, json=ENTRY).status_code == 403
        assert api.delete(ENTRY_PATH, headers=admin).status_code == 403
        assert api.get(TESTERS, headers=owner).json() == {
            "items": [], "revision": 1, "group_beta": False}
        for uid in PAIR:
            response = api.post(TESTERS, headers=owner, json={"telegram_id": str(uid)})
            assert response.status_code == 409 and response.json()["error"]["code"] == "tester_protected"
            assert api.delete(TESTERS + "/" + str(uid), headers=owner).status_code == 409
        for value in (None, True, 123, "0123", "0", "١", "-1", "1.5", "+123", " 12", "12\n", str(2**52)):
            assert api.post(TESTERS, headers=owner, json={"telegram_id": value}).status_code == 422
        assert api.post(TESTERS, headers=owner, json=dict(ENTRY, role="admin")).status_code == 422
        assert api.delete(ENTRY_PATH, headers=owner).status_code == 404
        assert api.delete(TESTERS + "/01", headers=owner).status_code == 422
        assert api.post(TESTERS, headers=owner, json=ENTRY).json() == ENTRY
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 409
        second = {"telegram_id": str(2**52-1)}
        assert api.post(TESTERS, headers=owner, json=second).json() == second
        assert api.get(TESTERS, headers=owner).json()["items"] == [ENTRY, second]
        assert api.delete(ENTRY_PATH, headers=owner).json() == ENTRY
        assert api.get(TESTERS, headers=owner).json()["items"] == [second]
    with stage_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM users")) == 2
        audit = db.execute(text("""
            SELECT a.action,a.diff FROM audit_log a JOIN closed_testers t ON t.id=a.target_id
            JOIN users u ON u.id=a.actor_id WHERE u.role='owner' AND t.telegram_id=:id
            ORDER BY a.created_at
        """), {"id": OTHER}).all()
        assert audit == [("tester.granted", {"active": [False, True]}),
                         ("tester.revoked", {"active": [True, False]})]


def test_group_beta_explicit_approval_signature_subscription_and_close(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    with build(stage_engine, key, verifier) as api:
        owner, _ = open_session(api, key, OWNER_ID)
        admin, _ = open_session(api, key, ADMIN_ID)
        assert api.post(GROUP, json=ENABLE).status_code == 401
        assert api.post(GROUP, headers=admin, json=ENABLE).status_code == 403
        for invalid in [dict(ENABLE, enabled=1), dict(ENABLE, expected_revision=True),
                        dict(ENABLE, main_group=CHATS[1]), {"enabled": True}]:
            assert api.post(GROUP, headers=owner, json=invalid).status_code == 422
        assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
        assert api.post(GROUP, headers=owner, json=ENABLE).json() == {
            "group_beta": True, "revision": 2}
        assert api.post(GROUP, headers=owner, json=ENABLE).status_code == 409
        assert api.get(TESTERS, headers=owner).json() == {
            "items": [], "revision": 2, "group_beta": True}
        verifier.reset_mock()
        assert api.post(AUTH, json={"init_data": signed("wrong", OTHER)}).status_code == 401
        verifier.check_first.assert_not_called()
        verifier.check_first.return_value = False
        verifier.group_invite.return_value = "https://" + "t.me/+syntheticEntry"
        gate = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert gate["membership_required"] and "access_token" not in gate
        assert gate["communities"] == [{
            "member": False, "label": "Основная группа",
            "invite_url": verifier.group_invite.return_value}]
        verifier.check_first.assert_called_once_with(OTHER, CHATS)
        verifier.group_invite.assert_called_once_with(CHATS[0])
        verifier.check_first.return_value = True
        response = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert response.json()["me"] == {"role": "user", "city_id": None, "group_beta": True}
        headers = auth(response.json()["access_token"])
        cookie = {"Cookie": COOKIE + "=" + response.cookies[COOKIE]}
        for path in ("/radio/first", "/radio/on-air"):
            assert api.get(URL + path, headers=headers).status_code == 200
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 204
        assert api.get(URL + "/uploads/options", headers=headers).status_code == 403
        assert api.get(TESTERS, headers=headers).status_code == 403
        assert api.post(GROUP, headers=headers, json=DISABLE).status_code == 403
        # An individual change must not interrupt a group member's stream.
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        assert api.delete(ENTRY_PATH, headers=owner).status_code == 200
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 204
        verifier.check_first.return_value = False
        verifier.group_invite.return_value = "https://example.invalid/"
        gate = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert gate["communities"][0]["invite_url"] is None
        assert api.post(GROUP, headers=owner, json=DISABLE).json() == {
            "group_beta": False, "revision": 3}
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 401
        assert api.get(URL + "/me", headers=headers).status_code == 401
        assert api.post(CHECK, json={"check_token": gate["check_token"]}).status_code == 401
        assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
        for role, staff in [("admin", admin), ("owner", owner)]:
            profile = api.get(URL + "/me", headers=staff).json()
            assert profile["role"] == role and "group_beta" not in profile
        verifier.check.assert_not_called()
    with stage_engine.connect() as db:
        rows = db.execute(text("""
            SELECT diff FROM audit_log JOIN users ON users.id=actor_id
            WHERE action='beta.changed' AND role='owner' ORDER BY audit_log.created_at
        """)).scalars().all()
        assert rows == [{"group_beta": [False, True], "revision": [1, 2]},
                        {"group_beta": [True, False], "revision": [2, 3]}]


def test_mismatched_deployment_never_opens_group(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check.return_value = (True, True)
    for group in (None, CHATS[1]):
        with build(stage_engine, key, verifier, group=group) as api:
            entered = api.post(AUTH, json={"init_data": signed(key, OWNER_ID)}).json()
            owner = auth(entered["access_token"])
            assert api.post(URL + "/cities/manual", headers=owner,
                            json={"city": "Тест", "region": "Область"}).status_code == 200
            assert api.post(GROUP, headers=owner, json=ENABLE).status_code == 409
            assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
            assert api.get(TESTERS, headers=owner).json()["group_beta"] is False


def test_group_closure_shuts_cityless_stream_and_keeps_testers(stage_engine, icecast, monkeypatch):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    clock = Mock(return_value=100)
    monkeypatch.setattr(listen, "time", SimpleNamespace(monotonic=clock))
    with build(stage_engine, key, verifier) as api, build(stage_engine, key, verifier) as player:
        owner, _ = open_session(api, key, OWNER_ID)
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        assert api.post(GROUP, headers=owner, json=ENABLE).status_code == 200
        reply = player.post(AUTH, json={"init_data": signed(key, OTHER)})
        headers = auth(reply.json()["access_token"])
        cookie = {"Cookie": COOKIE + "=" + reply.cookies[COOKIE]}

        async def chunks():
            yield b"before"
            assert api.post(GROUP, headers=owner, json=DISABLE).status_code == 200
            clock.return_value = 105
            yield b"after"

        icecast.return_value = httpx.Response(200, headers={"Content-Type": "audio/mpeg"},
                                             content=chunks())
        response = player.get("/radio/first", headers=cookie)
        assert response.status_code == 200 and response.content == b"before"
        assert player.get("/radio/first", headers=cookie).status_code == 401
        assert player.get(URL + "/me", headers=headers).json() == {"role": "user", "city_id": None}
        assert player.get(URL + "/radio/first", headers=headers).status_code == 403


def test_tester_needs_signed_membership_and_revocation_ends_all_access(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    with build(stage_engine, key, verifier) as api:
        owner, _ = open_session(api, key, OWNER_ID)
        verifier.reset_mock()
        assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        assert api.post(AUTH, json={"init_data": signed("wrong", OTHER)}).status_code == 401
        verifier.check_first.assert_not_called()
        verifier.check_first.return_value = False
        payload = {"init_data": signed(key, OTHER)}
        gate = api.post(AUTH, json=payload).json()
        assert gate["membership_required"] and len(gate["communities"]) == 1
        assert "access_token" not in gate
        assert api.post(AUTH, json=payload).status_code == 401
        verifier.check_first.assert_called_once_with(OTHER, CHATS)
        with stage_engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM users")) == 1
        verifier.check_first.return_value = True
        response = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert response.json()["me"] == {"role": "user", "city_id": None}
        headers = auth(response.json()["access_token"])
        cookie = {"Cookie": COOKIE + "=" + response.cookies[COOKIE]}
        assert api.post(URL + "/cities/manual", headers=headers,
                        json={"city": "Тест", "region": "Область"}).status_code == 200
        assert api.get(TESTERS, headers=headers).status_code == 403
        assert api.get(URL + "/moderation/tracks", headers=headers).status_code == 403
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 204
        assert api.get(URL + "/uploads/options", headers=headers).status_code == 200
        other_headers, _ = open_session(api, key, OTHER)
        verifier.check_first.return_value = False
        pending = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert api.delete(ENTRY_PATH, headers=owner).status_code == 200
        assert api.get(URL + "/me", headers=other_headers).status_code == 401
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 401
        assert api.get("/radio/first", headers=cookie).status_code == 401
        assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        assert api.get(URL + "/me", headers=headers).status_code == 401
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 401
        assert api.post(CHECK, json={"check_token": pending["check_token"]}).status_code == 401
        verifier.check.assert_not_called()
        assert approvals(stage_engine) == ["owner"]


def test_revocation_during_get_chat_member_cannot_issue_session(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    started, release = Event(), Event()

    def wait(uid, chats):
        assert uid == OTHER and chats == CHATS
        started.set()
        assert release.wait(10)
        return True

    with build(stage_engine, key, verifier) as api, ThreadPoolExecutor(1) as pool:
        owner, _ = open_session(api, key, OWNER_ID)
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        verifier.check_first.side_effect = wait
        login = pool.submit(api.post, AUTH, json={"init_data": signed(key, OTHER)})
        try:
            assert started.wait(10)
            assert api.delete(ENTRY_PATH, headers=owner).status_code == 200
            assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        finally:
            release.set()
        rejected = login.result(timeout=10)
        assert rejected.status_code == 401 and "set-cookie" not in rejected.headers
        with stage_engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM users")) == 1
            assert db.scalar(text("SELECT count(*) FROM sessions")) == 1
            assert not db.scalar(text("SELECT count(*) FROM membership_checks"))


def test_existing_grant_does_not_extend_unbound_pair_scope(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    with build(stage_engine, key, verifier) as api:
        owner, _ = open_session(api, key, OWNER_ID)
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        tester, cookie = open_session(api, key, OTHER)
    verifier.reset_mock()
    with build(stage_engine, key, verifier, closed_ids=PAIR) as api:
        assert api.get(TESTERS, headers=owner).status_code == 404
        assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
        assert api.get(URL + "/me", headers=tester).status_code == 401
        assert api.get(URL + "/radio/access", headers=cookie).status_code == 401
        verifier.check_first.assert_not_called()
        verifier.check.assert_not_called()


def test_owner_revocation_stops_active_connection(stage_engine, icecast, monkeypatch):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    clock = Mock(return_value=100)
    monkeypatch.setattr(listen, "time", SimpleNamespace(monotonic=clock))
    with build(stage_engine, key, verifier) as api, build(stage_engine, key, verifier) as player:
        owner, _ = open_session(api, key, OWNER_ID)
        assert api.post(TESTERS, headers=owner, json=ENTRY).status_code == 200
        _, cookie = open_session(player, key, OTHER)

        async def chunks():
            yield b"before"
            assert api.delete(ENTRY_PATH, headers=owner).status_code == 200
            clock.return_value = 105
            yield b"after"

        icecast.return_value = httpx.Response(200, headers={"Content-Type": "audio/mpeg"},
                                             content=chunks())
        response = player.get("/radio/first", headers=cookie)
        assert response.status_code == 200 and response.content == b"before"
        assert player.get("/radio/first", headers=cookie).status_code == 401
