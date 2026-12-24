import hashlib
import json
import time
from urllib.parse import parse_qs
from unittest.mock import Mock

import httpx
import pytest
from sqlalchemy import text

from services.api import rollout
from services.bot import menu
from services.bot.membership import invite_state
from tests import test_closed_access
from tests.test_closed_group import build

stage_engine = test_closed_access.stage_engine
TOKEN = "10000:synthetic"
URL = "https://t.me/" + "+example_casesensitive"
BEFORE = {"type": "commands"}


@pytest.fixture
def remote(monkeypatch):
    monkeypatch.setenv("TELEGRAM_MAIN_INVITE_SHA256", hashlib.sha256(URL.encode()).hexdigest())
    info = {"id": menu.GROUP, "type": "supergroup", "invite_link": URL}
    bot = Mock()
    bot.chat_info.return_value = info, {"status": "administrator", "can_invite_users": True}
    from contextlib import nullcontext
    monkeypatch.setattr(menu, "BotAPI", lambda token: nullcontext(bot))
    monkeypatch.setattr(menu, "time", Mock())
    replies, calls = [], []

    def reply(request):
        assert request.method == "POST" and not request.url.query
        if request.url.path.endswith("/getChatMenuButton"):
            assert not request.read()
            calls.append("get")
        else:
            assert request.url.path.endswith("/setChatMenuButton")
            if request.headers["content-type"] == "application/json":
                assert json.loads(request.read()) == {"menu_button": menu.BUTTON}
                calls.append("set")
            else:
                fields = parse_qs(request.read().decode())
                assert set(fields) == {"menu_button"}
                assert json.loads(fields["menu_button"][0]) == menu.BUTTON
                calls.append("form")
        value = replies.pop(0)
        if isinstance(value, Exception):
            raise value
        if isinstance(value, httpx.Response):
            return value
        return httpx.Response(200, json={"ok": True, "result": value})

    monkeypatch.setattr(menu, "telegram_http", lambda: httpx.MockTransport(reply))
    return replies, calls, info


@pytest.mark.parametrize("ack", [True, httpx.ReadTimeout("not for logging")])
def test_verified_only_by_fresh_get(remote, ack):
    replies, calls, info = remote
    replies.extend([BEFORE, ack, BEFORE, menu.BUTTON])
    result = menu.reconcile(TOKEN)
    assert result["ready"] and result["invite"] == "verified"
    assert result["set"]["result"] == ("true" if ack is True else "timeout")
    assert result["reads"][-1] == {"http": 200, "ok": True, "result": "verified"}
    assert calls == ["get", "set", "get", "get"]
    assert TOKEN not in str(result) and URL not in str(result)
    assert invite_state(dict(info, id=3), menu.GROUP) == "wrong_chat"
    assert invite_state(dict(info, invite_link=URL+"z"), menu.GROUP) == "different_primary"
    assert invite_state(dict(info, invite_link=None), menu.GROUP) == "not_returned"
    alt = URL.replace("/+", "/joinchat/")
    assert invite_state(dict(info, invite_link=alt), menu.GROUP) == "verified_alias"


def test_failed_write_redacts_reason_no_repeat_on_429(remote):
    replies, calls, info = remote
    replies.extend([BEFORE, httpx.Response(429, json={"ok": False, "error_code": 429,
                                                     "description": "Too many " + TOKEN + URL}), BEFORE])
    report = menu.reconcile(TOKEN)
    assert report["set"] == {"http": 429, "ok": False, "code": 429, "result": "limited"}
    assert not report["ready"] and calls == ["get", "set", "get"]
    assert TOKEN not in str(report) and URL not in str(report)


def test_only_definite_format_failure_allows_form_after_readback(remote):
    replies, calls, _ = remote
    replies.extend([BEFORE, httpx.Response(400, json={"ok": False, "error_code": 400,
                                                     "description": "can't parse " + URL}),
                    BEFORE, True, menu.BUTTON])
    report = menu.reconcile(TOKEN)
    assert report["ready"] and report["form"]["result"] == "true"
    assert calls == ["get", "set", "get", "form", "get"] and URL not in str(report)


def test_no_overwrite_existing_or_unknown_menu(remote):
    replies, calls, _ = remote
    replies.extend([menu.BUTTON, menu.BUTTON, dict(menu.BUTTON, text="Other")])
    assert menu.reconcile(TOKEN)["ready"]
    assert not menu.reconcile(TOKEN)["ready"]
    assert calls == ["get"] * 3


def test_only_explicit_preapproved_rollout_and_local_report(stage_engine, monkeypatch, remote):
    replies, calls, _ = remote
    group = str(menu.GROUP)
    monkeypatch.setenv("TELEGRAM_PROXY_URL", "unix:///run/zrd-telegram/api.sock")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "radio_zrd_example_bot")
    monkeypatch.setenv("TELEGRAM_GROUP_CHAT_ID", group)
    def check():
        return rollout.check_release(stage_engine, TOKEN, group)

    assert check() is None
    monkeypatch.setattr(rollout, "MENU_REQUEST", int(time.time()) - 240)
    assert check() is None
    monkeypatch.setattr(rollout, "MENU_REQUEST", int(time.time()))
    assert not check()["ready"] and not calls
    with stage_engine.begin() as db:
        db.execute(text("""UPDATE beta_access SET revision=2,chat_id=:gid,
            operator_group_id=:gid,operator_approved_at=clock_timestamp()"""), {"gid": menu.GROUP})
    replies.extend([BEFORE, True, BEFORE, BEFORE, BEFORE, BEFORE])
    with build(stage_engine, TOKEN, Mock()) as api:
        path = "/api/v1/health"
        host = {"host": "127.0.0.1:18781"}
        api.app.state.rollout = check()
        assert api.get(path).status_code == 503
        assert api.get(path, headers=host).json()["rollout"]["set"]["result"] == "true"
        replies.extend([menu.BUTTON, menu.BUTTON])
        api.app.state.rollout = check()
        assert api.get(path).status_code == 200
        assert "rollout" not in api.get(path).json()
        assert "rollout" not in api.get(path, headers={**host, "x-real-ip": "127.0.0.1"}).json()
        assert api.get(path, headers=host).json()["rollout"]["group_beta"] is True
