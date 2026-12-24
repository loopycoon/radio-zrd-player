"""A controlled ordinary launch verifies a channel invite before publishing it."""

from hashlib import sha256
import secrets
import sys
from time import time
from types import ModuleType
from uuid import uuid4
from unittest.mock import MagicMock, Mock

from sqlalchemy import text

from services.api import beta_invite_trial
from services.api.beta_channel_policy import BETA_CHANNEL_ID
from services.api.beta_invite_trial import PATH
from services.api.settings import current
from services.bot.menu import GROUP
from tests import test_closed_group
from tests.fixtures import OWNER_ID, signed
from tests.test_closed_access import OTHER, ROLES, open_session
from tests.test_closed_group import build
from tests.test_membership_api import AUTH, CHECK

stage_engine = test_closed_group.stage_engine
HOST = {"host": "127.0.0.1:18782"}


def test_channel_switch_uses_verified_account_and_keeps_forum(stage_engine, monkeypatch):
    key, verifier = secrets.token_hex(32), Mock()
    new = "https://t.me/" + "+new_channel_invite"
    sha = sha256(new.encode()).hexdigest()
    api_factory = MagicMock()
    api_bot = api_factory.return_value.__enter__.return_value
    chat = {"id": BETA_CHANNEL_ID, "type": "channel"}
    member = {"status": "administrator", "can_invite_users": False}
    api_bot.chat_info.return_value = chat, member
    monkeypatch.setattr(beta_invite_trial, "BotAPI", api_factory)
    joined_channel = False

    def member_of(uid, chats):
        if uid == OWNER_ID:
            return True
        return uid == OTHER and chats[0] == BETA_CHANNEL_ID and joined_channel

    verifier.check_first.side_effect = member_of
    with build(stage_engine, key, verifier, local_proxy=True, initial_roles=ROLES) as api:
        open_session(api, key, OWNER_ID)
        api.cookies.clear()
        with stage_engine.begin() as db:
            db.execute(text("""UPDATE beta_access SET revision=2,chat_id=:gid,
                operator_group_id=:gid,operator_approved_at=clock_timestamp()"""), {"gid": GROUP})
        status = api.get(PATH, headers=HOST)
        assert status.json()["type"] == "channel" and status.json()["bot"] == "administrator"
        api_bot.chat_info.assert_called_with(BETA_CHANNEL_ID)
        probe = PATH + "?check_staff=true"
        assert api.get(probe).status_code == 404
        assert api.get(probe, headers=HOST).status_code == 409
        rejected = api.post(AUTH, json={"init_data": signed(key, OTHER)})
        gate = {"check_token": rejected.json()["check_token"]}
        data = {"invite": new, "support_code": rejected.headers["x-request-id"]}
        assert api.post(PATH + "/candidate", json=data).status_code == 404
        assert api.post(PATH + "/candidate", headers=HOST, json=data).json()["candidate"] == "subscriber_pending"
        commit = PATH + "/commit/" + sha
        assert api.post(commit, headers=HOST).status_code == 409
        joined_channel = True
        assert api.get(PATH + "/candidate/" + sha, headers=HOST).json()["candidate"] == "subscriber_confirmed"
        saved = api.post(commit, headers=HOST)
        assert saved.json() == {"invite": "bound", "revision": 2, "sha256": sha,
                                "chat_id": BETA_CHANNEL_ID}
        assert new not in saved.text
        assert api.post(commit, headers=HOST).json()["invite"] == "already_bound"
        verifier.check_first.reset_mock()
        read_menu = Mock(return_value={"result":"verified","http":200})
        monkeypatch.setattr(beta_invite_trial, "inspect_default", read_menu)
        report = api.get(probe, headers=HOST)
        read_menu.assert_called_once_with(key)
        assert report.json()["default_menu"] == {"result":"verified","http":200}
        assert report.json()["subscribed"] == {"owner": True, "admin": False}
        assert new not in report.text and not report.cookies
        assert [c.args for c in verifier.check_first.call_args_list] == [
            (uid, (BETA_CHANNEL_ID, GROUP)) for uid in (ROLES.owner, ROLES.admin)]
        with stage_engine.connect() as db:
            row = current(db)
            assert row.settings["membership"]["chat_ids"][0] == GROUP
            assert row.settings["membership"]["beta_channel"] == {
                "chat_id": BETA_CHANNEL_ID, "invite_url": new, "sha256": sha}
            assert db.scalar(text("SELECT chat_id FROM beta_access")) == GROUP
            journal = db.scalar(text("SELECT diff::text FROM audit_log WHERE action='config.beta_channel'"))
            assert new not in journal
        direct = api.get("/_maintenance/membership/" + rejected.headers["x-request-id"], headers=HOST)
        assert direct.json()["group"] == BETA_CHANNEL_ID and direct.json()["member"] is True
        joined = api.post(CHECK, json=gate)
        assert joined.json()["me"]["role"] == "user" and joined.cookies


