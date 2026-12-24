"""Verified continuation for an incomplete 7524065 installation only."""
import fcntl
from hashlib import sha256
import os
from pathlib import Path
from runpy import run_path
import stat
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path("/opt/radio-zrd/ops")
TAG = "check-5b0d5566ee3e"
ORIGINAL = "7524065cfd706e2c8cbf6cfbfaebd03f042cc95dfb28cfa71d9f17d4429e7d6d"
PATCHED = "3c53a5227fecd159c50ff1c815103437c8ffac07b966854faa69b7ccb55fe0c2"
step = "preflight"


def require(ok):
    if not ok:
        raise ValueError


def mark(name):
    global step
    step = name
    print("step=" + step, flush=True)


def validate(path):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and meta.st_uid == 0 and meta.st_nlink == 1
            and not meta.st_mode & 0o022)


def patch(data):
    result = data.replace(b'with dump.open("rb") as inp:',
                          b"# pg_restore inherits the OS offset, not the BufferedReader's logical position.\n"
                          b'    with dump.open("rb", buffering=0) as inp:').replace(
        b"        inp.seek(0)", b"        require(os.lseek(inp.fileno(), 0, os.SEEK_SET) == 0)\n"
                                b'        mark("backup_verify")')
    require(sha256(result).hexdigest() == PATCHED)
    compile(result, "manage.py", "exec")
    return result


