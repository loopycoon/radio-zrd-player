"""First closed staging launch, called only from the verified root setup wizard."""

import fcntl
import hmac
import json
import os
from pathlib import Path
import re
from runpy import run_path
import socket
import stat
import subprocess
import sys
import tempfile


BASE = Path(__file__).resolve().parents[1]
ROOT = Path("/etc/radio-zrd")
DOCKER = "/usr/bin/docker"
COMPOSE = (DOCKER, "compose", "--env-file", "/dev/null", "-f", "infra/staging.yaml",
           "-f", "infra/live/compose.yaml")
DATABASE_FILES = ("postgres.env", "migration.env", "runtime.env")
GROUP = 10001


def require(condition):
    if not condition:
        raise ValueError("closed launch blocked")


def exists(path):
    try:
        path.lstat()  # A dangling symlink also blocks initialization.
    except FileNotFoundError:
        return False
    return True


def runtime(helper, tag):
    require(sys.flags.isolated and os.geteuid() == 0 and all(os.isatty(fd) for fd in (0, 1, 2)))
    require(re.fullmatch("check-[0-9a-f]{12}", tag) and helper["ROOT"] == ROOT)
    require(BASE == Path("/opt/radio-zrd") / tag / "app" and Path.cwd() == BASE)
    helper["protected"](ROOT)


def command(tag, *argv, timeout=15, capture=False):
    # Never inherit Docker contexts, proxy settings, credentials or automatic .env overrides.
    result = subprocess.run(
        list(argv), cwd=BASE, timeout=timeout, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": tag},
    )
    require(result.returncode == 0)
    return result.stdout.strip() if capture else None


def fresh_database():
    require(not any(exists(ROOT / name) for name in DATABASE_FILES))


def fresh_project(tag):
    # Check stopped containers, dangling volumes and networks as well as running services.
    for kind in ("container", "volume", "network"):
        options = ("--all",) if kind == "container" else ()
        for condition in ("label=com.docker.compose.project=zrd-staging", "name=zrd-staging"):
            result = command(tag, DOCKER, kind, "ls", *options, "--quiet", "--filter",
                             condition, capture=True)
            require(result == b"")
    # Reserve nothing and never listen. A conflict must be detected before provisioning.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as check:
        check.bind(("127.0.0.1", 18780))


def verify_secret(path, expected):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o440
                and info.st_uid == 0 and info.st_gid == GROUP and info.st_nlink == 1
                and info.st_size == len(expected))
        require(hmac.compare_digest(source.read(len(expected) + 1), expected))


