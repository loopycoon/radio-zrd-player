import json
import logging
from urllib.parse import parse_qs

import httpx
import pytest

from services.bot.preflight import inspect_bot, main
from services.bot.storage import BotAPI, StorageError
from tests.test_telegram_storage import CHAT, TOKEN, Bot, error, ok

GROUP = CHAT - 20
BASE_URL = "https://app.invalid/"
DETECTED = "must-not-be-printed"


class DiagnosticBot(Bot):
    def __init__(self):
        super().__init__()
        self.profile = {
            "id": 712,
            "is_bot": True,
            "username": "Synthetic_bot",
            "can_join_groups": True,
            "has_main_web_app": True,
            "can_read_all_group_messages": True,
        }
        self.menu_url = BASE_URL
        self.group = {
            "id": GROUP, "type": "supergroup", "is_forum": True,
            "permissions": {"can_send_messages": True, "can_send_photos": True},
        }
        self.group_access = {"status": "member", "user": {"id": 712}}

    def __call__(self, request):
        method = request.url.path.split("/")[-1]
        if method in {"getChat", "getChatMember"}:
            body = parse_qs(request.read())
            if body[b"chat_id"] == [str(GROUP).encode()]:
                self.calls.append(method)
                return ok(self.group if method == "getChat" else self.group_access)
        if method == "getMe":
            self.calls.append(method)
            return ok(self.profile)
        if method == "getChatMenuButton":
            self.calls.append(method)
            return ok({"type": "web_app", "web_app": {"url": self.menu_url}})
        if method == "getWebhookInfo":
            self.calls.append(method)
            return ok({"url": f"https://app.invalid/{DETECTED}", "last_error_message": TOKEN})
        return super().__call__(request)


def check(bot, username="@synthetic_bot"):
    with BotAPI(TOKEN, transport=httpx.MockTransport(bot)) as api:
        return inspect_bot(api, username, CHAT, GROUP, BASE_URL)


def test_diagnostics_read_only_no_raw_ids_or_url(caplog):
    bot = DiagnosticBot()
    caplog.set_level(logging.DEBUG)
    result = check(bot)
    assert bot.calls == [
        "getMe", "getChatMenuButton", "getWebhookInfo",
        "getChat", "getChatMember", "getChat", "getChatMember",
    ]
    assert result["webhook"] == "configured"
    assert result["menu_app"] == "matches" and result["main_app_configured"]
    assert result["channel"] == "private_can_post"
    assert result["group_read_all_hint"] and result["group_text_hint"]
    assert result["roundtrip"] == result["topic_delivery"] == "untested"
    for private in [TOKEN, str(CHAT), str(GROUP), DETECTED, "Synthetic_bot"]:
        assert private not in json.dumps(result) + caplog.text


def test_wrong_bot_stops_before_chat_queries():
    bot = DiagnosticBot()
    with pytest.raises(StorageError, match="wrong_username"):
        check(bot, "another_bot")
    assert bot.calls == ["getMe"]


def test_no_admin_rights_no_group_visibility_no_menu():
    bot = DiagnosticBot()
    bot.profile.update(can_read_all_group_messages=False, has_main_web_app=False)
    bot.group["permissions"]["can_send_photos"] = False
    bot.menu_url = f"https://other.invalid/{DETECTED}"
    bot.answers["getChat"] = [error(403)]
    result = check(bot)
    assert result["channel"] == "forbidden"
    assert result["group_text_hint"] and not result["group_photo_hint"]
    assert not result["group_read_all_hint"] and not result["main_app_configured"]
    assert result["menu_app"] == "check_url" and DETECTED not in json.dumps(result)


@pytest.mark.parametrize("flag, expected", [
    ("not_forum", "not_forum"), ("left", "not_member"), ("restricted", "not_member"),
    ("administrator", "forum_member")
])
def test_forum_checks(flag, expected):
    bot = DiagnosticBot()
    bot.profile["can_read_all_group_messages"] = False
    if flag == "not_forum":
        bot.group["is_forum"] = False
    else:
        bot.group_access["status"] = flag
    result = check(bot)
    assert result["group"] == expected
    if flag == "administrator":
        assert result["group_read_all_hint"]


@pytest.mark.parametrize("method", ["getUpdates", "sendDocument", "setWebhook", "deleteWebhook"])
def test_disallowed_methods(method):
    bot = DiagnosticBot()
    with BotAPI(TOKEN, transport=httpx.MockTransport(bot)) as api:
        with pytest.raises(StorageError, match="unsupported_method"):
            api._call(method)
    assert not bot.calls


def test_cli_missing_configuration(monkeypatch, capsys):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    assert main() == 1
    assert json.loads(capsys.readouterr().out) == {"error": "invalid_config", "retry_after": None}
