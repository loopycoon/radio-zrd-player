"""Real PostgreSQL and signed launches, with controlled getChatMember responses."""

import secrets
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api.main import create_app
from services.bot.membership import InviteMismatch, MembershipUnavailable
from tests.fixtures import OWNER_ID, signed
from tests.test_api import CONFIG, ORIGIN, URL, login

BOTH = (True, True)
CHATS = (-1000000008102, -1000000008104)
AUTH = URL + "/auth/telegram"
CHECK = URL + "/auth/membership"


@contextmanager
def gateway(engine, responses):
    key, client = secrets.token_hex(32), Mock()
    client.check.side_effect = responses
    with TestClient(create_app(engine, key, ORIGIN, membership_client=client)) as api:
        api.synthetic_secret = key
        yield api, client


def launch(api, uid):
    return api.post(AUTH, json={"init_data": signed(api.synthetic_secret, uid)})


def auth(token):
    return {"Authorization": "Bearer " + token}


@pytest.mark.parametrize("states", [(True, False), (False, True), (False, False),
                                    MembershipUnavailable(), (1, 1)])
def test_pending_is_not_a_session_and_refresh_is_bound(engine, states):
    with gateway(engine, [states, BOTH, (False, False)]) as (api, client):
        uid = 784
        raw = signed(api.synthetic_secret, uid)
        bad = api.post(AUTH, json={"init_data": raw+"x"})
        assert bad.status_code == 401
        client.check.assert_not_called()
        response = api.post(AUTH, json={"init_data": raw})
        gate = response.json()
        assert response.status_code == 200 and gate["membership_required"]
        assert "access_token" not in gate and "me" not in gate and str(uid) != gate["check_token"]
        assert all(c["invite_url"] is None for c in gate["communities"])
        client.check.assert_called_once_with(uid, CHATS)
        assert api.post(AUTH, json={"init_data": raw}).status_code == 401
        with engine.begin() as db:
            assert not db.scalar(text("SELECT count(*) FROM sessions"))
            assert not db.scalar(text("SELECT count(*) FROM users WHERE telegram_id=784"))
        handle = gate["check_token"]
        for path in ("/me", "/cities", "/radio/on-air", "/music/me", "/admin/config"):
            assert api.get(URL+path, headers=auth(handle)).status_code == 401
        assert api.post(CHECK, json={"check_token": handle, "user_id": OWNER_ID}).status_code == 422
        token = api.post(CHECK, json={"check_token": handle}).json()["access_token"]
        client.check.assert_called_with(uid, CHATS)
        assert api.get(URL+"/me", headers=auth(token)).json()["city_id"] is None
        assert api.post(CHECK, json={"check_token": handle}).status_code == 401
        assert launch(api, uid).json()["membership_state"] == "missing"
        assert client.check.call_count == 3


def test_expired_blocked_and_legacy_sessions(engine):
    with gateway(engine, [MembershipUnavailable(17), BOTH]) as (api, client):
        gate = launch(api, OWNER_ID).json()
        assert gate["membership_state"] == "unavailable" and gate["retry_after"] == 17
        assert api.post(CHECK, json={"check_token": gate["check_token"]}).json()["retry_after"] > 0
        assert client.check.call_count == 1
        with engine.begin() as db:
            db.execute(text("UPDATE membership_checks SET expires_at=now()"))
        assert api.post(CHECK, json={"check_token": gate["check_token"]}).status_code == 401
        token = launch(api, OWNER_ID).json()["access_token"]
        with engine.begin() as db:
            db.execute(text("UPDATE sessions SET membership_verified=false"))
        assert api.get(URL+"/me", headers=auth(token)).status_code == 401


def test_parallel_retry_creates_one_session(engine):
    started, release = Event(), Event()

    def verify(*args):
        if not started.is_set():
            started.set()
            return False, False
        release.wait(5)
        return BOTH

    with gateway(engine, verify) as (api, client):
        body = {"check_token": launch(api, 123).json()["check_token"]}
        started.clear()

        def recheck(*args):
            started.set()
            assert release.wait(5)
            return BOTH

        client.check.side_effect = recheck
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(api.post, CHECK, json=body)
            try:
                assert started.wait(4)
                other = api.post(CHECK, json=body).json()
                assert other["membership_state"] == "unavailable"
            finally:
                release.set()
            assert first.result().json()["access_token"]
        with engine.begin() as db:
            assert db.scalar(text("SELECT count(*) FROM sessions")) == 1
            assert not db.scalar(text("SELECT count(*) FROM membership_checks"))