def repair(package):
    mark("verify_original")
    require(sha256(package.read_bytes()).hexdigest() == ORIGINAL)
    target = ROOT / "manage.py"
    with zipfile.ZipFile(package) as bundle:
        corrected = patch(bundle.read("manage.py"))
        for name in bundle.namelist():
            require(Path(name).name == name)
            validate(ROOT / name)
            content = (ROOT / name).read_bytes()
            require(content == bundle.read(name) or (name == target.name and content == corrected))
    mark("read_only_archive_test")
    folder = ROOT / "backups"
    require(folder.resolve() == folder and folder.stat().st_uid == 0
            and not folder.stat().st_mode & 0o077)
    dumps = [p for p in folder.glob("*.dump") if p.lstat().st_size > 5]
    dump = max(dumps, key=lambda f: f.lstat().st_mtime_ns)
    validate(dump)
    with dump.open("rb", buffering=0) as src:
        require(src.read(5) == b"PGDMP" and os.lseek(src.fileno(), 0, os.SEEK_SET) == 0)
        # --list only reads stdin. No PostgreSQL connection or writes.
        subprocess.run(["/usr/bin/docker", "compose", "--env-file", "/dev/null",
                        "-f", "infra/staging.yaml", "-f", "infra/live/compose.yaml",
                        "exec", "-T", "db", "pg_restore", "--list"],
                       env={"PATH": "/usr/bin:/bin", "HOME": "/root", "ZRD_RELEASE": TAG},
                       cwd=ROOT.parent / TAG / "app", stdin=src, check=True, timeout=60,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    mark("patch_verified_manager")
    if target.read_bytes() != corrected:
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as new:
            new.write(corrected)
            new.flush()
            os.fsync(new.fileno())
        os.replace(new.name, target)
    require(sha256(target.read_bytes()).hexdigest() == PATCHED)
    print("backup_check=ok patch=verified", flush=True)


RULE = Path("/etc/sudoers.d/radio-zrd-ops")
PREVIOUS = "5b0d5566ee3e7f7b92207173da7f868eba627661d5e6d02d5ad25a9488b55291"
MANAGER = ROOT / "manage.py"
OLD_MANAGER = "0e192e85a9357315f5c35c54e9a015026f729abff0b2292a8a2347ecd9b7f933"


def manifest():
    mark("identity")
    require(sys.flags.isolated and sys.flags.dont_write_bytecode and os.geteuid() == 0
            and os.uname().nodename.split(".")[0] == "radio-zrd" and len(sys.argv) == 1)
    os.umask(0o077)
    os.chdir("/")
    os.environ.clear()
    os.environ.update(PATH="/usr/sbin:/usr/bin:/sbin:/bin", HOME="/root", LC_ALL="C",
                      ZRD_RELEASE=TAG)
    mark("verify_files")
    base = ROOT.parent / TAG
    for folder in (ROOT, *ROOT.parents, base, base / "app", base / "app/infra", ROOT / "releases"):
        info = folder.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
    require(stat.S_IMODE(ROOT.lstat().st_mode) == 0o700)
    validate(base / "source.zip")
    require(sha256((base / "source.zip").read_bytes()).hexdigest() == PREVIOUS)
    for name in ("application.zip", "first", "original.nginx", "manage.py"):
        validate(ROOT / name)
    digest = sha256((ROOT / "application.zip").read_bytes()).hexdigest()
    require((ROOT / "first").read_text("ascii").strip() == digest)
    folder = ROOT / "releases" / digest
    require(folder.is_dir() and folder.resolve() == folder)
    with zipfile.ZipFile(ROOT / "application.zip") as app:
        for name in app.namelist():
            item = folder / name
            require(item.resolve() == item and folder in item.parents)
            validate(item)
            require(item.read_bytes() == app.read(name))
    if os.path.lexists(RULE):
        print("resume=already_granted check=status", flush=True)
        sys.exit(0)
    require((ROOT / "ddl_done").exists() == Path("/etc/radio-zrd/migrator.env").exists())


def rollback(previous):
    mark("rollback")
    if os.path.lexists(RULE):
        # Retain verified maintenance rights. On a failed menu check switch back to
        # the original API only if this run actually moved its routes.
        managed = run_path(str(MANAGER))
        slot = managed["current"]()
        if slot == "api-a" and (ROOT / "previous").read_text("ascii") == "original":
            managed["switch"]("api", slot)
        require(managed["current"]() == "api")
        print("rollback=original_route ops=enabled db=retained", flush=True)
    elif previous and sha256(MANAGER.read_bytes()).hexdigest() == PATCHED:
        require(sha256(previous).hexdigest() == OLD_MANAGER)
        with tempfile.NamedTemporaryFile(dir=ROOT, delete=False) as saved:
            saved.write(previous)
            saved.flush()
            os.fsync(saved.fileno())
        os.replace(saved.name, MANAGER)
        require(MANAGER.read_bytes() == previous)
        print("rollback=manager_verified db=retained", flush=True)


def resume():
    print("resume=begin", flush=True)
    manifest()
    fd = os.open(ROOT, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    old = MANAGER.read_bytes()
    previous = old if sha256(old).hexdigest() == OLD_MANAGER else None
    mutated = False
    try:
        mark("private_copy")
        with tempfile.TemporaryDirectory(dir=ROOT) as tmp:
            copy = Path(tmp) / "source.zip"
            with copy.open("xb") as out:
                subprocess.run(["/usr/sbin/runuser", "-u", "zrd-deploy", "--", "/usr/bin/head",
                                "-c", "2097153", "/home/zrd-deploy/radio-zrd/releases/ops-"
                                + ORIGINAL + ".zip"], stdin=subprocess.DEVNULL, stdout=out,
                               stderr=subprocess.DEVNULL, check=True, timeout=15)
            repair(copy)
            mutated = True
        mark("verify_route")
        installer = run_path(str(ROOT / "install.py"))
        manager = installer["M"]
        require(manager["current"]() == "api")
        mark("resume_verified_install")
        # The directory lock already serializes this call. The original install()
        # makes a new backup and verifies it before inspecting or applying DDL.
        installer["install"]()
    except (Exception, KeyboardInterrupt):
        failed = step
        if step == "resume_verified_install":
            failed = installer["mark"].__globals__["stage"]
        print("result=blocked stage=" + failed, flush=True)
        if mutated:
            try:
                rollback(previous)
            except Exception:
                print("rollback=manual_check_required", flush=True)
        sys.exit(2)
    finally:
        os.close(fd)


if __name__ == "__main__":
    try:
        resume()
    except (Exception, KeyboardInterrupt):
        raise SystemExit("result=blocked stage=" + step) from None
