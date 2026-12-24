"""Read-only Telegram metadata check. No updates, posts or settings changes."""

import json
import os

from services.bot.storage import BotAPI, StorageError


def _group(api: BotAPI, bot: dict, group_id: int) -> dict:
    chat, member = api.chat_info(group_id)
    if chat.get("type") != "supergroup" or chat.get("is_forum") is not True:
        raise StorageError("not_forum")
    status = member.get("status")
    admin = status == "administrator"
    restricted = status == "restricted" and member.get("is_member") is True
    if not (admin or status == "member" or restricted):
        raise StorageError("not_member")
    rights = member if restricted else chat.get("permissions")
    if not admin and not isinstance(rights, dict):
        raise StorageError("unknown_permissions")
    return {
        "group_admin": admin,
        "group_read_all_hint": admin or bot.get("can_read_all_group_messages") is True,
        "group_text_hint": admin or rights.get("can_send_messages") is True,
        "group_photo_hint": admin or rights.get("can_send_photos") is True,
    }


def inspect_bot(api: BotAPI, username: str, channel_id: int, group_id: int, app_url: str) -> dict:
    if not username or channel_id == group_id:
        raise StorageError("invalid_config")
    bot = api.identity(username)
    result = {
        "identity": "matched",
        "main_app_configured": bot.get("has_main_web_app") is True,
        "can_join_groups": bot.get("can_join_groups") is True,
        "roundtrip": "untested",
        "topic_delivery": "untested",
        "user_notifications": "untested",
        "mini_app_launch": "untested",
    }
    try:
        menu = api.menu()
        if not isinstance(menu, dict):
            raise StorageError("invalid_response")
        if menu.get("type") == "web_app":
            web_app = menu.get("web_app")
            url = web_app.get("url") if isinstance(web_app, dict) else None
            matches = (
                isinstance(url, str)
                and url.startswith("https://")
                and url.removesuffix("/") == app_url.removesuffix("/")
            )
            result["menu_app"] = "matches" if matches else "check_url"
        else:
            result["menu_app"] = "not_configured"
    except StorageError as exc:
        result["menu_app"] = exc.code
    try:
        webhook = api.webhook()
        if not isinstance(webhook, dict) or not isinstance(webhook.get("url"), str):
            raise StorageError("invalid_response")
        result["webhook"] = "configured" if webhook["url"] else "not_configured"
        result["delivery_error_recorded"] = bool(webhook.get("last_error_date"))
    except StorageError as exc:
        result["webhook"] = exc.code
    try:
        member = api.check_channel(channel_id)
        result["channel"] = "private_can_post"
        result["review_channel_grants"] = any(
            flag.startswith("can_")
            and flag not in {"can_post_messages", "can_manage_chat"}
            and enabled is True
            for flag, enabled in member.items()
        )
    except StorageError as exc:
        result["channel"] = exc.code
    try:
        result.update(_group(api, bot, group_id))
        result["group"] = "forum_member"
    except StorageError as exc:
        result["group"] = exc.code
    return result


def main(*, settings=None) -> int:
    config = os.environ if settings is None else settings
    try:
        token = config.get("TELEGRAM_BOT_TOKEN", "")
        with BotAPI(token) as api:
            result = inspect_bot(
                api,
                config.get("TELEGRAM_BOT_USERNAME", ""),
                int(config.get("TELEGRAM_STORAGE_CHAT_ID", "")),
                int(config.get("TELEGRAM_GROUP_CHAT_ID", "")),
                config.get("PUBLIC_BASE_URL") or "https://radio-zrd.example.invalid/",
            )
        print(json.dumps(result))
        complete = (
            result["group"] == "forum_member"
            and result["channel"] == "private_can_post"
            and result["group_read_all_hint"]
            and result["group_text_hint"]
            and result["group_photo_hint"]
            and result["webhook"] in {"configured", "not_configured"}
            and result["menu_app"] in {"matches", "not_configured"}
            and (result["main_app_configured"] or result["menu_app"] == "matches")
        )
        return 0 if complete else 2
    except StorageError as exc:
        print(json.dumps({"error": exc.code, "retry_after": exc.retry_after}))
    except (ValueError, OSError):
        print('{"error":"check_test_configuration"}')
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