def test_owner_updates_links_and_rollback(engine):
    with gateway(engine, [BOTH, BOTH, (False, True), (True, False)]) as (api, client):
        owner = login(api)
        regular = login(api, 314)
        field = "membership.invite_urls.0"

        def save(headers, patch):
            return api.patch(CONFIG, headers=headers, json={
                "expected_revision": 1, "reason": "Сверка привязки", "patch": patch})

        link = "https://t.me/+demo_not_a_real_invitation"
        assert save(regular, {field: link}).status_code == 403
        for invalid in ("https://t.me.evil.invalid/+bad", "javascript:alert(1)",
                        "https://t.me/+123456789", "https://t.me/proxy", "https://t.me/me?p=1"):
            assert save(owner, {field: invalid}).status_code == 422
        for patch in ({"membership.chat_ids.0": CHATS[1]}, {"membership.chat_ids.0": True},
                      {"membership.enabled": False}, {field: link, "membership.invite_urls.1": link}):
            assert save(owner, patch).status_code == 422
        client.verify_links.assert_not_called()
        client.verify_links.return_value = True
        assert save(owner, {field: link}).status_code == 200
        client.verify_links.assert_called_once_with(CHATS, (link, ""))
        assert launch(api, 723).json()["communities"][0]["invite_url"] == link
        with engine.begin() as db:
            assert link not in str(db.execute(text("SELECT diff FROM audit_log")).all())
        result = api.post(CONFIG+"/rollback", headers=owner, json={
            "revision": 1, "expected_revision": 2, "reason": "Откат приглашения"})
        assert result.status_code == 200
        assert launch(api, 724).json()["communities"][0]["invite_url"] is None


def test_links_require_telegram_confirmation_before_write_including_rollback(engine):
    with gateway(engine, [BOTH]) as (api, client):
        owner = login(api)
        links = ("https://t.me/+Synthetic_only", "https://t.me/Synthetic_Forum")
        patch = {f"membership.invite_urls.{i}": link for i, link in enumerate(links)}
        body = {"expected_revision": 1, "reason": "Два сообщества", "patch": patch}
        assert api.patch(CONFIG, headers=owner, json={**body, "reason": links[0]}).status_code == 422
        client.verify_links.assert_not_called()
        client.verify_links.side_effect = [InviteMismatch(), MembershipUnavailable(), None, True,
                                           InviteMismatch()]
        for status, code in [(422, "invite_mismatch"), (503, "invite_unverified"),
                             (503, "invite_unverified")]:
            response = api.patch(CONFIG, headers=owner, json=body)
            client.verify_links.assert_called_with(CHATS, links)
            assert response.status_code == status and response.json()["error"]["code"] == code
            assert not any(link in response.text for link in links)
            with engine.begin() as db:
                assert db.scalar(text("SELECT count(*) FROM config_versions")) == 1
                assert not db.scalar(text("SELECT count(*) FROM audit_log"))
        assert api.patch(CONFIG, headers=owner, json=body).status_code == 200
        body.update(expected_revision=2, patch={k: "" for k in patch})
        assert api.patch(CONFIG, headers=owner, json=body).status_code == 200
        failed = api.post(CONFIG+"/rollback", headers=owner, json={
            "expected_revision": 3, "revision": 2, "reason": "Проверка отката"})
        assert failed.status_code == 422 and failed.json()["error"]["code"] == "invite_mismatch"
        result = api.get(CONFIG, headers=owner).json()
        assert result["revision"] == 3 and not any(result["values"][k] for k in patch)


def test_malformed_token_in_real_client_fails_closed(engine):
    # No test injection. An invalid bot credential must not fall back to demo membership.
    with TestClient(create_app(engine, "invalid", ORIGIN)) as client:
        gate = client.post(AUTH, json={"init_data": signed("invalid")}).json()
        assert gate["membership_state"] == "unavailable"
        assert "access_token" not in gate


