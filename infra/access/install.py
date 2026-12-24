"""One-time site-specific install. No root execution from the deploy user's directory."""
import hashlib
import os
from pathlib import Path
from runpy import run_path
import subprocess
import tempfile

ROOT = Path("/opt/radio-zrd/ops")
M = run_path(str(ROOT / "manage.py"))
require, mark, run, sql = (M[k] for k in ("require", "mark", "run", "sql"))
ENTRY = "/usr/bin/python3 -I -B /opt/radio-zrd/ops/manage.py"
SUDO = Path("/etc/sudoers.d/radio-zrd-ops")


def rules():
    return "".join(f"zrd-deploy ALL=(root) NOPASSWD: NOSETENV: {ENTRY} {action}\n"
                   for action in M["ACTIONS"]).encode("ascii")


def validate(path):
    subprocess.run(["/usr/sbin/visudo", "-cf", str(path)], timeout=10, check=True,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def grant():
    mark("sudoers")
    M["site"]()["_trusted_dirs"](SUDO.parent)
    validate("/etc/sudoers")
    with tempfile.NamedTemporaryFile(dir=SUDO.parent, prefix=".zrd.") as temporary:
        temporary.write(rules())
        temporary.flush()
        os.fchmod(temporary.fileno(), 0o440)
        os.fsync(temporary.fileno())
        validate(temporary.name)
        created = False
        try:
            if SUDO.exists():
                require(M["site"]()["_read"](SUDO, 0o440) == rules())
            else:
                os.link(temporary.name, SUDO)
                created = True
            validate("/etc/sudoers")
            cmd = ["/usr/sbin/runuser", "-u", "zrd-deploy", "--", "/usr/bin/sudo",
                   "-n", "-l", "--", *ENTRY.split()]
            for arguments, allowed in [(("status",), True), (("deploy",), True),
                                       (("status", "extra"), False), (("shell",), False)]:
                p = subprocess.run([*cmd, *arguments], timeout=10, cwd="/", stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                require((p.returncode == 0) == allowed)
        except BaseException:
            if created:
                SUDO.unlink()
            raise
    print("ops=enabled", flush=True)


def revision():
    return sql(b"SELECT version_num FROM public.alembic_version;")


def check_db():
    mark("membership_config")
    binding = M["binding"]()
    admin, owner = int(binding["admin"]), int(binding["owner"])
    require(0 < admin < 2**52 and 0 < owner < 2**52 and admin != owner)
    require(sql(b"""SELECT v.settings #>> '{membership,chat_ids,0}' FROM config_head h
                   JOIN config_versions v ON v.id=h.current_id WHERE h.singleton;""")
            == b"-1000000008102")
    require(sql(f"""SELECT NOT EXISTS(SELECT FROM users WHERE
        (role='owner' AND telegram_id<>{owner}) OR
        (telegram_id={owner} AND role<>'owner') OR
        (telegram_id={admin} AND role<>'admin'));""".encode()) == b"t")
    wait = sql(f"""SELECT EXISTS(SELECT FROM membership_checks WHERE telegram_id={admin}
              AND expires_at>clock_timestamp() AND retry_at>clock_timestamp());""".encode())
    require(wait in (b"t", b"f"))
    print("main_group=verified roles=consistent admin_retry_pending=" +
          ("yes" if wait == b"t" else "no"), flush=True)


def install():
    mark("inventory")
    helpers = M["site"]()
    original = ROOT / "original.nginx"
    if not original.exists():
        before = helpers["_site"]()
        require(M["render"](before, "api") == before)
        helpers["_write"](original, before, 0o600)
    slot = M["current"]()
    helpers["_test"](helpers["_site"]())
    helpers["_verify"](active=True, reloaded=False)
    M["health"](slot)
    require(run(*M["DC"], "port", "api", "8000") == b"127.0.0.1:18780")
    check_db()
    mark("bundle")
    for name in ("releases", "backups"):
        (ROOT / name).mkdir(exist_ok=True, mode=0o700)
    data = (ROOT / "application.zip").read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    folder = M["import_release"](digest, data)
    M["write"]("first", digest)
    rev = revision()
    require(rev in (b"0007", b"0008"))
    if rev == b"0007" or not (ROOT / "ddl_done").exists():
        M["backup"]()
    if rev == b"0007":
        mark("migration_0008")
        run(*M["DC"], "--profile", "maintenance", "run", "--rm", "--no-deps",
            "--pull", "never", "-T", "-v",
            str(ROOT / "core-migrate.py") + ":/app/services/api/migrate.py:ro", "-v",
            str(ROOT / "0008_testers.py") + ":/app/migrations/versions/0008_testers.py:ro",
            "migration", seconds=180)
        require(revision() == b"0008")
    mark("isolated_migrator")
    if not (ROOT / "ddl_done").exists():
        run_path(str(ROOT / "init_ddl.py"))["init_ddl"]()
        M["write"]("ddl_done", "0008")
    run(*M["OPS"], "--profile", "extensions", "config", "--quiet", folder=folder)
    grant()
    M["activate"]()
    print("result=ok", flush=True)


if __name__ == "__main__":
    try:
        lock = M["runtime"]()
        try:
            install()
        finally:
            os.close(lock)
    except (Exception, KeyboardInterrupt):
        raise SystemExit("result=blocked stage=" + mark.__globals__["stage"]) from None
