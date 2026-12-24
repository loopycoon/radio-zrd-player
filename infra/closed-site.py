"""Extend the inventoried HTTPS server for the closed Mini App, preserving all other routes."""

import fcntl
import hashlib
import os
from pathlib import Path
import re
from runpy import run_path
import stat
import subprocess
import sys
import tempfile
import time


SCRIPT = Path(__file__).absolute()
BASE = SCRIPT.parents[1]
BACKUP = BASE.parent / "nginx-radio-zrd.original"
SITE = Path("/etc/nginx/sites-available/radio-zrd")
ENABLED = Path("/etc/nginx/sites-enabled/radio-zrd")
ORIGINAL = "04bfdbcf610e1dca005af7c406fd02a527535f7425a9c11b39d4dee299860817"
HOST = "radio-zrd.example.invalid"
UPSTREAM = "http://127.0.0.1:18780"
MAX_CONFIG = 128 * 1024


def require(condition):
    if not condition:
        raise ValueError("closed site check failed")


def render(data: bytes) -> bytes:
    """Pure transform. Only activate() may install it, after verifying the source digest."""
    listen = list(re.finditer(rb"(?m)^[ \t]*listen[ \t]+443[ \t]+ssl[ \t]*;"
                              rb"[ \t]*(?:#[^\r\n]*)?\r?\n", data))
    require(len(listen) == 1 and not re.search(rb"(?m)^[ \t]*location[ \t]", data))
    locations = []
    for path, suffix in (("= /closed/", "/"), ("^~ /assets/", ""), ("^~ /api/v1/", "")):
        locations.append(f"""
    location {path} {{
        access_log off;
        client_max_body_size 21m;
        proxy_request_buffering off;
        proxy_buffering off;
        proxy_cache off;
        proxy_http_version 1.1;
        proxy_set_header Host {HOST};
        proxy_set_header Connection "";
        proxy_set_header Authorization $http_authorization;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_pass {UPSTREAM}{suffix};
    }}
""")
    offset = listen[0].end()
    return data[:offset] + "".join(locations).encode("ascii") + data[offset:]


def _trusted_dirs(path):
    for folder in (path, *path.parents):
        info = os.lstat(folder)
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0
                and not info.st_mode & 0o022)


def _runtime():
    require(os.geteuid() == 0 and sys.flags.isolated and Path.cwd() == BASE)
    require(re.fullmatch(r"/opt/radio-zrd/check-[0-9a-f]{12}/app/infra/closed-site\.py",
                         str(SCRIPT)))
    _trusted_dirs(SCRIPT.parent)
    info = os.lstat(SCRIPT)
    require(stat.S_ISREG(info.st_mode) and info.st_uid == info.st_gid == 0
            and not info.st_mode & 0o022 and info.st_nlink == 1)


def _read(path, mode):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as source:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == mode
                and info.st_uid == info.st_gid == 0 and info.st_nlink == 1
                and 0 < info.st_size <= MAX_CONFIG)
        data = source.read(MAX_CONFIG + 1)
        current = os.lstat(path)
        require(len(data) == info.st_size and os.path.samestat(info, current)
                and current.st_uid == current.st_gid == 0 and current.st_nlink == 1
                and current.st_mode == info.st_mode and current.st_size == info.st_size
                and current.st_ctime_ns == info.st_ctime_ns)
        return data


def _site():
    _trusted_dirs(SITE.parent)
    _trusted_dirs(ENABLED.parent)
    link = os.lstat(ENABLED)
    require(stat.S_ISLNK(link.st_mode) and stat.S_IMODE(link.st_mode) == 0o777
            and link.st_uid == link.st_gid == 0
            and link.st_nlink == 1 and os.readlink(ENABLED) in (
                str(SITE), "../sites-available/radio-zrd"))
    return _read(SITE, 0o644)


def _command(*argv, timeout=15, capture=False):
    result = subprocess.run(
        list(argv), stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "HOME": "/root"},
        cwd=BASE, timeout=timeout,
    )
    require(result.returncode == 0)
    if capture:
        return result.stdout.strip()


def _test(expected):
    require(_site() == expected)
    _command("/usr/sbin/nginx", "-t")
    require(_site() == expected)


