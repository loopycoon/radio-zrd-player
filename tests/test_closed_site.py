"""Synthetic HTTPS server and mocked commands only. No live operations or real Nginx files."""

import hashlib
import importlib.util
import os
from pathlib import Path
import stat
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


ORIGINAL = b"""server {
    server_name demo.invalid;
    root /var/www/demo;
    index index.html;
    listen 443 ssl; # managed by Certbot
    ssl_certificate /test/public.pem;
    ssl_certificate_key /test/private.pem;
}
server {
    listen 80;
    return 301 https://demo.invalid$request_uri;
}
"""
PRIVATE = b"synthetic-private-diagnostic"


@pytest.fixture
def site(tmp_path):
    spec = importlib.util.spec_from_file_location("closed_site", "infra/closed-site.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.SITE = tmp_path / "nginx/sites-available/radio-zrd"
    mod.ENABLED = tmp_path / "nginx/sites-enabled/radio-zrd"
    mod.BACKUP = tmp_path / "release/nginx-radio-zrd.original"
    for path in (mod.SITE, mod.ENABLED, mod.BACKUP):
        path.parent.mkdir(parents=True, mode=0o755)
    mod.SITE.write_bytes(ORIGINAL)
    mod.SITE.chmod(0o644)
    mod.ENABLED.symlink_to(mod.SITE)
    mod.ORIGINAL = hashlib.sha256(ORIGINAL).hexdigest()
    from runpy import run_path
    live = run_path("infra/live-activate.py")
    mod.run_path = Mock(return_value=live)
    mod.live_render = lambda raw: live["render"]({"render": mod.render}, raw)
    mod.BASE = Path("/opt/radio-zrd/check-123456abcdef/app")
    mod.SCRIPT = mod.BASE / "infra/closed-site.py"
    mod.Path = Mock(wraps=Path)
    mod.Path.cwd.return_value = mod.BASE
    mod.sys = SimpleNamespace(flags=SimpleNamespace(isolated=True))
    mod.time = SimpleNamespace(sleep=Mock())
    state = SimpleNamespace(mod=mod, commands=[], nginx_tests=0, reloads=0, active=False,
                            fault=None, wrong_owner=None, request_error=None)
    mod.os = SimpleNamespace(**vars(os))
    mod.os.geteuid = lambda: 0
    mod.os.fchown = Mock()

    def metadata(info, path=None):
        fields = list(info)
        fields[stat.ST_UID] = 1001 if state.wrong_owner is not None and path == state.wrong_owner else 0
        fields[stat.ST_GID] = 0
        if path is not None and not path.is_relative_to(tmp_path):
            fields[stat.ST_MODE] &= ~0o022
        return os.stat_result(fields)

    def lookup(path):
        path = Path(path)
        if path == mod.SCRIPT:
            return metadata(os.lstat(__file__), path)
        if path in mod.SCRIPT.parents:
            return metadata(os.lstat(tmp_path), path)
        return metadata(os.lstat(path), path)

    mod.os.lstat = lookup
    mod.os.fstat = lambda fd: metadata(os.fstat(fd))
    mod.os.replace = Mock(wraps=os.replace)
    devnull, pipe = mod.subprocess.DEVNULL, mod.subprocess.PIPE

    def command(argv, **kwargs):
        state.commands.append(argv)
        assert kwargs["stdin"] == kwargs["stderr"] == devnull
        assert kwargs["cwd"] == mod.BASE and 0 < kwargs["timeout"] <= 30
        assert set(kwargs["env"]) == {"PATH", "HOME"} and "shell" not in kwargs
        code = 0
        output = PRIVATE
        if argv == ["/usr/sbin/nginx", "-t"]:
            state.nginx_tests += 1
            if state.fault == "nginx" and state.nginx_tests == 2:
                code = 1
            if state.fault == "pre_nginx":
                code = 1
            if state.fault == "changed_while_testing" and state.nginx_tests == 1:
                mod.SITE.write_bytes(b"edited by operator")
            if state.fault == "after_install" and state.nginx_tests == 2:
                mod.SITE.write_bytes(b"edited by operator")
        elif argv == ["/usr/bin/systemctl", "reload", "nginx"]:
            state.reloads += 1
            state.active = mod.SITE.read_bytes() == mod.live_render(ORIGINAL)
            if state.fault == "reload" and state.reloads == 1:
                code = 1
            if state.fault == "interrupted" and state.reloads == 1:
                raise KeyboardInterrupt
            if state.fault == "timeout" and state.reloads == 1:
                raise TimeoutError(PRIVATE)
            if state.fault == "rollback_reload":
                code = 1
        else:
            assert argv[:4] == ["/usr/bin/curl", "-q", "--noproxy", "*"]
            assert not {"--location", "-L", "--insecure", "-k"} & set(argv)
            assert kwargs["stdout"] == pipe
            local = argv[-1].startswith(mod.UPSTREAM + "/")
            if local:
                assert "=http" in argv and "--resolve" not in argv
                path = argv[-1].removeprefix(mod.UPSTREAM)
                response = {"/": b"200", "/api/v1/health": b"200", "/api/v1/admin/config": b"401"}
            else:
                assert argv[-1].startswith("https://radio-zrd.example.invalid/") and "=https" in argv
                assert argv[argv.index("--resolve") + 1] == "radio-zrd.example.invalid:443:127.0.0.1"
                path = argv[-1].removeprefix("https://" + mod.HOST)
                response = {"/": b"200:615", "/closed/": b"404", "/assets/": b"404",
                            "/api/v1/health": b"404"}
                if state.active:
                    response.update({"/closed/": b"200", "/api/v1/health": b"200",
                                     "/api/v1/admin/config": b"401"})
            assert ("--head" in argv) == (path == "/closed/" or (local and path == "/"))
            response["/radio/first"] = b"401" if local or state.active else b"404"
            output = response[path]
            phase = "local" if local else "live" if state.active else "inventory"
            if state.request_error and state.request_error[:2] == (phase, path):
                output = state.request_error[2]
        return SimpleNamespace(returncode=code, stdout=output, stderr=PRIVATE)

    mod.subprocess = SimpleNamespace(run=Mock(side_effect=command), DEVNULL=devnull, PIPE=pipe)
    return state


def test_template_changes_only_three_locations_on_tls_server(site):
    data = site.mod.render(ORIGINAL)
    before, after = ORIGINAL.split(b"# managed by Certbot\n")
    assert data.startswith(before + b"# managed by Certbot\n") and data.endswith(after)
    assert data.count(b"location ") == 3 and b"location = /closed/" in data
    assert b"location ^~ /assets/" in data and b"location ^~ /api/v1/" in data
    assert data.count(b"proxy_pass http://127.0.0.1:18780/;") == 1
    assert data.count(b"proxy_pass http://127.0.0.1:18780;") == 2
    for item in (b"access_log off;", b"proxy_set_header X-Real-IP $remote_addr;",
                 b"proxy_set_header X-Forwarded-For $remote_addr;",
                 b"proxy_set_header Authorization $http_authorization;"):
        assert data.count(item) == 3
    assert b"$http_x_real_ip" not in data and b"/radio/" not in data
    for invalid in (b"", data, ORIGINAL * 2, ORIGINAL.replace(b"443 ssl", b"8443 ssl")):
        with pytest.raises(ValueError):
            site.mod.render(invalid)


@pytest.mark.parametrize("relative", [True, False])
def test_inventory_checks_live_baseline_without_writes_or_reload(site, relative):
    mod = site.mod
    if relative:
        mod.ENABLED.unlink()
        mod.ENABLED.symlink_to("../sites-available/radio-zrd")
    inode = mod.SITE.stat().st_ino
    assert mod.inventory() is True
    assert mod.SITE.stat().st_ino == inode and mod.SITE.read_bytes() == ORIGINAL
    assert not mod.BACKUP.exists() and not site.reloads and site.nginx_tests == 1
    mod.os.replace.assert_not_called()
    assert all(not cmd[-1].startswith(mod.UPSTREAM) for cmd in site.commands)


@pytest.mark.parametrize("fault", [
    "uid", "isolation", "script", "site_owner", "link_owner", "wrong_hash", "mode", "directory",
    "hardlink", "site_symlink", "link_chain", "regular_enabled", "backup", "pre_nginx",
    "changed_while_testing",
])
def test_unsafe_inventory_never_installs_or_reloads(site, fault):
    mod = site.mod
    if fault == "uid":
        mod.os.geteuid = lambda: 10001
    elif fault == "isolation":
        mod.sys.flags.isolated = False
    elif fault == "script":
        mod.SCRIPT = Path("/tmp/closed-site.py")
    elif fault == "site_owner":
        site.wrong_owner = mod.SITE
    elif fault == "link_owner":
        site.wrong_owner = mod.ENABLED
    elif fault == "wrong_hash":
        mod.SITE.write_bytes(ORIGINAL + b"\n")
    elif fault == "mode":
        mod.SITE.chmod(0o600)
    elif fault == "directory":
        mod.SITE.parent.chmod(0o775)
    elif fault == "hardlink":
        os.link(mod.SITE, mod.SITE.with_name("copy"))
    elif fault == "site_symlink":
        target = mod.SITE.with_name("other")
        mod.SITE.rename(target)
        mod.SITE.symlink_to(target)
    elif fault == "link_chain":
        other = mod.ENABLED.with_name("other")
        other.symlink_to(mod.SITE)
        mod.ENABLED.unlink()
        mod.ENABLED.symlink_to(other)
    elif fault == "regular_enabled":
        mod.ENABLED.unlink()
        mod.ENABLED.write_bytes(ORIGINAL)
    elif fault == "backup":
        mod.BACKUP.write_bytes(PRIVATE)
    else:
        site.fault = fault
    assert not mod.inventory()
    assert mod.activate() == 2 and not site.reloads
    mod.os.replace.assert_not_called()
    if fault == "backup":
        assert mod.BACKUP.read_bytes() == PRIVATE
    else:
        assert not mod.BACKUP.exists()


@pytest.mark.parametrize("phase,path,value", [
    ("inventory", "/", b"200:616"), ("inventory", "/assets/", b"200"),
    ("inventory", "/closed/", b"200"), ("inventory", "/api/v1/health", b"200"),
    ("local", "/api/v1/health", b"500"), ("local", "/api/v1/admin/config", b"200"),
    ("local", "/", b"404"),
])
def test_existing_route_or_unhealthy_backend_stops_before_backup(site, phase, path, value):
    site.request_error = (phase, path, value)
    assert site.mod.activate() == 2 and not site.mod.BACKUP.exists()
    assert site.mod.SITE.read_bytes() == ORIGINAL and not site.reloads


def test_atomic_activation_with_private_original_and_no_second_install(site):
    mod = site.mod
    link = mod.ENABLED.lstat().st_ino
    assert mod.activate() == 0 and site.active
    assert site.nginx_tests == 2 and site.reloads == 1
    assert mod.SITE.read_bytes() == mod.live_render(ORIGINAL)
    assert stat.S_IMODE(mod.SITE.stat().st_mode) == 0o644
    assert mod.ENABLED.lstat().st_ino == link and mod.ENABLED.read_bytes() == mod.SITE.read_bytes()
    assert mod.BACKUP.read_bytes() == ORIGINAL and stat.S_IMODE(mod.BACKUP.stat().st_mode) == 0o600
    assert mod.os.replace.call_count == 1
    assert mod.activate() == 2 and site.reloads == 1


@pytest.mark.parametrize("fault", [
    "nginx", "reload", "interrupted", "timeout",
    ("/", b"200:0"), ("/closed/", b"404"), ("/api/v1/health", b"503"),
    ("/api/v1/admin/config", b"200"), ("/api/v1/admin/config", b"403"),
])
def test_post_install_error_restores_and_rechecks_original(site, fault, capsys):
    if isinstance(fault, tuple):
        site.request_error = ("live", *fault)
    else:
        site.fault = fault
    assert site.mod.activate() == 2 and not site.active
    assert site.mod.SITE.read_bytes() == site.mod.BACKUP.read_bytes() == ORIGINAL
    assert site.nginx_tests == 3 and site.reloads == (1 if fault == "nginx" else 2)
    assert site.mod.os.replace.call_count == 2
    assert site.commands[-1][-1] == "https://radio-zrd.example.invalid/"
    out, err = capsys.readouterr()
    assert "rollback=verified" in out and PRIVATE.decode() not in out and not err


@pytest.mark.parametrize("fault", ["after_install", "rollback_reload"])
def test_concurrent_edit_or_failed_rollback_is_reported_without_clobbering(site, fault, capsys):
    site.fault = fault
    assert site.mod.activate() == 2
    if fault == "after_install":
        assert not site.reloads and site.mod.SITE.read_bytes() == b"edited by operator"
    else:
        assert site.mod.SITE.read_bytes() == ORIGINAL
    assert site.mod.BACKUP.read_bytes() == ORIGINAL
    assert "rollback=manual_check_required" in capsys.readouterr().out
