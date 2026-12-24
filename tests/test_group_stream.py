"""One subscription lifecycle with signed fixtures and isolated PostgreSQL."""

import secrets
from types import SimpleNamespace
from unittest.mock import Mock

import httpx

from services.api import listen
from services.bot.membership import MembershipUnavailable
from tests.fixtures import OWNER_ID, signed
from tests.test_closed_access import COOKIE, OTHER, ROLES, open_session
from tests.test_closed_group import build
from tests.test_membership_api import AUTH, CHECK
from tests import test_closed_access, test_live_uploads

stage_engine = test_closed_access.stage_engine
icecast = test_live_uploads.icecast


def test_stream_requires_current_subscription_even_with_old_cookie(stage_engine, icecast, monkeypatch):
    key, verifier = secrets.token_hex(32), Mock()
    clock = Mock(return_value=100)
    monkeypatch.setattr(listen, "time", SimpleNamespace(monotonic=clock))
    verifier.check_first.return_value = True
    verifier.group_invite.return_value = "https://t.me/+example_invite"
    with build(stage_engine, key, verifier, initial_roles=ROLES, local_proxy=True) as api:
        owner, _ = open_session(api, key, OWNER_ID)
        assert api.post("/api/v1/admin/testers/group-beta", headers=owner,
                        json={"enabled": True, "expected_revision": 1}).status_code == 200
        api.cookies.clear()
        path = "/radio/first"
        assert api.get(path).status_code == 401
        verifier.check_first.return_value = False
        gate = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert gate["membership_required"] and "access_token" not in gate
        assert gate["communities"][0]["invite_url"] == verifier.group_invite.return_value
        assert api.get(path).status_code == 401
        verifier.check_first.return_value = True
        joined = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert joined.json()["me"] == {"role": "user", "group_beta": True, "city_id": None}
        cookie = {"Cookie": COOKIE + "=" + joined.cookies[COOKIE]}
        verifier.check_first.side_effect = MembershipUnavailable()
        assert api.get(path, headers=cookie).status_code == 503
        verifier.check_first.side_effect = None

        async def chunks():
            yield b"subscribed"
            clock.return_value = 113
            verifier.check_first.return_value = False
            yield b"blocked"

        icecast.return_value = httpx.Response(200, headers={"Content-Type": "audio/mpeg"},
                                             content=chunks())
        stream = api.get(path, headers=cookie)
        assert stream.status_code == 200 and stream.content == b"subscribed"
        assert api.get(path, headers=cookie).status_code == 401
        observations = api.get("/_maintenance/membership", headers={"host": "127.0.0.1:18781"}).json()
        evidence = next(entry for entry in observations["checks"]
                        if entry["request"] == joined.headers["x-request-id"])
        assert evidence["radio_audio_started"] and evidence["radio_revoked"]
        gate = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        verifier.check_first.return_value = True
        restored = api.post(CHECK, json={"check_token": gate["check_token"]})
        assert restored.json()["account_id"] == joined.json()["account_id"]
        new_cookie = {"Cookie": COOKIE + "=" + restored.cookies[COOKIE]}
        assert api.get("/api/v1/radio/access", headers=new_cookie).status_code == 204
        assert api.get(path, headers=cookie).status_code == 401
        verifier.check_first.return_value = False
        assert api.get(path, headers=new_cookie).status_code == 403
        assert api.get(path, headers=new_cookie).status_code == 401