def test_radio_cookie_is_separate_requires_city_and_dies_with_session(engine):
    with gateway(engine, [(False, True), BOTH]) as (api, _):
        gate = launch(api, 379)
        assert "Max-Age=0" in gate.headers["set-cookie"]
        response = api.post(CHECK, json={"check_token": gate.json()["check_token"]})
        name = "__Secure-zrd-radio"
        cookie = response.cookies[name]
        flags = response.headers["set-cookie"].lower()
        assert all(x in flags for x in ("httponly", "secure", "path=/radio/", "samesite=none"))
        token = response.json()["access_token"]
        assert cookie != token

        def access(key):
            return api.get(URL+"/radio/access", headers={"Cookie": name+"="+key}).status_code

        assert access(cookie) == 401
        assert api.get(URL+"/me", headers=auth(cookie)).status_code == 401
        city = api.get(URL+"/cities", headers=auth(token)).json()["items"][0]["id"]
        assert api.patch(URL+"/me", json={"city_id": city}, headers=auth(token)).status_code == 200
        assert access(token) == 401 and access(cookie) == 204
        assert api.post(URL+"/auth/logout", headers=auth(token)).status_code == 200
        assert access(cookie) == 401


@pytest.mark.parametrize("old_limit,expected", [(20_000_000, 24_000_000), (19_500_000, 19_500_000)])
def test_upgrade_existing_configuration_keeps_owner_settings(engine, old_limit, expected):
    import json
    from pathlib import Path

    from alembic import command
    from alembic.config import Config

    from services.api.settings import current

    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.downgrade(cfg, "0004")
        old = json.loads(Path("config/defaults.json").read_text(encoding="utf-8"))
        del old["membership"]
        del old["uploads"]["max_storage_bytes"]
        old["uploads"]["max_file_bytes"] = old_limit
        old["uploads"]["daily_limit_per_user"] = 4
        previous = current(db)
        db.execute(text("""
            WITH previous AS (
              INSERT INTO config_versions(revision,settings,previous_id,change_reason)
              VALUES (:revision,CAST(:settings AS jsonb),:id,'before membership') RETURNING id
            ) UPDATE config_head SET current_id=(SELECT id FROM previous)
        """), {"settings": json.dumps(old), "revision": previous.revision+1, "id": previous.id})
        command.upgrade(cfg, "head")
        active = current(db)
        assert active.revision == previous.revision+3
        assert active.settings["membership"]["chat_ids"] == list(CHATS)
        assert active.settings["uploads"]["max_file_bytes"] == expected
        assert active.settings["uploads"]["max_storage_bytes"] == old_limit
        assert active.settings["uploads"]["daily_limit_per_user"] == 4
        assert db.scalar(text("SELECT settings FROM config_versions WHERE revision=:r"),
                         {"r": previous.revision+1}) == old
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action='config.migration.0005'")) == 1
        assert db.scalar(text("SELECT count(*) FROM audit_log WHERE action='config.migration.0007'")) == 1


def test_owner_cannot_lock_themselves_out_on_id_change_or_rollback(engine):
    with gateway(engine, [BOTH, MembershipUnavailable(), (False, True), BOTH,
                          MembershipUnavailable(), BOTH]) as (api, client):
        owner = login(api)
        new = -1000000000021
        body = {"expected_revision": 1, "reason": "Проверка доступа",
                "patch": {"membership.chat_ids.1": new}}
        for expected in (503, 422, 200):
            assert api.patch(CONFIG, headers=owner, json=body).status_code == expected
            client.check.assert_called_with(OWNER_ID, (CHATS[0], new))
        body = {"expected_revision": 2, "revision": 1, "reason": "Возврат"}
        for expected in (503, 200):
            assert api.post(CONFIG+"/rollback", headers=owner, json=body).status_code == expected
            client.check.assert_called_with(OWNER_ID, CHATS)


def test_permission_changed_during_verification_is_rechecked(engine):
    with gateway(engine, [BOTH]) as (api, client):
        owner = login(api)

        def changed(uid, chats):
            if uid == OWNER_ID:
                return BOTH
            result = api.patch(CONFIG, headers=owner, json={
                "expected_revision": 1, "patch": {"membership.chat_ids.1": -1000000000021},
                "reason": "Новая группа во время проверки"})
            assert result.status_code == 200
            return BOTH

        client.check.side_effect = changed
        gate = launch(api, 567).json()
        assert gate["membership_state"] == "unavailable"
        client.check.side_effect = [BOTH]
        result = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert result.json()["access_token"]
        client.check.assert_called_with(567, (CHATS[0], -1000000000021))