def _curl(path, *, local=False, head=False):
    args = ["/usr/bin/curl", "-q", "--noproxy", "*", "--silent", "--connect-timeout", "3",
            "--max-time", "7", "--output", "/dev/null", "--write-out",
            "%{http_code}:%{size_download}" if not local and path == "/" else "%{http_code}"]
    if head:
        args.append("--head")
    if local:
        args.extend(["--proto", "=http", UPSTREAM + path])
    else:
        args.extend(["--proto", "=https", "--resolve", HOST + ":443:127.0.0.1",
                     "https://" + HOST + path])
    return _command(*args, capture=True, timeout=10)


def _verify(*, active, reloaded):
    expected = b"200" if active else b"404"
    # A graceful reload can leave an old worker accepting connections very briefly.
    for delay in ((0, 0.25, 0.75, 1) if reloaded else (0,)):
        if delay:
            time.sleep(delay)
        status = _curl("/closed/", head=True)
        if status == expected:
            break
        require(status in (b"200", b"404"))
    require(status == expected)
    require(_curl("/api/v1/health") == expected)
    if active:
        require(_curl("/api/v1/admin/config") == b"401")
    else:
        require(_curl("/assets/") == b"404")
    require(_curl("/radio/first") == (b"401" if active else b"404"))
    require(_curl("/") == b"200:615")


def _inventory():
    _runtime()
    require(not os.path.lexists(BACKUP))
    data = _site()
    require(hashlib.sha256(data).hexdigest() == ORIGINAL)
    render(data)
    _test(data)
    _verify(active=False, reloaded=False)
    require(_site() == data)
    return data


def inventory() -> bool:
    """Run only read checks. No backup, access changes or service reload."""
    try:
        _inventory()
        return True
    except (Exception, KeyboardInterrupt):
        return False


def _write(path, data, mode, *, replace=None):
    """Write in the same directory. Backup creation is exclusive, site replacement atomic."""
    _trusted_dirs(path.parent)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as pending:
        temporary = Path(pending.name)
        try:
            pending.write(data)
            pending.flush()
            os.fchown(pending.fileno(), 0, 0)
            os.fchmod(pending.fileno(), mode)
            os.fsync(pending.fileno())
            require(_read(temporary, mode) == data)
            if replace is None:
                os.link(temporary, path)
            else:
                require(path == SITE and _site() == replace)
                os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)
    require(_read(path, mode) == data)


def _reload(data, *, active):
    _test(data)
    _command("/usr/bin/systemctl", "reload", "nginx", timeout=30)
    _verify(active=active, reloaded=True)
    require(_site() == data)


def activate() -> int:
    """Install only the inventoried change. Never overwrite another operator's edit."""
    lock = None
    attempted = False
    stage = "inventory"
    try:
        _runtime()
        _trusted_dirs(SITE.parent)
        lock = os.open(SITE.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        original = _inventory()
        live = run_path(str(BASE / "infra/live-activate.py"))
        changed = live["render"]({"render": render}, original)
        stage = "local_api"
        require(_curl("/api/v1/health", local=True) == b"200")
        require(_curl("/api/v1/admin/config", local=True) == b"401")
        require(_curl("/", local=True, head=True) == b"200")
        require(_curl("/radio/first", local=True) == b"401")
        stage = "backup"
        require(_site() == original)
        _write(BACKUP, original, 0o600)
        stage = "install"
        attempted = True
        _write(SITE, changed, 0o644, replace=original)
        stage = "reload_or_https"
        _reload(changed, active=True)
        print("closed_site=ready health=200 admin=401")
        return 0
    except (Exception, KeyboardInterrupt):
        rollback = "not_needed"
        if attempted:
            try:
                current = _site()
                if current != original:
                    require(current == changed)
                    _write(SITE, original, 0o644, replace=changed)
                _reload(original, active=False)
                rollback = "verified"
            except (Exception, KeyboardInterrupt):
                rollback = "manual_check_required"
        print(f"closed_site=blocked stage={stage} rollback={rollback}")
        return 2
    finally:
        if lock is not None:
            os.close(lock)
