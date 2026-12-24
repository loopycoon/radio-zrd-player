"""Run only in the isolated pinned probe image. No incoming update consumer."""
import os
import sys

import httpx

from services.api.__main__ import closed_access, telegram_token
from services.bot.http_transport import telegram_http
from services.bot.membership import MembershipClient
from services.bot.storage import BotAPI

GROUP = -1000000008102
BUTTON = {"type": "web_app", "text": "RADIO ZRD",
          "web_app": {"url": "https://radio-zrd.example.invalid/closed/"}}


def require(ok):
    if not ok:
        raise ValueError


def matches(menu):
    return (isinstance(menu, dict) and menu.get("type") == BUTTON["type"]
            and menu.get("text") == BUTTON["text"]
            and menu.get("web_app") == BUTTON["web_app"])


def set_menu(token, bot):
    current = bot.menu()
    if not matches(current):
        require(isinstance(current, dict) and current.get("type") in ("default", "commands"))
        # No chat_id: change only the default. Read back even on a lost acknowledgement.
        try:
            with telegram_http() as transport:
                req = httpx.Request("POST", f"https://api.telegram.org/bot{token}/setChatMenuButton",
                                    json={"menu_button": BUTTON},
                                    extensions={"timeout": httpx.Timeout(10).as_dict()})
                transport.handle_request(req).close()
        except (httpx.HTTPError, OSError):
            pass
        require(matches(bot.menu()))
    print("menu=verified", flush=True)


def main():
    stage = "binding"
    try:
        require(sys.argv[1:] in (["check"], ["menu"]))
        require(os.getenv("TELEGRAM_PROXY_URL") == "unix:///run/zrd-telegram/api.sock")
        require(os.getenv("TELEGRAM_GROUP_CHAT_ID") == str(GROUP))
        roles = closed_access()
        require(str(roles.admin) == os.environ["ZRD_BOUND_ADMIN"]
                and str(roles.owner) == os.environ["ZRD_BOUND_OWNER"])
        require(os.getenv("TELEGRAM_BOT_USERNAME", "").lstrip("@").lower() == "radio_zrd_example_bot")
        token = telegram_token()
        with BotAPI(token) as bot:
            stage = "identity"
            bot.identity("radio_zrd_example_bot")
            if sys.argv[1] == "menu":
                stage = "menu"
                set_menu(token, bot)
                return
            stage = "group"
            chat, me = bot.chat_info(GROUP)
            require(chat.get("type") == "supergroup" and me.get("status") == "administrator")
            print("group=verified bot=administrator", flush=True)
            status = MembershipClient(token)
            for name, uid in [("admin", roles.admin), ("owner", roles.owner)]:
                stage = name
                try:
                    member = status.check_first(uid, (GROUP, -1000000008104))
                    verdict = "member" if member else "missing"
                except Exception:
                    verdict = "unavailable"
                print(name + "=" + verdict, flush=True)
                if name == "admin":
                    require(verdict != "unavailable")
                try:
                    personal = bot._call("getChatMenuButton", {"chat_id": uid})
                    state = "verified" if matches(personal) else "other"
                except Exception:
                    state = "unknown"
                print(name + "_menu=" + state, flush=True)
            stage = "invite"
            link = status.group_invite(GROUP)
            print("invite=" + ("verified" if link else "unconfirmed"), flush=True)
            # Primary links can be bot-specific. Never publish a mismatching link.
            stage = "read_menu"
            current = bot.menu()
            require(matches(current) or current.get("type") in ("default", "commands"))
            print("telegram=ready", flush=True)
    except (Exception, SystemExit):
        print("blocked=" + stage, flush=True)
        raise SystemExit(2) from None


if __name__ == "__main__":
    main()
