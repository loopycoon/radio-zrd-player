"""Offline stdlib self-tests. No requests to Telegram or access to /etc/radio-zrd."""

import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import socket
import ssl
import stat
import tempfile
import unittest
import warnings
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlencode

spec = importlib.util.spec_from_file_location("setup", Path(__file__).with_name("connect-telegram.py"))
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)

TOKEN = "123456:" + "a"*30
CHANNEL = -1_000_000_000_012
GROUP = -1_000_000_000_013
OWNER = "4000000001"
CHANNEL_LINK = "https://t.me/c/12/67"
FIRST = "https://t.me/c/13/146/88"
SECOND = "https://t.me/Synthetic_Group/55?thread=147"
URL = "https://webhook.invalid/private-secret"
DEFAULTS = setup.DEFAULTS
ADDITIONAL = [GROUP - 101, GROUP - 102]


class Loader(unittest.TestCase):
    def test_isolated_loader_accepts_only_trusted_transport_source(self):
        source = Path(setup.__file__).resolve().parents[1] / "services/bot/telegram_transport.py"
        real = Path.lstat

        def metadata(path):
            info = real(path)
            mode = info.st_mode & ~0o022
            if path == source and bad:
                mode |= 0o002
            return Mock(st_mode=mode, st_uid=0)

        with patch.object(Path, "lstat", metadata):
            bad = True
            with self.assertRaises(setup.Stop):
                setup.load_transport()
            bad = False
            transport = setup.load_transport()
            self.assertTrue(issubclass(transport.TelegramHTTPSConnection, setup.http.client.HTTPSConnection))
            self.assertTrue(transport.tls_context().check_hostname)


