"""The beta may replace only the known misbound invitation for the approved group."""

from hashlib import sha256
from unittest.mock import Mock, MagicMock
import secrets

import pytest
from sqlalchemy import text

from services.api import beta_join_target
from services.api.settings import current
from services.bot.membership import InviteMismatch
from services.bot.menu import GROUP
from tests import test_closed_group
from tests.fixtures import OWNER_ID, signed
from tests.test_closed_access import OTHER, ROLES, open_session
from tests.test_closed_group import build
from tests.test_membership_api import AUTH, CHECK

stage_engine = test_closed_group.stage_engine
HOST = {"host": "127.0.0.1:18782"}


@pytest.mark.parametrize("kind", ["public", "primary", "missing", "foreign"])
def test_correct_only_the_misbound_invite(stage_engine, monkeypatch, kind):
    old = "https://t.me/" + "+wrong_channel_fixture"
    new = "https://t.me/group_test" if kind != "primary" else "https://t.me/" + "+right_group_fixture"
    monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", sha256(old.encode()).hexdigest())
    bot = MagicMock()
    api_bot = bot.return_value.__enter__.return_value
    chat = {"id": GROUP, "type": "supergroup", "is_forum": True}
    if kind in ("public", "foreign"):
        chat["username"] = "group_test"
    elif kind == "primary":
        chat["invite_link"] = new
    api_bot.chat_info.return_value = chat, {"status": "administrator"}
    monkeypatch.setattr(beta_join_target, "BotAPI", bot)
    verifier = Mock()
    verifier.check_first.return_value = True
    links = Mock()
    links.verify_links.return_value = True
    if kind == "foreign":
        links.verify_links.side_effect = InviteMismatch()
    monkeypatch.setattr(beta_join_target, "MembershipClient", lambda _: links)

    key = secrets.token_hex(32)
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
                           jsonb_set(settings,'{membership,invite_urls,0}',to_jsonb(CAST(:old AS text))),
                           id,'Initial beta fixture'
                    FROM config_versions JOIN config_head ON id=current_id
                    RETURNING id
                ) UPDATE config_head SET current_id=(SELECT id FROM rev)
            """), {"old": old})
        verifier.check_first.return_value = False
        gate = api.post(AUTH, json={"init_data": signed(key, OTHER)}).json()
        assert gate["communities"][0]["invite_url"] == old
        path = beta_join_target.PATH
        assert api.post(path).status_code == 404
        assert api.post(path, headers={**HOST, "x-forwarded-for": "localhost"}).status_code == 404
        repair = api.post(path, headers=HOST)
        if kind in ("missing", "foreign"):
            assert repair.status_code == 409
            with stage_engine.connect() as db:
                assert current(db).settings["membership"]["invite_urls"][0] == old
            if kind == "missing":
                assert api.get(path, headers=HOST).json() == {
                    "group": GROUP, "type": "supergroup", "replacement": "correct_invite_needed"}
            return
        assert repair.status_code == 200 and old not in repair.text and new not in repair.text
        assert repair.json() == {"invite": kind, "revision": 3}
        api_bot.chat_info.assert_called_once_with(GROUP)
        with stage_engine.connect() as db:
            policy = current(db).settings["membership"]
            assert policy["chat_ids"][0] == GROUP and policy["invite_urls"][1] == ""
            assert policy["invite_urls"][0] == new
        check = {"check_token": gate["check_token"]}
        rejected = api.post(CHECK, json=check).json()
        assert rejected["communities"] == [{"label": "Основная группа", "invite_url": new, "member": False}]
        assert rejected["check_token"] == gate["check_token"]
        verifier.check_first.return_value = True
        assert api.post(CHECK, json=check).json()["me"]["role"] == "user"
