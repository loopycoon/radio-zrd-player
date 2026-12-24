"""Sanitized diagnostic evidence for a real request and the raw Bot API state."""

from urllib.parse import parse_qs

import httpx
from sqlalchemy import text

from services.bot import membership
from services.bot.menu import GROUP
from tests import test_closed_group
from tests.fixtures import signed
from tests.test_closed_access import OTHER, ROLES
from tests.test_closed_group import build
from tests.test_membership_api import AUTH, CHECK

stage_engine = test_closed_group.stage_engine


def test_recheck_records_only_status_and_session(stage_engine, monkeypatch):
    secret = "123456:synthetic"
    response_state = "left"
    ids = []

    def respond(request):
        fields = parse_qs(request.read().decode())
        assert fields["chat_id"] == [str(GROUP)]
        uid = int(fields["user_id"][0])
        ids.append(uid)
        bot = uid == 123456
        status = "administrator" if bot else response_state
        return httpx.Response(200, json={"ok": True, "result": {
            "status": status, "user": {"id": uid, "is_bot": bot}}})

    monkeypatch.setenv("CLOSED_MAIN_GROUP_ID", str(GROUP))
    monkeypatch.setattr(membership, "telegram_http", lambda: httpx.MockTransport(respond))
    monkeypatch.setattr(membership.MembershipClient, "group_invite", lambda *_: None)
    with stage_engine.begin() as db:
        db.execute(text("UPDATE beta_access SET chat_id=:chat,revision=2"), {"chat": GROUP})
    with build(stage_engine, secret, membership.MembershipClient(secret),
               local_proxy=True, initial_roles=ROLES) as api:
        launch = api.post(AUTH, json={"init_data": signed(secret, OTHER)})
        token = launch.json()["check_token"]
        code = launch.headers["x-request-id"]
        host = {"host": "127.0.0.1:18781"}
        path = "/_maintenance/membership"
        response_state = "member"
        assert api.get(f"{path}/{code}").status_code == 404
        assert api.get(f"{path}/00000000-0000-0000-0000-000000000000", headers=host).status_code == 404
        direct = api.get(f"{path}/{code}", headers=host)
        assert direct.status_code == 200 and direct.json()["member"] is True
        assert direct.json()["telegram"][-1]["identity_match"] is True
        assert str(OTHER) not in direct.text and secret not in direct.text
        assert api.get("/radio/first").status_code == 401
        assert api.get(f"{path}/{code}", headers=host).status_code == 429
        joined = api.post(CHECK, json={"check_token": token})
        assert joined.json()["me"]["role"] == "user"
        assert api.post(CHECK, json={"check_token": token}).status_code == 401
        assert api.get(path).status_code == 404
        assert api.get(path, headers={**host, "x-real-ip": "127.0.0.1"}).status_code == 404
        report = api.get(path, headers=host)
        negative, success, expired = report.json()["checks"]
        assert negative["telegram"][-1]["status"] == "left"
        assert success["request"] == joined.headers["x-request-id"]
        assert success["phase"] == "session_issued" and success["challenge"] == "valid"
        assert success["group_matches_binding"] and success["primary_only"]
        assert success["telegram"][-1] == {
            "subject": "user", "http": 200, "identity_match": True, "status": "member"}
        assert expired["http"] == 401
        for private in (token, secret, str(OTHER), joined.json()["access_token"]):
            assert private not in report.text
    assert ids == [123456, OTHER] * 3
