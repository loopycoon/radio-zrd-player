"""Only the two initial signed identities may use the approved main group alone."""

import secrets
from unittest.mock import Mock, call

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from services.api.main import create_app
from services.bot.membership import MembershipClient, MembershipUnavailable
from tests import test_closed_access, test_membership_bot
from tests.fixtures import OWNER_ID, signed
from tests.test_api import ORIGIN, URL
from tests.test_closed_access import ADMIN_ID, OTHER, PAIR, ROLES, approvals
from tests.test_membership_api import AUTH, BOTH, CHATS, CHECK, auth
from tests.test_membership_bot import BOT, TOKEN, USER, record

stage_engine = test_closed_access.stage_engine
telegram = test_membership_bot.telegram


def build(db, key, verifier, group=CHATS[0], **options):
    return TestClient(create_app(db, key, ORIGIN, membership_client=verifier, main_group=group,
                                 **(options or {"initial_roles": ROLES})))


def test_first_only_checks_admin_then_member_each_time(telegram):
    client = MembershipClient(TOKEN)
    telegram.records = [record(BOT, "administrator"), record(USER, "restricted", is_member=True),
                        record(BOT, "administrator"), record(USER, "left")]
    assert client.check_first(USER, CHATS) is True
    assert client.check_first(USER, CHATS) is False
    assert telegram.calls == [(CHATS[0], BOT), (CHATS[0], USER)] * 2
    telegram.records[0] = record(BOT, "member")
    with pytest.raises(MembershipUnavailable):
        client.check_first(USER, CHATS)
    assert telegram.calls[4:] == [(CHATS[0], BOT)]


def test_signed_pair_only_no_fake_second_result_or_replayed_login(stage_engine):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.return_value = True
    with build(stage_engine, key, verifier) as api:
        assert api.post(AUTH, json={"init_data": signed(key, OTHER)}).status_code == 403
        assert api.post(AUTH, json={"init_data": signed("wrong", ADMIN_ID)}).status_code == 401
        assert api.post(AUTH, json={"init_data": signed(key, OWNER_ID),
                                    "main_group": CHATS[0]}).status_code == 422
        verifier.check_first.assert_not_called()
        for uid, role in [(ADMIN_ID, "admin"), (OWNER_ID, "owner"), (ADMIN_ID, "admin")]:
            payload = {"init_data": signed(key, uid)}
            response = api.post(AUTH, json=payload)
            body = response.json()
            assert body["me"]["role"] == role and "communities" not in body
            assert api.get(URL + "/me", headers=auth(body["access_token"])).status_code == 200
            assert api.post(AUTH, json=payload).status_code == 401
        verifier.check.assert_not_called()
        assert verifier.check_first.call_args_list == [call(uid, CHATS)
                                                      for uid in (ADMIN_ID, OWNER_ID, ADMIN_ID)]
    assert approvals(stage_engine) == ["admin", "owner"]


@pytest.mark.parametrize("result,state", [
    (False, "missing"), (None, "unavailable"), (1, "unavailable"),
    (MembershipUnavailable(), "unavailable"),
])
def test_first_must_succeed_before_grant_or_retry(stage_engine, result, state):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check_first.side_effect = [result, True]
    with build(stage_engine, key, verifier) as api:
        gate = api.post(AUTH, json={"init_data": signed(key, ADMIN_ID)}).json()
        assert gate["membership_required"] and gate["membership_state"] == state
        assert len(gate["communities"]) == 1
        assert "access_token" not in gate and not approvals(stage_engine)
        with stage_engine.connect() as db:
            assert not db.scalar(text("SELECT count(*) FROM sessions"))
        retry = {"check_token": gate["check_token"]}
        assert api.post(CHECK, json=retry).json()["me"]["role"] == "admin"
        assert api.post(CHECK, json=retry).status_code == 401
        assert verifier.check_first.call_args_list == [call(ADMIN_ID, CHATS)] * 2
        verifier.check.assert_not_called()


@pytest.mark.parametrize("mode", ["public", "unbound", "different_group", "both"])
def test_other_modes_keep_both(stage_engine, mode):
    key, verifier = secrets.token_hex(32), Mock()
    verifier.check.side_effect = [(True, False), BOTH]
    options = {"public": {"initial_roles": None}, "unbound": {"closed_ids": PAIR}}.get(mode, {})
    group = {"both": None, "different_group": CHATS[1]}.get(mode, CHATS[0])
    with build(stage_engine, key, verifier, group, **options) as api:
        gate = api.post(AUTH, json={"init_data": signed(key, ADMIN_ID)}).json()
        assert gate["membership_required"] and len(gate["communities"]) == 2
        assert gate["communities"][1]["member"] is False
        assert "access_token" in api.post(CHECK, json={"check_token": gate["check_token"]}).json()
        verifier.check_first.assert_not_called()
