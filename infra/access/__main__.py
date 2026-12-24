"""Entry point of the SHA-pinned single-use operations package."""
import hashlib
import os
from pathlib import Path
from runpy import run_path
import stat
import sys
import zipfile

ROOT = Path("/opt/radio-zrd/ops")
BASE = ROOT.parent / "check-5b0d5566ee3e"
PREVIOUS = "5b0d5566ee3e7f7b92207173da7f868eba627661d5e6d02d5ad25a9488b55291"
READABLE = {"core-migrate.py", "0008_testers.py", "migrate.py", "probe.py", "membership.py"}


def require(value):
    if not value:
        raise ValueError


def stage(package):
    require(os.geteuid() == 0 and sys.flags.isolated and sys.flags.dont_write_bytecode)
    os.umask(0o077)
    for p in (BASE, *BASE.parents):
        info = p.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0
                and not info.st_mode & 0o022)
    require(hashlib.sha256((BASE / "source.zip").read_bytes()).hexdigest() == PREVIOUS)
    ROOT.mkdir(mode=0o700, exist_ok=True)
    info = ROOT.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == info.st_gid == 0
            and stat.S_IMODE(info.st_mode) == 0o700)
    with zipfile.ZipFile(package) as archive:
        for name in archive.namelist():
            require(Path(name).name == name and name not in ("", ".", ".."))
            data = archive.read(name)
            path = ROOT / name
            if path.exists():
                info = path.lstat()
                require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                        and not info.st_mode & 0o022 and path.read_bytes() == data)
            else:
                with path.open("xb") as out:
                    out.write(data)
                    out.flush()
                    os.fsync(out.fileno())
            path.chmod(0o644 if name in READABLE else 0o600)


if __name__ == "__main__":
    try:
        require(os.uname().nodename.split(".")[0] == "radio-zrd" and len(sys.argv) == 1)
        stage(Path(sys.argv[0]))
    except Exception:
        raise SystemExit("result=blocked stage=verify_base") from None
    run_path(str(ROOT / "install.py"), run_name="__main__")
