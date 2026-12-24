"""The route switch and Telegram writes are isolated from the live installation."""
import hashlib
import json
import os
from runpy import run_path

import httpx
import pytest


def test_restore_inherits_dump_at_first_byte(tmp_path, monkeypatch):
    manager = run_path("infra/access/manage.py")
    scope = manager["backup"].__globals__
    (tmp_path / "backups").mkdir()
    monkeypatch.setitem(scope, "ROOT", tmp_path)
    usage = scope["shutil"].disk_usage(tmp_path)._replace(free=2**31)
    monkeypatch.setattr(scope["shutil"], "disk_usage", lambda _: usage)
    monkeypatch.setitem(scope, "run", lambda *a, output, **kw: output.write(b"PGDMP" + b"x" * 64000))
    verified = []

    def restore(args, *, stdin, **kwargs):
        assert args[-2:] == ["pg_restore", "--list"]
        assert os.read(stdin.fileno(), 5) == b"PGDMP"
        verified.append(True)

    monkeypatch.setattr(scope["subprocess"], "run", restore)
    manager["backup"]()
    assert verified == [True]


@pytest.mark.parametrize("broken", [True, False])
def test_switch_preserves_current_or_restores_before(tmp_path, monkeypatch, broken):
    mod = run_path("infra/access/manage.py")
    g = mod["switch"].__globals__
    original = b"proxy_pass http://127.0.0.1:18780;\n" * 4
    monkeypatch.setitem(g, "ROOT", tmp_path)
    monkeypatch.setitem(g, "NGINX", hashlib.sha256(original).hexdigest())
    (tmp_path / "original.nginx").write_bytes(original)
    (tmp_path / "api-a").write_text("a" * 64)
    site = tmp_path / "site"
    site.write_bytes(original)
    events = []

    def change(path, data, mode, *, replace):
        assert path == site and site.read_bytes() == replace and mode == 0o644
        site.write_bytes(data)

    def reload(data, *, active):
        assert active and data == site.read_bytes()
        events.append(data)
        if broken and data != original:
            raise RuntimeError("nginx")

    monkeypatch.setitem(g, "health", lambda slot: events.append(slot))
    monkeypatch.setitem(g, "site", lambda: {
        "SITE": site, "_site": site.read_bytes, "_test": lambda data: None,
        "_write": change, "_reload": reload, "_curl": lambda path: b"401"})
    if broken:
        with pytest.raises(RuntimeError):
            mod["switch"]("api-a", "api")
        assert events[-1] == original and mod["current"]() == "api"
        assert not (tmp_path / "previous").exists()
    else:
        mod["switch"]("api-a", "api")
        assert mod["current"]() == "api-a"
        assert (tmp_path / "previous").read_text() == "original"
        mod["switch"]("api", "api-a")
        assert site.read_bytes() == original
        assert (tmp_path / "previous").read_text() == "a" * 64
    assert events[0] == "api-a"
    with pytest.raises(ValueError):
        mod["render"](original + b"changed", "api-a")


def test_only_global_button_and_readback_after_lost_reply(monkeypatch):
    mod = run_path("infra/access/probe.py")
    seen = []

    class Bot:
        def menu(self):
            return mod["BUTTON"] if seen else {"type": "commands"}

    def send(request):
        assert request.method == "POST" and request.url.path.endswith("/setChatMenuButton")
        assert json.loads(request.read()) == {"menu_button": mod["BUTTON"]}
        seen.append("set")
        raise httpx.ReadTimeout("lost reply")

    monkeypatch.setitem(mod["set_menu"].__globals__, "telegram_http", lambda: httpx.MockTransport(send))
    mod["set_menu"]("test", Bot())
    mod["set_menu"]("test", Bot())
    assert seen == ["set"]


def test_refuse_unknown_operator_and_new_owner_decision(tmp_path, monkeypatch):
    mod = run_path("infra/access/manage.py")
    g = mod["command"].__globals__
    with pytest.raises(ValueError):
        mod["command"]("deploy --build")
    (tmp_path / "first").write_text("a" * 64)
    monkeypatch.setitem(g, "ROOT", tmp_path)
    monkeypatch.setitem(g, "current", lambda: "api-a")
    monkeypatch.setitem(g, "sql", lambda data: b"3|0")
    monkeypatch.setitem(g, "probe", lambda mode: pytest.fail("Owner disabled group beta"))
    with pytest.raises(ValueError):
        mod["activate"]()