class Offline(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())) / "settings"
        self.log = self.enterContext(contextlib.redirect_stdout(io.StringIO()))
        self.enterContext(contextlib.redirect_stderr(self.log))
        self.enterContext(patch.object(socket, "socket", side_effect=AssertionError("unexpected socket")))
        self.transport = Mock()
        self.enterContext(patch.object(setup, "load_transport", return_value=self.transport))
        self.real_exchange = setup.exchange
        self.exchange = self.enterContext(patch.object(setup, "exchange", side_effect=self.remote))
        self.enterContext(patch.object(setup, "closed_binding", return_value={
            "owner": OWNER, "admin": "4000000002", "bot": "synthetic_bot"}))
        self.profile = dict(id=123456, username="Synthetic_bot", is_bot=True)
        self.channel = dict(id=CHANNEL, type="channel")
        self.group = dict(id=GROUP, type="supergroup", is_forum=True)
        self.permission = True
        self.defaults = self.root.parent / "defaults.json"
        self.defaults.write_text(json.dumps({"membership": {"chat_ids": ADDITIONAL}}))
        self.enterContext(patch.object(setup, "DEFAULTS", self.defaults))
        self.extra = {
            chat: {"status": "administrator", "user": dict(self.profile)}
            for chat in ADDITIONAL
        }
        self.extra_calls = []
        self.calls = []
        self.webhook = {"url": URL, "last_error_message": TOKEN}
        self.answers = [TOKEN, CHANNEL_LINK, FIRST, SECOND, ""]
        self.prompts = []

    def remote(self, method, path, params=None):
        if method == "HEAD":
            self.assertEqual(path, "/")
            self.calls.append("HEAD")
            return 302, b""
        self.assertEqual(method, "POST")
        name = path.split("/")[-1]
        self.assertEqual(path, f"/bot{TOKEN}/{name}")
        self.calls.append(name)
        data = parse_qs(urlencode(params or {}))
        if name == "getMe":
            result = self.profile
        elif name == "getWebhookInfo":
            result = self.webhook
        elif name == "getChat":
            target = data["chat_id"][0]
            self.assertIn(target, (str(CHANNEL), str(GROUP), "@Synthetic_Group"))
            result = self.channel if target == str(CHANNEL) else self.group
        elif name == "getChatMember":
            self.assertEqual(data["user_id"], ["123456"])
            result = {"user": {"id": 123456}, "status": "member"}
            if data["chat_id"] == [str(CHANNEL)]:
                result.update(status="administrator", can_post_messages=self.permission)
            elif data["chat_id"] != [str(GROUP)]:
                chat = int(data["chat_id"][0])
                self.assertIn(chat, ADDITIONAL)
                self.assertEqual(params, {"chat_id": chat, "user_id": 123456})
                self.extra_calls.append(chat)
                result = self.extra[chat]
                if isinstance(result, Exception):
                    raise result
                if isinstance(result, int):
                    return result, json.dumps({"description": TOKEN}).encode()
        else:
            self.fail("unapproved Telegram method")
        return 200, json.dumps({"ok": True, "result": result}).encode()

    def connect(self):
        def ask(prompt):
            self.assertIn("HEAD", self.calls)
            self.prompts.append(prompt)
            if not self.answers:
                self.fail("unexpected duplicate prompt")
            return self.answers.pop(0)
        return setup.connect(self.root, ask=ask)

    def assert_private(self):
        for private in (TOKEN, OWNER, CHANNEL_LINK, FIRST, SECOND, URL, str(GROUP), str(CHANNEL),
                        *map(str, ADDITIONAL)):
            self.assertNotIn(private, self.log.getvalue())

    def test_release_has_two_valid_membership_chats(self):
        with patch.object(setup, "DEFAULTS", DEFAULTS):
            chats = setup.membership_chats()
            self.assertEqual(chats, [-1000000008102, -1000000008104])
        self.exchange.assert_not_called()

    def test_saved_admin_check_has_no_prompts_updates_or_writes(self):
        self.assertEqual(self.connect(), 0)
        self.assertEqual(self.extra_calls, ADDITIONAL)
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}
        self.calls.clear()
        self.assertEqual(setup.check_saved_admin(self.root), 0)
        self.assertEqual(self.calls, ["getMe", "getChatMember", "getChatMember"])
        self.assertEqual(self.extra_calls, ADDITIONAL * 2)
        self.assertEqual(self.log.getvalue().count("Бот является администратором."), 4)
        self.assertEqual(before, {p: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()})
        self.assert_private()

    def test_saved_admin_check_needs_only_saved_bot(self):
        with self.assertRaises(setup.Stop):
            setup.check_saved_admin(self.root)
        self.assertFalse(self.root.exists())
        self.exchange.assert_not_called()
        self.root.mkdir(mode=0o700)
        setup.save_env(self.root, "api", TELEGRAM_BOT_TOKEN=TOKEN, PUBLIC_BASE_URL=setup.ORIGIN)
        self.assertEqual(setup.check_saved_admin(self.root), 0)
        self.assertEqual([p.name for p in self.root.iterdir()], ["api.env"])
        self.assert_private()

    def test_admin_failure_preserves_data_and_checks_both_but_blocks_active_probes(self):
        self.extra[ADDITIONAL[0]] = 403
        self.extra[ADDITIONAL[1]]["status"] = "member"
        self.assertEqual(self.connect(), 2)
        self.assertEqual(self.extra_calls, ADDITIONAL)
        self.assertTrue(setup.read_topics(self.root))
        report = self.log.getvalue()
        self.assertIn("Подключение не завершено", report)
        self.assertIn("Чат подписки № 1. Не удалось подтвердить", report)
        self.assertIn("Чат подписки № 2. У бота нет статуса администратора.", report)
        self.assertEqual(setup.check_saved_admin(self.root), 2)
        self.assert_private()

    def test_member_identity_and_status_are_checked(self):
        for answer in ({"user": {"id": 999, "is_bot": True}, "status": "administrator"},
                       {"user": {"id": 123456, "is_bot": False}, "status": "administrator"},
                       {"user": self.profile}, 500, TimeoutError(TOKEN), setup.Stop(TOKEN)):
            with self.subTest(reason=type(answer).__name__):
                self.extra[ADDITIONAL[0]] = answer
                self.assertFalse(setup.inspect_membership_admin(setup.Telegram(TOKEN), self.profile))
                self.assertEqual(self.extra_calls[-2:], ADDITIONAL)
                self.assert_private()

    def test_invalid_defaults_do_not_query_arbitrary_chats(self):
        self.defaults.unlink()
        self.assertEqual(self.connect(), 2)
        self.assertTrue(setup.read_topics(self.root))
        for chats in ([], [GROUP], [GROUP, GROUP], [GROUP, True], [str(GROUP), CHANNEL],
                      [GROUP, 123], [CHANNEL, *ADDITIONAL]):
            self.defaults.write_text(json.dumps({"membership": {"chat_ids": chats}}))
            self.assertEqual(setup.check_saved_admin(self.root), 2)
        self.defaults.write_text("{")
        self.assertEqual(setup.check_saved_admin(self.root), 2)
        self.assertFalse(self.extra_calls)
        self.assert_private()

    def test_recheck_after_single_admin_failure_needs_no_new_input(self):
        chat = ADDITIONAL[1]
        self.extra[chat]["status"] = "member"
        self.assertEqual(self.connect(), 2)
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}
        prompts = list(self.prompts)
        self.extra[chat]["status"] = "administrator"
        self.assertEqual(self.connect(), 0)
        self.assertEqual(self.extra_calls, ADDITIONAL * 2)
        self.assertEqual(list(self.prompts), prompts)
        self.assertEqual(before, {p: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()})
        self.assert_private()

    def test_roundtrip_without_reprompt_or_overwrite(self):
        self.assertEqual(self.connect(), 0)
        self.assertEqual(self.calls[:3], ["HEAD", "getMe", "getWebhookInfo"])
        self.assertEqual(setup.read_env(self.root, "api")["TELEGRAM_BOT_TOKEN"], TOKEN)
        self.assertEqual(setup.read_env(self.root, "owner"), {"OWNER_TELEGRAM_ID": OWNER})
        self.assertEqual(setup.read_env(self.root, "telegram"), {
            "TELEGRAM_BOT_USERNAME": self.profile["username"],
            "TELEGRAM_STORAGE_CHAT_ID": str(CHANNEL), "TELEGRAM_GROUP_CHAT_ID": str(GROUP),
        })
        self.assertEqual(setup.read_topics(self.root), {
            "schema_version": 1, "community_group_id": GROUP, "topics": [
                {"name": "146", "message_thread_id": 146},
                {"name": "147", "message_thread_id": 147},
            ],
        })
        self.assertEqual(stat.S_IMODE(self.root.stat().st_mode), 0o700)
        files = {p: (p.read_bytes(), p.stat().st_ino) for p in self.root.iterdir()}
        self.assertEqual(len(files), 4)
        for path, (data, _) in files.items():
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            if path.name != "api.env":
                self.assertNotIn(TOKEN.encode(), data)
        self.assertEqual(self.connect(), 0)
        self.assertEqual(self.calls.count("getWebhookInfo"), 2)
        self.assertEqual(files, {p: (p.read_bytes(), p.stat().st_ino) for p in self.root.iterdir()})
        self.assert_private()

    def test_owner_conflict_stops_before_token_entry(self):
        self.root.mkdir(mode=0o700)
        setup.save_env(self.root, "owner", OWNER_TELEGRAM_ID="12345")
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertFalse(self.prompts)
        self.assertFalse((self.root / "api.env").exists())

    def test_bot_username_mismatch_stops_before_saving(self):
        self.profile["username"] = "other_bot"
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertEqual(self.calls, ["HEAD", "getMe"])
        self.assertFalse((self.root / "api.env").exists())

    def test_invites_resolved_from_checked_hash_without_prompt(self):
        self.assertEqual(self.connect(), 0)
        invite = "https://t.me/+PrivateFixtureCode"
        answers = [dict(id=ADDITIONAL[1], username="fixture_group", type="channel"),
                   dict(id=ADDITIONAL[0], invite_link=invite, type="supergroup")]
        seen = []
        values = {"public_name": "Fixture_Group",
                  "invite_digest": setup.hashlib.sha256(invite.encode()).hexdigest()}
        with patch.object(setup, "release_settings", return_value=values), patch.object(
                setup.Telegram, "call", side_effect=answers * 2) as read:
            self.assertEqual(setup.verify_invites(self.root, on_verified=seen.append), 0)
            self.assertEqual(seen, [(invite, "https://t.me/Fixture_Group")])
            values["invite_digest"] = "a"*64
            self.assertEqual(setup.verify_invites(self.root, on_verified=seen.append), 2)
            self.assertEqual(len(seen), 1)
            self.assertNotIn(invite, repr(read.call_args_list))
            self.assertNotIn(invite, self.log.getvalue())

    def test_webhook_indicator_does_not_pass_receiver_url(self):
        reports = []
        self.assertEqual(setup.connect(self.root, ask=lambda _: self.answers.pop(0),
                                       on_webhook=reports.append), 0)
        self.webhook = {"url": ""}
        self.assertEqual(setup.connect(self.root, on_webhook=reports.append), 0)
        self.assertEqual(reports, [True, False])
        self.assert_private()

    def test_unknown_webhook_does_not_report_absence_or_change_updates(self):
        reports = []
        self.webhook = {"url": None, "last_error_message": URL}
        with self.assertRaises(setup.Stop):
            setup.connect(self.root, ask=lambda _: self.answers.pop(0), on_webhook=reports.append)
        self.assertEqual(self.calls, ["HEAD", "getMe", "getWebhookInfo"])
        self.assertEqual(reports, [])
        self.assert_private()

    def invites(self, *, public=None, private=None, first=None, second=None):
        self.root.mkdir(mode=0o700, exist_ok=True)
        if not (self.root / "api.env").exists():
            setup.save_env(self.root, "api", TELEGRAM_BOT_TOKEN=TOKEN, PUBLIC_BASE_URL=setup.ORIGIN)
        before = {p: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()}
        invite = "https://t.me/+SyntheticSecretCode_42" if first is None else first
        link = "https://t.me/Fixture_Group" if second is None else second
        answers = [invite, link]
        seen = []
        if public is None:
            public = {"id": ADDITIONAL[1], "type": "channel", "username": "fixture_GROUP"}
        if private is None:
            private = {"id": ADDITIONAL[0], "type": "supergroup", "invite_link": invite}

        def reply(method, path, params=None):
            self.assertEqual(method, "POST")
            self.assertEqual(path, f"/bot{TOKEN}/getChat")
            self.assertEqual(params.keys(), {"chat_id"})
            target = params["chat_id"]
            self.assertIn(target, ("@Fixture_Group", ADDITIONAL[0]))
            seen.append(target)
            result = public if target == "@Fixture_Group" else private
            if isinstance(result, Exception):
                raise result
            if isinstance(result, int):
                return result, json.dumps({"ok": False, "description": invite + "synthetic-api-private-detail"}).encode()
            return 200, json.dumps({"ok": True, "result": result}).encode()

        def hidden(prompt):
            self.assertIn("ввод скрыт", prompt)
            return answers.pop(0)

        self.exchange.side_effect = reply
        with patch.object(setup, "save", side_effect=AssertionError("unexpected write")):
            code = setup.verify_invites(self.root, ask=hidden)
        self.assertFalse(answers)
        self.assertEqual(before, {p: (p.stat().st_ino, p.read_bytes()) for p in self.root.iterdir()})
        self.assert_private()
        for data in (invite, link, "SyntheticSecretCode", "Fixture_Group", "synthetic-api-private-detail"):
            if data:
                self.assertNotIn(data, self.log.getvalue())
        return code, seen

    def test_verify_both_invites_public_first_private_never_transmitted(self):
        self.assertEqual(self.invites(), (0, ["@Fixture_Group", ADDITIONAL[0]]))
        self.assertIn("Публичная ссылка подтверждена.", self.log.getvalue())
        self.assertIn("Закрытая ссылка подтверждена.", self.log.getvalue())
        result = {"id": ADDITIONAL[1], "type": "channel",
                  "active_usernames": ["Another", "FIXTURE_GROUP"]}
        self.assertEqual(self.invites(public=result, first="https://t.me/joinchat/SyntheticSecretCode"),
                         (0, ["@Fixture_Group", ADDITIONAL[0]]))

    def test_foreign_id_stops_lookup_immediately(self):
        self.assertEqual(self.invites(public={"id": GROUP, "type": "channel"}),
                         (3, ["@Fixture_Group"]))
        self.assertIn("Остановитесь", self.log.getvalue())
        self.assertEqual(self.invites(private={"id": CHANNEL, "type": "supergroup"}),
                         (3, ["@Fixture_Group", ADDITIONAL[0]]))

    def test_missing_or_other_invite_is_unconfirmed(self):
        for extra in ({}, {"invite_link": "https://t.me/+syntheticsecretcode_42"},
                      {"invite_link": "https://t.me/+OtherInvitation"}, {"invite_link": None}):
            private = {"id": ADDITIONAL[0], "type": "supergroup", **extra}
            self.assertEqual(self.invites(private=private), (2, ["@Fixture_Group", ADDITIONAL[0]]))
        self.assertIn("Расхождение не доказано", self.log.getvalue())
        self.assertNotIn("OtherInvitation", self.log.getvalue())

    def test_incomplete_public_response_never_confirms(self):
        for result in ({"type": "channel"}, {"id": str(GROUP), "type": "channel"},
                       {"id": ADDITIONAL[1], "type": "channel", "username": "wrong"},
                       {"id": ADDITIONAL[1], "type": "channel", "active_usernames": "Fixture_Group"}):
            self.assertEqual(self.invites(public=result), (2, ["@Fixture_Group", ADDITIONAL[0]]))

    def test_rejected_or_failed_lookup_is_sanitized(self):
        for fault in (429, 403, TimeoutError(TOKEN), setup.Stop(URL)):
            self.assertEqual(self.invites(public=fault), (2, ["@Fixture_Group"]))
            self.assertEqual(self.invites(private=fault), (2, ["@Fixture_Group", ADDITIONAL[0]]))
        self.assertEqual(self.invites(second="https://t.me/+NeverTransmit"), (2, []))
        self.assertEqual(self.invites(first=""), (2, ["@Fixture_Group"]))

    def test_secret_required_and_no_getpass_echo_fallback(self):
        self.assertEqual(setup.verify_invites(self.root, ask=lambda _: self.fail("no input")), 2)
        self.root.mkdir(mode=0o700)
        setup.save_env(self.root, "api", TELEGRAM_BOT_TOKEN=TOKEN, PUBLIC_BASE_URL=setup.ORIGIN)

        def echo_fallback(_):
            warnings.warn(TOKEN, setup.getpass.GetPassWarning)
            self.fail("unmasked input")

        self.assertEqual(setup.verify_invites(self.root, ask=echo_fallback), 2)
        self.exchange.assert_not_called()
        self.assert_private()

    def test_interrupted_invite_check_cancels_the_wizard(self):
        self.root.mkdir(mode=0o700)
        setup.save_env(self.root, "api", TELEGRAM_BOT_TOKEN=TOKEN, PUBLIC_BASE_URL=setup.ORIGIN)
        for error in (KeyboardInterrupt, EOFError):
            with self.assertRaises(error):
                setup.verify_invites(self.root, ask=Mock(side_effect=error))
        self.exchange.assert_not_called()
        self.assert_private()

    def test_no_network_no_prompt_or_directory(self):
        self.exchange.side_effect = setup.Stop("offline")
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertFalse(self.prompts)
        self.assertFalse(self.root.exists())

    def test_reachability_errors_are_sanitized(self):
        connection = self.transport.TelegramHTTPSConnection
        for fault, attempts in ((socket.gaierror(TOKEN), 1), (ssl.SSLError(TOKEN), 1),
                                (TimeoutError(TOKEN), 2), (ConnectionError(TOKEN), 2),
                                (OSError(TOKEN), 1)):
            connection.reset_mock()
            connection.return_value.request.side_effect = fault
            with self.assertRaises(setup.Stop) as rejected:
                self.real_exchange("HEAD", "/")
            self.assertNotIn(TOKEN, str(rejected.exception))
            self.assertEqual(connection.call_count, attempts)
            self.assertEqual(connection.return_value.close.call_count, attempts)

    def test_limited_read_retry_and_no_implicit_writes(self):
        connection = self.transport.TelegramHTTPSConnection
        for status in (200, 302, 429, 502, 503, 504):
            connection.reset_mock()
            response = connection.return_value.getresponse.return_value
            response.status = status
            response.read.return_value = b"reply"
            self.assertEqual(self.real_exchange("POST", f"/bot{TOKEN}/getMe"), (status, b"reply"))
            self.assertEqual(connection.call_count, 2 if status in (502, 503, 504) else 1)
            connection.assert_called_with("api.telegram.org", timeout=10)
        connection.reset_mock()
        with self.assertRaises(setup.Stop):
            self.real_exchange("POST", f"/bot{TOKEN}/sendMessage")
        connection.assert_not_called()

    def test_wrong_token_not_persisted(self):
        self.profile["id"] += 1
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertEqual(self.calls, ["HEAD", "getMe"])
        self.assertFalse(list(self.root.iterdir()))
        self.assert_private()

    def test_invalid_webhook_response_resume_from_saved_token(self):
        self.webhook = {"url": None}
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertEqual(self.calls, ["HEAD", "getMe", "getWebhookInfo"])
        self.assertEqual([p.name for p in self.root.iterdir()], ["api.env"])
        self.webhook = {"url": ""}
        self.assertEqual(self.connect(), 0)
        self.assert_private()

    def test_no_grant_no_saved_channel(self):
        self.permission = False
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertFalse((self.root / "telegram.env").exists())
        self.assertNotIn("getUpdates", self.calls)

    def test_linked_channel_or_non_forum_rejected(self):
        self.channel["linked_chat_id"] = GROUP
        with self.assertRaises(setup.Stop):
            self.connect()
        del self.channel["linked_chat_id"]
        self.group["is_forum"] = False
        self.answers = [CHANNEL_LINK, FIRST]
        with self.assertRaises(setup.Stop):
            self.connect()
        self.assertFalse((self.root / "telegram.env").exists())

    def test_no_topic_fabricated_and_later_resume(self):
        self.answers = [TOKEN, str(CHANNEL), str(GROUP), "t.me/c/13/88", "t.me/c/91/4/6", ""]
        self.assertEqual(self.connect(), 2)
        self.assertFalse((self.root / "topics.json").exists())
        self.answers = [FIRST, FIRST, "146", "148", ""]
        self.assertEqual(self.connect(), 0)
        topics = setup.read_topics(self.root)["topics"]
        self.assertEqual([t["message_thread_id"] for t in topics], [146, 148])
        self.assert_private()

    def test_invitation_or_ambiguous_link_rejected(self):
        for raw in ("t.me/+invite", "t.me/joinchat/9", "t.me/c/13/9/8?thread=7",
                    "http://t.me/c/13/34", "https://t.me.invalid/c/13/5", "t.me/c/13/0/8"):
            with self.assertRaises(ValueError):
                setup.parse_link(raw)
        self.assertEqual(setup.parse_link(CHANNEL_LINK), (CHANNEL, None))

    def test_unsafe_files_and_no_overwrite(self):
        self.assertEqual(self.connect(), 0)
        with self.assertRaises(FileExistsError):
            setup.save(self.root, "api.env", "do-not-replace")
        target = self.root / "api.env"
        target.chmod(0o644)
        with self.assertRaises(ValueError):
            self.connect()
        target.unlink()
        target.symlink_to(self.root / "owner.env")
        with self.assertRaises(OSError):
            self.connect()
        self.root.chmod(0o755)
        with self.assertRaises(ValueError):
            setup.read_topics(self.root)

    def test_denied_methods(self):
        for name in ("getUpdates", "setWebhook", "deleteWebhook", "sendMessage", "sendDocument",
                     "promoteChatMember", "deleteMessage"):
            with self.assertRaises(setup.Stop):
                setup.Telegram(TOKEN).call(name)
        self.exchange.assert_not_called()

    def test_reject_duplicate_tokens_and_mixed_group(self):
        self.assertEqual(self.connect(), 0)
        with (self.root / "telegram.env").open("a") as f:
            f.write("TELEGRAM_BOT_TOKEN=" + TOKEN + "\n")
        with self.assertRaises(ValueError):
            self.connect()
        self.assert_private()

    def test_no_untrusted_group_or_arguments(self):
        with self.assertRaises(ValueError):
            setup.read_env(self.root, "runtime")
        with patch.object(os, "geteuid", return_value=10001):
            self.assertEqual(setup.main(), 1)


if __name__ == "__main__":
    unittest.main()
