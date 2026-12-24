"""Telegram transport and the confirmation terminal are both simulated."""

import importlib.util
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import parse_qs


SOURCE = Path(__file__).resolve().parents[1] / "infra/private-menu.py"
TOKEN = "123456:" + "x" * 32
OWNER, ADMIN = 345678912, 345678913
GET, SET = "getChatMenuButton", "setChatMenuButton"
TARGET = {"type": "web_app", "text": "RADIO ZRD",
          "web_app": {"url": "https://radio-zrd.example.invalid/closed/"}}
OTHER = {"type": "web_app", "text": "private text", "web_app": {"url": "https://example.org/"}}


class PrivateMenuTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location("private_menu", SOURCE)
        self.module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.module)
        self.binding = {"bot": "radio_zrd_example_bot", "owner": str(OWNER), "admin": str(ADMIN)}
        self.identity = {"id": 123456, "username": self.binding["bot"].upper(), "is_bot": True}
        self.env = {"TELEGRAM_BOT_TOKEN": TOKEN}
        self.buttons = {OWNER: {"type": "default"}, ADMIN: OTHER}
        self.events = []
        self.connections = []
        self.failures = {}
        self.confirmation = "MENU"
        self.module.os = SimpleNamespace(isatty=lambda fd: True)
        self.module.getpass = SimpleNamespace(getpass=self.confirm,
                                              GetPassWarning=self.module.getpass.GetPassWarning)
        self.helper = {
            "closed_binding": Mock(return_value=self.binding), "ROOT": object(),
            "read_env": Mock(return_value=self.env),
            "load_transport": Mock(return_value=SimpleNamespace(TelegramHTTPSConnection=self.connect)),
            "exchange": Mock(side_effect=AssertionError("unexpected retry path")),
        }

    def confirm(self, prompt):
        self.events.append(("confirm", None))
        if isinstance(self.confirmation, BaseException):
            raise self.confirmation
        return self.confirmation

    def connect(self, host, timeout):
        connection = Mock()
        connection.destination = (host, timeout)
        connection.getresponse.side_effect = lambda: self.reply(connection)
        self.connections.append(connection)
        return connection

    def reply(self, connection):
        _, path, body, _ = connection.request.call_args.args
        method = path.rsplit("/", 1)[1]
        fields = parse_qs(body)
        chat = int(fields["chat_id"][0]) if "chat_id" in fields else None
        key = (method, chat)
        self.events.append(key)
        failure = self.failures.get((*key, self.events.count(key)))
        if isinstance(failure, BaseException):
            raise failure
        if isinstance(failure, int):
            return SimpleNamespace(status=failure)
        if isinstance(failure, bytes):
            return SimpleNamespace(status=200, read=lambda n: failure[:n])
        if method == "getMe":
            result = self.identity
        elif method == GET:
            result = self.buttons[chat]
        elif method == SET:
            if failure != "ignore":
                self.buttons[chat] = json.loads(fields["menu_button"][0])
            if failure == "applied_then_timeout":
                raise TimeoutError(TOKEN)
            result = True
        else:
            raise AssertionError
        raw = json.dumps({"ok": True, "result": result}).encode()
        return SimpleNamespace(status=200, read=lambda n: raw[:n])

    def run_menu(self, expected):
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            self.assertEqual(self.module.configure(self.helper), expected)
        text = out.getvalue() + err.getvalue()
        for value in (TOKEN, "123456", str(OWNER), str(ADMIN), "https://", "private text",
                      "radio_zrd_example_bot", "api.telegram.org", "do-not-show"):
            self.assertNotIn(value, text)
        self.helper["exchange"].assert_not_called()
        for connection in self.connections:
            self.assertEqual(connection.destination, ("api.telegram.org", 10))
            connection.set_debuglevel.assert_called_once_with(0)
            connection.close.assert_called_once_with()
            self.assertEqual(connection.request.call_count, 1)
            verb, path, body, headers = connection.request.call_args.args
            self.assertEqual(verb, "POST")
            self.assertEqual(headers["Content-Type"], "application/x-www-form-urlencoded")
            method = path.rsplit("/", 1)[1]
            self.assertIn(method, ("getMe", GET, SET))
            self.assertEqual(path, f"/bot{TOKEN}/{method}")
            fields = parse_qs(body, keep_blank_values=True, strict_parsing=True)
            if method == "getMe":
                self.assertEqual(fields, {})
                continue
            self.assertIn(fields["chat_id"], ([str(OWNER)], [str(ADMIN)]))
            if method == SET:
                self.assertEqual(len(fields["menu_button"]), 1)
                self.assertEqual(json.loads(fields.pop("menu_button")[0]), TARGET)
            self.assertEqual(set(fields), {"chat_id"})
        return text

    def test_confirm_then_write_each_private_menu_and_read_back(self):
        text = self.run_menu(0)
        self.assertIn("private_menu=verified", text)
        self.assertIn("будет заменена", text)
        self.assertEqual(self.events, [("getMe", None), (GET, OWNER), (GET, ADMIN),
                                       ("confirm", None), (SET, OWNER), (GET, OWNER),
                                       (SET, ADMIN), (GET, ADMIN)])
        self.assertEqual(self.buttons, {OWNER: TARGET, ADMIN: TARGET})
        self.helper["read_env"].assert_called_once_with(self.helper["ROOT"], "api")

    def test_no_confirmation_or_writes_when_both_match(self):
        self.buttons = {OWNER: TARGET, ADMIN: TARGET}
        self.run_menu(0)
        self.assertEqual(self.events, [("getMe", None), (GET, OWNER), (GET, ADMIN)])

    def test_already_correct_button_left_untouched(self):
        self.buttons = {OWNER: TARGET, ADMIN: {"type": "commands"}}
        self.run_menu(0)
        self.assertNotIn((SET, OWNER), self.events)
        self.assertEqual(self.events.count((SET, ADMIN)), 1)

    def test_exact_confirmation_and_terminal_required(self):
        for reply in ("", "menu", "MENU ", EOFError("do-not-show"), KeyboardInterrupt()):
            self.confirmation = reply
            self.run_menu(2)
        self.confirmation = "MENU"
        self.module.os.isatty = lambda fd: fd != 0
        self.run_menu(2)
        self.assertFalse(any(method == SET for method, _ in self.events))

    def test_invalid_bindings_never_connect(self):
        for value in (str(OWNER), "-1001234567890", "01234", "0", str(2**52), "123456", None, True):
            self.binding["admin"] = value
            self.run_menu(2)
        self.binding["admin"] = str(ADMIN)
        self.env["TELEGRAM_BOT_TOKEN"] = TOKEN + "/unexpected"
        self.run_menu(2)
        self.assertFalse(self.connections)

    def test_bot_username_id_and_type_must_match(self):
        for key, value in (("id", 1), ("username", "other_bot"), ("is_bot", False)):
            previous = self.identity[key]
            self.identity[key] = value
            self.run_menu(2)
            self.identity[key] = previous
        self.assertEqual(self.events, [("getMe", None)] * 3)

    def test_start_hint_before_any_confirmation_or_write(self):
        self.failures[GET, ADMIN, 1] = 400
        self.assertIn("/start", self.run_menu(2))
        self.assertEqual(self.events, [("getMe", None), (GET, OWNER), (GET, ADMIN)])

    def test_incomplete_or_oversized_initial_results_prevent_changes(self):
        for failure in (b"{", b'{"ok":false,"description":"do-not-show"}', 302, 429,
                        b'{"ok":true,"result":{"type":"default"}}' + b" " * self.module.LIMIT,
                        b'{"ok":true,"result":{"type":"web_app"}}', OSError("do-not-show")):
            self.events.clear()
            self.failures[GET, ADMIN, 1] = failure
            self.run_menu(2)
            self.assertEqual(self.events, [("getMe", None), (GET, OWNER), (GET, ADMIN)])

    def test_unknown_delivery_verified_without_repeat(self):
        self.failures[SET, OWNER, 1] = "applied_then_timeout"
        self.assertIn("private_menu=unknown", self.run_menu(0))
        self.assertEqual(self.events.count((SET, OWNER)), 1)
        self.assertEqual(self.events.count((GET, OWNER)), 2)

    def test_unconfirmed_first_write_stops_before_second(self):
        for failure in ("ignore", TimeoutError(TOKEN), 503):
            self.events.clear()
            self.failures[SET, OWNER, 1] = failure
            self.run_menu(2)
            self.assertEqual(self.events[-2:], [(SET, OWNER), (GET, OWNER)])
            self.assertEqual(self.events.count((SET, OWNER)), 1)
            self.assertNotIn((SET, ADMIN), self.events)

    def test_readback_failure_then_new_run_does_not_repeat_applied_write(self):
        self.failures[GET, OWNER, 2] = TimeoutError(TOKEN)
        self.run_menu(2)
        self.assertNotIn((SET, ADMIN), self.events)
        self.run_menu(0)
        self.assertEqual(self.events.count((SET, OWNER)), 1)
        self.assertEqual(self.events.count((SET, ADMIN)), 1)

    def test_second_private_chat_unavailable_after_first_was_set(self):
        self.failures[SET, ADMIN, 1] = 403
        self.assertIn("/start", self.run_menu(2))
        self.assertEqual(self.buttons, {OWNER: TARGET, ADMIN: OTHER})
        self.assertEqual(self.events.count((SET, ADMIN)), 1)


if __name__ == "__main__":
    unittest.main()
