"""One explicit global Web App menu change. No personal writes or update consumer."""

from contextlib import closing
import json
import time

import httpx

from .http_transport import telegram_http
from .membership import invite_state
from .storage import BotAPI, StorageError

GROUP = -1000000008102
BUTTON = {"type": "web_app", "text": "RADIO ZRD",
          "web_app": {"url": "https://radio-zrd.example.invalid/closed/"}}


def _state(menu):
    if not isinstance(menu, dict):
        return "invalid"
    if menu.get("type") in ("default", "commands"):
        return menu["type"]
    app = menu.get("web_app")
    if (menu.get("type") == "web_app" and menu.get("text") == BUTTON["text"]
            and isinstance(app, dict) and app.get("url") == BUTTON["web_app"]["url"]):
        return "verified"
    return "foreign"


def _reason(body):
    # Do not return Telegram's free text, including on unexpected failures.
    detail = body.get("description")
    if isinstance(detail, str):
        for part, label in (("not modified", "unchanged"), ("not_modified", "unchanged"),
                            ("parse", "parse"), ("json", "parse"), ("url", "invalid_url"),
                            ("domain", "invalid_domain"), ("chat not found", "chat_not_found"),
                            ("forbidden", "forbidden"), ("too many", "limited"),
                            ("menu_button_invalid", "invalid_button")):
            if part in detail.lower():
                return label
    return "rejected"


def _call(token, *, write=False, form=False):
    # Own a fresh TLS session for each read-back. Don't reuse a connection opened before SET.
    method = "setChatMenuButton" if write else "getChatMenuButton"
    options = {}
    if write:
        options = ({"data": {"menu_button": json.dumps(BUTTON, separators=(",", ":"))}}
                   if form else {"json": {"menu_button": BUTTON}})
    status = {"http": None, "result": "network"}
    try:
        request = httpx.Request("POST", f"https://api.telegram.org/bot{token}/{method}",
                                headers={"Accept-Encoding": "identity"},
                                extensions={"timeout": httpx.Timeout(6).as_dict()}, **options)
        with telegram_http() as transport, closing(transport.handle_request(request)) as reply:
            status["http"] = reply.status_code
            status["result"] = "invalid"
            if reply.headers.get("content-encoding", "identity") != "identity":
                return status
            raw = bytearray()
            for block in reply.iter_bytes():
                if len(raw) + len(block) > 65536:
                    return status
                raw.extend(block)
            data = json.loads(raw)
            if not isinstance(data, dict):
                return status
            if data.get("ok") is False:
                code = data.get("error_code")
                if type(code) is int and 400 <= code <= 599:
                    status["code"] = code
                status.update(ok=False, result=_reason(data))
            elif reply.status_code == 200 and data.get("ok") is True and "error_code" not in data:
                result = data.get("result")
                status.update(ok=True)
                if not write:
                    status["result"] = _state(result)
                elif result is True:
                    status["result"] = "true"
    except httpx.TimeoutException:
        status["result"] = "timeout"
    except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, OSError, ValueError, RecursionError):
        pass
    return status


def inspect_default(token):
    """Return only the HTTP status and a classification. Never write a menu."""
    return _call(token)


def reconcile(token):
    """Read before change. A successful response must be independently confirmed."""
    report = {"ready": False, "stage": "identity"}
    try:
        with BotAPI(token) as bot:
            bot.identity("radio_zrd_example_bot")
            report["stage"] = "group"
            group, member = bot.chat_info(GROUP)
            if group.get("type") != "supergroup" or member.get("status") != "administrator":
                return report
            report.update(group="verified", bot="administrator",
                          can_invite=member.get("can_invite_users") is True,
                          invite=invite_state(group, GROUP))
    except StorageError as exc:
        report["failure"] = exc.code
        return report
    report["stage"] = "menu"
    before = report["before"] = _call(token)
    if before["result"] == "verified":
        report["set"] = {"result": "already_verified"}
    elif before["result"] in ("commands", "default"):
        report["set"] = _call(token, write=True)
    else:
        return report
    reads = report["reads"] = []
    for delay in (0, 0.7, 2, 3):
        if delay:
            time.sleep(delay)
        current = _call(token)
        reads.append(current)
        if current["result"] == "verified":
            report.update(ready=True, stage="verified")
            break
        if current["http"] in (401, 403, 429) or current["result"] == "foreign":
            break
        # Only a definitive parse rejection plus an unchanged menu allow a format retry.
        previous = report.get("form", report["set"])
        if (previous.get("http") == 400 and previous["result"] == "parse"
                and "form" not in report and current["result"] == before["result"]
                and current["result"] in ("default", "commands")):
            report["form"] = _call(token, write=True, form=True)
        elif previous.get("http") in (400, 401, 403, 429):
            break
    return report