def test_verified_pinned_invite_cutover_is_single_use_and_scoped(stage_engine, monkeypatch):
    key, verifier = secrets.token_hex(32), Mock()
    url = "https://t.me/" + "+approved_pinned_link"
    digest = sha256(url.encode()).hexdigest()
    api_factory = MagicMock()
    api_bot = api_factory.return_value.__enter__.return_value
    api_bot.chat_info.return_value = {"id": BETA_CHANNEL_ID, "type": "channel"}, {"status": "administrator"}
    monkeypatch.setattr(beta_invite_trial, "BotAPI", api_factory)
    monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", digest)
    support, probe = str(uuid4()), str(uuid4())
    nonce = secrets.token_hex(32)
    payload = {"nonce": nonce, "support_code": support, "probe_code": probe}
    ticket = ModuleType("services.api._beta_channel_approval")
    now = time()
    ticket.APPROVAL = {
        "valid_from": now - 1, "valid_until": now + 300, "revision": 2,
        "proof_sha256": sha256((support + ":" + probe).encode()).hexdigest(),
        "nonce_sha256": sha256(nonce.encode()).hexdigest(),
    }
    monkeypatch.setitem(sys.modules, ticket.__name__, ticket)
    verifier.check_first.return_value = True
    path = PATH + "/activate-pinned"
    with build(stage_engine, key, verifier, local_proxy=True, initial_roles=ROLES) as api:
        open_session(api, key, OWNER_ID)
        api.cookies.clear()
        with stage_engine.begin() as db:
            db.execute(text("""UPDATE beta_access SET revision=2,chat_id=:gid,
                operator_group_id=:gid,operator_approved_at=clock_timestamp()"""), {"gid": GROUP})
            db.execute(text("""
                WITH rev AS (
                    INSERT INTO config_versions(revision,settings,previous_id,change_reason)
                    SELECT revision+1,
                           jsonb_set(settings,'{membership,invite_urls,0}',to_jsonb(CAST(:url AS text))),
                           id,'Initial pinned invite'
                    FROM config_versions JOIN config_head ON id=current_id
                    RETURNING id
                ) UPDATE config_head SET current_id=(SELECT id FROM rev)
            """), {"url": url})
        assert api.post(path, json=payload).status_code == 404
        assert api.post(path, headers=HOST, json={**payload, "probe_code": str(uuid4())}).status_code == 404
        monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", "0" * 64)
        assert api.post(path, headers=HOST, json=payload).status_code == 409
        monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", digest)
        api_bot.chat_info.return_value = {"id": BETA_CHANNEL_ID, "type": "channel"}, {"status": "member"}
        assert api.post(path, headers=HOST, json=payload).status_code == 409
        api_bot.chat_info.return_value = {"id": BETA_CHANNEL_ID, "type": "channel"}, {"status": "administrator"}
        result = api.post(path, headers=HOST, json=payload)
        assert result.json() == {"invite": "bound", "chat_id": BETA_CHANNEL_ID,
                                 "revision": 3, "sha256": digest}
        assert url not in result.text and nonce not in result.text
        assert api.post(path, headers=HOST, json=payload).json()["invite"] == "already_bound"
        with stage_engine.connect() as db:
            row = current(db)
            policy = row.settings["membership"]
            assert policy["chat_ids"][0] == GROUP and policy["invite_urls"][0] == url
            assert policy["beta_channel"]["sha256"] == digest
            assert support in row.change_reason and url not in row.change_reason
        ticket.APPROVAL["valid_until"] = now - 1
        assert api.post(path, headers=HOST, json=payload).status_code == 404
