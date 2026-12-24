"""Repair the one approved private invitation without granting a listener session."""

from hashlib import sha256
import secrets
from unittest.mock import Mock

from sqlalchemy import text

from services.api.beta_invite import PATH, REASON
from services.bot.menu import GROUP
from tests.fixtures import OWNER_ID, signed
from tests.test_closed_access import OTHER, ROLES, open_session
from tests import test_closed_group
from tests.test_closed_group import build
from tests.test_membership_api import AUTH, CHECK


stage_engine = test_closed_group.stage_engine


def test_bind_only_pinned_invite_and_keep_real_membership_gate(stage_engine, monkeypatch):
    url = "https://t.me/" + "+synthetic_invite"
    monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", sha256(url.encode()).hexdigest())
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    verifier.group_invite.return_value = None
    local = {"host": "127.0.0.1:18782"}
    with build(stage_engine, key, verifier, local_proxy=True, initial_roles=ROLES) as api:
        open_session(api, key, OWNER_ID)
        api.cookies.clear()
        assert api.post(PATH, content=url).status_code == 404
        assert api.post(PATH, content=url, headers={**local, "x-forwarded-for": "localhost"}).status_code == 404
        assert api.post(PATH, content=url, headers=local).status_code == 409
        with stage_engine.begin() as db:
            db.execute(text("""UPDATE beta_access SET revision=2,chat_id=:gid,
                operator_group_id=:gid,operator_approved_at=clock_timestamp()"""), {"gid": GROUP})
        assert api.post(PATH, content=url + "x", headers=local).status_code == 422
        result = api.post(PATH, content=url + "\n", headers=local)
        assert result.json() == {"invite": "bound", "revision": 2}
        assert url not in result.text
        assert api.post(PATH, content=url, headers=local).json()["invite"] == "already_bound"
        with stage_engine.connect() as db:
            audit = db.execute(text("SELECT diff::text FROM audit_log WHERE reason=:r"),
                               {"r": REASON}).scalar_one()
            assert url not in audit
        verifier.check_first.return_value = False
        denied = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert denied["communities"] == [{"label": "Основная группа", "invite_url": url, "member": False}]
        assert "access_token" not in denied
        assert api.get("/radio/first").status_code == 401
        verifier.check_first.return_value = True
        joined = api.post(CHECK, json={"check_token": denied["check_token"]})
        assert joined.json()["me"]["role"] == "user"
        assert api.get("/api/v1/radio/access", headers={"cookie":
            "__Secure-zrd-radio=" + joined.cookies["__Secure-zrd-radio"]}).status_code == 204
        verifier.check_first.return_value = False
        assert api.get("/api/v1/radio/access", headers={"cookie":
            "__Secure-zrd-radio=" + joined.cookies["__Secure-zrd-radio"]}).status_code == 403
        assert verifier.check.call_count == 0
