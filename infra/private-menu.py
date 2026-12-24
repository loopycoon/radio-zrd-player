"""Called by the verified HTTPS launch wizard. Personal menu buttons only."""

import getpass
import json
import os
import re
import warnings
from urllib.parse import urlencode


BUTTON = {
    "type": "web_app",
    "text": "RADIO ZRD",
    "web_app": {"url": "https://radio-zrd.example.invalid/closed/"},
}
LIMIT = 64 * 1024
ROLES = ("Владелец", "Администратор")


class ChatUnavailable(Exception):
    pass


def _client(helper):
    binding = helper["closed_binding"]()
    username = binding["bot"]
    if not isinstance(username, str) or not re.fullmatch("[a-zA-Z0-9_]{5,32}", username):
        raise ValueError
    raw_ids = (binding["owner"], binding["admin"])
    if not all(isinstance(v, str) and re.fullmatch("[1-9][0-9]{0,15}", v) for v in raw_ids):
        raise ValueError
    chats = tuple(map(int, raw_ids))
    if chats[0] == chats[1] or max(chats) >= 2**52:
        raise ValueError
    token = helper["read_env"](helper["ROOT"], "api")["TELEGRAM_BOT_TOKEN"]
    if not re.fullmatch("[1-9][0-9]{4,15}:[A-Za-z0-9_-]{20,128}", token):
        raise ValueError
    bot_id = int(token.partition(":")[0])
    if bot_id in chats:
        raise ValueError
    transport = helper["load_transport"]()

    def call(method, chat=None):
        # Telegram treats an omitted chat_id as the global menu. Construct the
        # body here, never accept a payload or chat ID from the terminal.
        if method == "getMe" and chat is None:
            params = {}
        elif (method in ("getChatMenuButton", "setChatMenuButton")
              and type(chat) is int and chat in chats):
            params = {"chat_id": chat}
            if method == "setChatMenuButton":
                params["menu_button"] = json.dumps(BUTTON)
        else:
            raise ValueError
        connection = transport.TelegramHTTPSConnection("api.telegram.org", timeout=10)
        try:
            connection.set_debuglevel(0)
            connection.request("POST", f"/bot{token}/{method}", urlencode(params),
                               {"Content-Type": "application/x-www-form-urlencoded"})
            response = connection.getresponse()
            if chat is not None and response.status in (400, 403):
                raise ChatUnavailable
            if response.status != 200:
                raise ValueError
            body = response.read(LIMIT + 1)
            if len(body) > LIMIT:
                raise ValueError
            data = json.loads(body)
            if not isinstance(data, dict) or data.get("ok") is not True or "error_code" in data:
                raise ValueError
            return data["result"]
        finally:
            connection.close()

    bot = call("getMe")
    if (not isinstance(bot, dict) or bot.get("is_bot") is not True
            or type(bot.get("id")) is not int or bot["id"] != bot_id
            or not isinstance(bot.get("username"), str)
            or bot["username"].casefold() != username.casefold()):
        raise ValueError
    return call, chats


def _read(call, chat):
    current = call("getChatMenuButton", chat)
    if not isinstance(current, dict):
        raise ValueError
    if current.get("type") in ("default", "commands"):
        return current["type"]
    app = current.get("web_app")
    if (current.get("type") != "web_app" or not isinstance(current.get("text"), str)
            or not current["text"] or not isinstance(app, dict)
            or not isinstance(app.get("url"), str) or not app["url"]):
        raise ValueError
    if current["text"] == BUTTON["text"] and app["url"] == BUTTON["web_app"]["url"]:
        return "verified"
    return "web_app"


def _confirm(states):
    if not all(os.isatty(fd) for fd in (0, 1, 2)):
        return False
    descriptions = {
        "default": "вместо общего меню появится персональная кнопка RADIO ZRD",
        "commands": "персональная кнопка команд будет заменена на RADIO ZRD",
        "web_app": "персональная кнопка запуска приложения будет заменена на RADIO ZRD",
        "verified": "кнопка RADIO ZRD уже настроена и останется без изменений",
    }
    for role, state in zip(ROLES, states):
        print(role, "—", descriptions[state] + ".")
    print("Только личные чаты. Общее меню останется без изменений. Сообщений не будет.")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        return getpass.getpass("Для подтверждения введите MENU или Enter для пропуска > ") == "MENU"


def configure(helper):
    """Return zero only when both private chat buttons have been read and matched."""
    try:
        call, chats = _client(helper)
        states = [_read(call, chat) for chat in chats]
        if any(state != "verified" for state in states):
            if not _confirm(states):
                print("private_menu=skipped")
                return 2
            for chat, state in zip(chats, states):
                if state == "verified":
                    continue
                try:
                    accepted = call("setChatMenuButton", chat) is True
                except ChatUnavailable:
                    raise
                except Exception:
                    accepted = False
                if not accepted:
                    print("private_menu=unknown. Проверка результата без повторной записи.")
                # The readback, not a possibly lost write acknowledgement, is decisive.
                if _read(call, chat) != "verified":
                    print("private_menu=unconfirmed. Проверьте личные чаты перед повтором.")
                    return 2
        print("private_menu=verified")
        return 0
    except ChatUnavailable:
        print("private_menu=chat_unavailable. Если личный диалог ещё не открыт, "
              "обоим участникам нужно самим отправить боту /start и повторить проверку.")
    except (Exception, KeyboardInterrupt):
        print("private_menu=unconfirmed. Сверьте результат в личных чатах перед повтором.")
    return 2
