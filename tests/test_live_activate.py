"""Synthetic HTTPS server and in-memory probes. No credentials, processes or host writes."""

import hashlib
import importlib.util
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, Mock, call, patch


ORIGINAL = b"""server {
    server_name demo.invalid;
    root /var/www/demo;
    listen 443 ssl; # managed by Certbot
    ssl_certificate /test/public.pem;
    ssl_certificate_key /test/private.pem;
}
server {
    listen 80;
    return 301 https://demo.invalid$request_uri;
}
"""


def load(name):
    path = Path(__file__).resolve().parents[1] / "infra" / (name + ".py")
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, {"fcntl": MagicMock()}):
        spec.loader.exec_module(module)
    return module


class LiveActivation(unittest.TestCase):
    def setUp(self):
        live = self.live = load("live-activate")
        render = load("closed-site").render
        self.previous = render(ORIGINAL)
        self.site = dict(
            ORIGINAL=hashlib.sha256(ORIGINAL).hexdigest(),
            SITE="site", BACKUP="backup", render=render,
            _read=Mock(return_value=ORIGINAL), _site=Mock(return_value=self.previous),
            _test=Mock(), _verify=Mock(), _curl=Mock(return_value=b"404"),
            _write=Mock(), _reload=Mock(),
        )
        self.changed = live.render(self.site, ORIGINAL)
        live.runtime = Mock(return_value=self.site)
        live.stage = Mock()
        live.backup = Mock()
        live.run = Mock()
        live.subprocess = SimpleNamespace(PIPE=-1, run=Mock(side_effect=AssertionError))
        live.PRIOR = MagicMock()
        live.RELEASE = MagicMock()
        live.PRIOR.__truediv__.return_value.is_file.return_value = True

    def test_https_is_preserved_and_only_exact_stream_added(self):
        before, after = self.live.authorize_site(self.site)
        self.assertEqual(before, self.previous)
        self.site["_test"].assert_called_once_with(before)
        self.site["_verify"].assert_called_once_with(active=True, reloaded=False)
        self.site["_curl"].assert_called_once_with("/radio/first")
        self.assertEqual(after.count(b"location = /radio/first {"), 1)
        prefix, stream = after.split(b"    location = /radio/first {")
        stream, suffix = stream.split(b"\n    }\n", 1)
        for setting in (b"limit_except GET { deny all; }", b"access_log off;",
                        b"proxy_set_header Cookie $http_cookie;",
                        b"proxy_set_header Icy-MetaData $http_icy_metadata;",
                        b"proxy_buffering off;", b"proxy_cache off;",
                        b"proxy_pass http://127.0.0.1:18780;"):
            self.assertIn(setting, stream)
        self.assertEqual(after.count(b"client_max_body_size 24000000;"), 3)
        self.assertIn(b"location ^~ /api/v1/ {\n        proxy_read_timeout 300s;", after)
        restored = (prefix.removesuffix(b"\n") + suffix).replace(
            b"client_max_body_size 24000000;", b"client_max_body_size 21m;"
        ).replace(b"\n        proxy_read_timeout 300s;", b"")
        self.assertEqual(restored, before)

    def test_drift_or_existing_route_blocks_before_database_and_commands(self):
        for key, value in (("_read", ORIGINAL + b"\n"), ("_site", self.previous + b"\n"),
                           ("_curl", b"200"), ("_curl", b"401")):
            with self.subTest(key=key, size=len(value)):
                probe = self.site[key]
                default = probe.return_value
                probe.return_value = value
                with self.assertRaises(ValueError):
                    self.live.activate(self.site)
                probe.return_value = default
                self.live.run.assert_not_called()
                self.live.backup.assert_not_called()
                self.site["_write"].assert_not_called()

    def test_both_endpoints_must_deny_before_publishing(self):
        for replies in ([b"200"], [b"401", b"503"]):
            with self.subTest(replies=replies):
                self.site["_curl"].side_effect = replies
                with self.assertRaises(ValueError):
                    self.live.publish(self.site, self.previous, self.changed)
                self.site["_write"].assert_not_called()
                self.site["_reload"].assert_not_called()

    def test_failed_public_check_restores_only_our_change(self):
        for current in (self.changed, b"edited concurrently"):
            with self.subTest(ours=current == self.changed):
                self.site["_curl"].side_effect = [b"401", b"401", b"401", b"200"]
                self.site["_site"].return_value = current
                writes = self.site["_write"] = Mock()
                reloads = self.site["_reload"] = Mock()
                with self.assertRaises(ValueError):
                    self.live.publish(self.site, self.previous, self.changed)
                expected = [call("backup", self.previous, 0o600),
                            call("site", self.changed, 0o644, replace=self.previous)]
                active = [call(self.changed, active=True)]
                if current == self.changed:
                    expected.append(call("site", self.previous, 0o644, replace=self.changed))
                    active.append(call(self.previous, active=True))
                self.assertEqual(writes.call_args_list, expected)
                self.assertEqual(reloads.call_args_list, active)

    def test_activation_order_and_fail_closed_relay(self):
        live = self.live
        events = []
        live.backup.side_effect = lambda: events.append("backup")
        self.site["_curl"].side_effect = [b"404", b"401", b"401", b"401", b"401"]
        relay = b"route=relay TLS=verified HTTP=302"

        def command(*args, **kwargs):
            self.assertEqual(args[:len(live.COMPOSE)], live.COMPOSE)
            self.assertFalse({"down", "--down", "--remove-orphans", "stop", "rm"} & set(args))
            if "images" in args:
                return b"image"
            if "port" in args:
                return b"127.0.0.1:18780"
            if "migration" in args or "up" in args:
                events.append(args[-1])
            if "services.bot.route_check" in args:
                events.append("route")
                return relay

        live.run.side_effect = command
        live.activate(self.site)
        self.assertEqual(events, ["backup", "migration", "liquidsoap", "api", "route"])
        self.assertEqual(self.site["_curl"].call_args_list, [
            call("/radio/first"), call("/radio/first", local=True),
            call("/api/v1/uploads/options", local=True),
            call("/radio/first"), call("/api/v1/uploads/options"),
        ])
        self.site["_reload"].assert_called_once_with(self.changed, active=True)
        self.assertEqual(live.stage.call_args, call("closed_waiting_for_tracks"))
        self.site["_write"].reset_mock()
        self.site["_curl"].side_effect = [b"404"]
        relay = b"route=unknown"
        with self.assertRaises(ValueError):
            live.activate(self.site)
        self.site["_write"].assert_not_called()

    def test_finished_is_mandatory_even_on_direct_activation(self):
        self.live.PRIOR.__truediv__.side_effect = lambda name: Mock(
            is_file=Mock(return_value=name != "finished"))
        with self.assertRaises(ValueError):
            self.live.activate(self.site)
        self.live.run.assert_not_called()
        self.site["_read"].assert_not_called()

    def test_wait_for_wizard_and_expiration(self):
        live = self.live
        live.sys = SimpleNamespace(argv=["live-activate.py", "--after-wizard"])
        live.activate = Mock()
        live.time = SimpleNamespace(sleep=Mock(), monotonic=Mock(return_value=0))
        status = live.RELEASE.__truediv__.return_value
        status.read_text.return_value = "waiting_for_wizard\n"
        finished = live.PRIOR.__truediv__.return_value
        finished.is_file.side_effect = [False, True]
        live.time.sleep.side_effect = lambda _: live.activate.assert_not_called()
        live.main()
        live.time.sleep.assert_called_once_with(5)
        self.assertEqual(live.PRIOR.__truediv__.call_args_list, [call("finished")] * 2)
        live.activate.assert_called_once_with(self.site)
        live.activate.reset_mock()
        finished.is_file.side_effect = [False]
        live.time.monotonic.side_effect = [0, 86400]
        with self.assertRaises(ValueError):
            live.main()
        status.read_text.return_value = "migration\n"
        with self.assertRaises(ValueError):
            live.main()
        live.activate.assert_not_called()
        live.run.assert_not_called()