def install_secret(path, expected):
    # Publish a completely written root:10001 file. link() refuses an existing destination.
    with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as target:
        temporary = Path(target.name)
        try:
            target.write(expected)
            target.flush()
            os.fchown(target.fileno(), 0, GROUP)
            os.fchmod(target.fileno(), 0o440)
            os.fsync(target.fileno())
            os.link(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    verify_secret(path, expected)


def prepare_access(helper, invites):
    binding = helper["closed_binding"]()
    require(isinstance(binding, dict) and binding.keys() == {"owner", "admin", "bot"})
    owner = helper["read_env"](ROOT, "owner")["OWNER_TELEGRAM_ID"]
    token = helper["read_env"](ROOT, "api")["TELEGRAM_BOT_TOKEN"]
    telegram = helper["read_env"](ROOT, "telegram")
    topics = helper["read_topics"](ROOT)
    require(topics["community_group_id"] == int(telegram["TELEGRAM_GROUP_CHAT_ID"]))
    require(owner == binding["owner"] and isinstance(binding["bot"], str)
            and re.fullmatch("[A-Za-z0-9_]{5,32}", binding["bot"])
            and binding["bot"].casefold() == telegram["TELEGRAM_BOT_USERNAME"].casefold())
    admin = binding["admin"]
    identities = (owner, admin, token.partition(":")[0])
    require(all(isinstance(value, str) and re.fullmatch("[1-9][0-9]{0,15}", value)
                and int(value) < 2**52 for value in identities) and len(set(identities)) == 3)
    closed = f"INITIAL_ADMIN_TELEGRAM_ID={admin}\n"
    if (BASE.parent / "owner-scope").is_file():
        closed += run_path(str(BASE / "infra/closed-policy.py"))["environment"]()
    # Only the wizard verifies the two links against Telegram. Never fetch or prompt here.
    if invites is None:
        invites = ("", "")
    else:
        require(type(invites) is tuple and len(invites) == 2 and all(
            type(link) is str and re.fullmatch(
                r"https://t\.me/(?:(?:\+|joinchat/)[A-Za-z0-9_-]{1,256}|[A-Za-z0-9_]{1,32})",
                link,
            ) for link in invites
        ))
    secrets = {
        ROOT / "telegram-token": (token + "\n").encode("ascii"),
        ROOT / "verified-invites": json.dumps(
            invites, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8"),
    }
    has_admin = exists(ROOT / "closed.env")
    # Check every existing binding before writing anything. Never rotate on mismatch.
    if has_admin:
        require(hmac.compare_digest(helper["read_file"](ROOT, "closed.env"), closed))
    missing = []
    for path, expected in secrets.items():
        if exists(path):
            verify_secret(path, expected)
        else:
            missing.append(path)
    for path in missing:
        install_secret(path, secrets[path])
    if not has_admin:
        helper["save"](ROOT, "closed.env", closed)


def http_status(tag, path):
    return command(
        tag, "/usr/bin/curl", "-q", "--silent", "--noproxy", "*", "--proto", "=http",
        "--max-time", "6", "--output", "/dev/null", "--write-out", "%{http_code}",
        "http://127.0.0.1:18780/api/v1/" + path, timeout=10, capture=True,
    )


def launch(helper, tag, invites=None):
    """Provision a new local project once. Stop on any uncertainty, including partial setup."""
    stage = "terminal"
    lock = None
    try:
        runtime(helper, tag)
        lock = os.open(ROOT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        stage = "existing_database_configuration"
        marker = BASE.parent / "database-ready"
        resume = (BASE.parent / "owner-scope").is_file() and exists(marker)
        if resume:
            require(helper["read_file"](BASE.parent, "database-ready") == tag)
            for name in DATABASE_FILES:
                require(bool(helper["read_file"](ROOT, name)))
        else:
            fresh_database()
        stage = "confirmation"
        print(("Продолжаем запуск с сохранённой БД. " if resume else "Закрытая сборка создаст новую БД. ")
              + "Артём — Owner, Станислав — Admin. "
              "Роли активируются только при входе в Mini App.")
        if input("Для запуска введите CLOSED или Enter для отмены > ") != "CLOSED":
            print("closed=skipped")
            return 2
        stage = "docker_prerequisites"
        command(tag, DOCKER, "compose", "version")
        command(tag, DOCKER, "image", "inspect", "--format", "{{.Id}}", "zrd-staging:" + tag)
        command(tag, DOCKER, "volume", "inspect", "--format", "{{.Name}}", "zrd-telegram-socket")
        if not resume:
            stage = "existing_project_or_port"
            fresh_project(tag)
            stage = "access_configuration"
            fresh_database()
            prepare_access(helper, invites)
            os.fsync(lock)
            stage = "database_credentials"
            fresh_database()
            run_path(str(BASE / "infra/secrets.py"))["init_database"](ROOT)
            os.fsync(lock)
            if (BASE.parent / "owner-scope").is_file():
                helper["save"](BASE.parent, "database-ready", tag)
        else:
            prepare_access(helper, invites)
        stage = "compose_configuration"
        command(tag, *COMPOSE, "--profile", "maintenance", "config", "--quiet")
        stage = "database_start"
        command(tag, *COMPOSE, "up", "-d", "--no-build", "--pull", "never", "--wait", "--wait-timeout", "90",
                "db", timeout=600)
        stage = "migration"
        command(tag, *COMPOSE, "--profile", "maintenance", "run", "--rm", "--no-deps",
                "--pull", "never", "-T", "migration", timeout=180)
        stage = "radio_start"
        command(tag, *COMPOSE, "up", "-d", "--no-build", "--pull", "never", "--no-recreate",
                "--wait", "--wait-timeout", "120", "icecast", "redis", "scheduler", "liquidsoap",
                timeout=180)
        stage = "api_start"
        command(tag, *COMPOSE, "up", "-d", "--no-build", "--pull", "never", "--no-deps",
                "--wait", "--wait-timeout", "90", "api", timeout=120)
        stage = "loopback"
        require(command(tag, *COMPOSE, "port", "api", "8000", capture=True) == b"127.0.0.1:18780")
        stage = "health"
        require(http_status(tag, "health") == b"200")
        stage = "admin_protection"
        require(http_status(tag, "admin/config") == b"401")
        stage = "private_uploads"
        require(http_status(tag, "uploads/options") == b"401")
        stage = "telegram_route"
        result = command(tag, *COMPOSE, "exec", "-T", "api", "python", "-m",
                         "services.bot.route_check", timeout=25, capture=True)
        require(re.fullmatch(rb"route=relay TLS=verified HTTP=(200|301|302|303|307|308) "
                             rb"elapsed_ms=[0-9]{1,6}", result))
        print("closed=ready health=200 admin=401 route=relay. API доступен только на сервере.")
        return 0
    except (Exception, KeyboardInterrupt):
        print(f"closed=blocked stage={stage}. Проверьте состояние проекта. "
              "Автоматического сброса и удаления данных нет.")
        return 2
    finally:
        if lock is not None:
            os.close(lock)
