"""Ubuntu root installer for one verified release's 24-hour initial wizard grant."""

import os
import re
import secrets
import signal
import stat
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path


DIRECTORY = Path("/etc/sudoers.d")
VISUDO = "/usr/sbin/visudo"
SUDO = "/usr/bin/sudo"
USER = "zrd-deploy"
PYTHON = "/usr/bin/python3"
INSTALLER = r"/opt/radio-zrd/check-([0-9a-f]{12})/app/infra/grant-wizard\.py"


class Refused(Exception):
    pass


class RolledBack(Exception):
    pass


class RollbackUnverified(Exception):
    pass


def _trusted(path, *, script=False):
    for entry in (path, *path.parents):
        info = entry.lstat()
        if info.st_uid != 0 or info.st_gid != 0 or info.st_mode & 0o022:
            raise Refused
        if script and entry == path:
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise Refused
        elif not stat.S_ISDIR(info.st_mode):
            raise Refused


def _target():
    import pwd

    match = re.fullmatch(INSTALLER, __file__)
    if (not match or sys.argv != [__file__] or not sys.flags.isolated
            or not sys.flags.dont_write_bytecode or os.getuid() != 0 or os.geteuid() != 0):
        raise Refused
    identity = pwd.getpwnam(USER)
    if identity.pw_uid <= 0 or identity.pw_name != USER:
        raise Refused
    installer = Path(__file__)
    wizard = installer.with_name("telegram-setup.py")
    _trusted(installer, script=True)
    _trusted(wizard, script=True)
    _trusted(DIRECTORY)
    return "zrd-owner-" + match[1], (PYTHON, "-I", "-B", str(wizard), "--initial")


def _verify(argv, expected=0):
    # Never execute any command being checked. Only visudo and sudo list mode run.
    result = subprocess.run(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        cwd="/", env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LC_ALL": "C", "HOME": "/root"},
        timeout=10, check=False,
    )
    if result.returncode != expected:
        raise Refused


def _policy(command, *, active):
    check = (SUDO, "-n", "-l", "-U", USER, "--")
    other = str(Path(command[3]).with_name("connect-telegram.py"))
    _verify((*check, *command), expected=0 if active else 1)
    for denied in (
        ("/usr/bin/docker",), ("/usr/bin/docker", "ps"), ("/bin/sh",), (PYTHON,),
        (PYTHON, "-I", "-B", other, "--initial"), (*command[:-1], "--prepare"),
        (*command[:-1],), (*command, "--extra"),
    ):
        _verify((*check, *denied), expected=1)


def _same(directory, name, original):
    current = os.stat(name, dir_fd=directory, follow_symlinks=False)
    if not os.path.samestat(current, original):
        raise Refused
    return current


def _discard(directory, name, original):
    try:
        _same(directory, name, original)
    except FileNotFoundError:
        return
    os.unlink(name, dir_fd=directory)


def _rollback(directory, name, temporary, original, conflict):
    failed = False
    for candidate in (name, temporary):
        try:
            _discard(directory, candidate, original)
        except Refused:
            # A competing publication won O_EXCL. Never unlink the winner.
            if candidate != name or not conflict:
                failed = True
        except BaseException:
            failed = True
    try:
        os.fsync(directory)
        _verify((VISUDO, "-c"))
    except BaseException:
        failed = True
    if failed:
        raise RollbackUnverified


def _publish(directory, name, command, until):
    stamp = until.strftime("%Y%m%d%H%M%SZ")
    rule = (f"{USER} ALL=(root) NOTAFTER={stamp} NOPASSWD: NOSETENV: "
            f"NOLOG_INPUT: NOLOG_OUTPUT: {' '.join(command)}\n").encode("ascii")
    # @includedir excludes dotted names. Link the checked inode without replacing
    # anything, then remove only our staging name. Retain the fd during verification.
    temporary = "." + name + "." + secrets.token_hex(12)
    fd = os.open(temporary, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY,
                 0o600, dir_fd=directory)
    try:
        original = os.fstat(fd)
        try:
            if os.write(fd, rule) != len(rule):
                raise Refused
            os.fchown(fd, 0, 0)
            os.fchmod(fd, 0o440)
            os.fsync(fd)
            _verify((VISUDO, "-c", "-f", str(DIRECTORY / temporary)))
            _same(directory, temporary, original)
            os.link(temporary, name, src_dir_fd=directory, dst_dir_fd=directory,
                    follow_symlinks=False)
            _discard(directory, temporary, original)
            os.fsync(directory)
            _verify((VISUDO, "-c"))
            _policy(command, active=True)
            info = _same(directory, name, original)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_gid
                    or stat.S_IMODE(info.st_mode) != 0o440 or info.st_nlink != 1):
                raise Refused
        except BaseException as error:
            conflict = isinstance(error, FileExistsError)
            _rollback(directory, name, temporary, original, conflict)
            if conflict:
                raise
            raise RolledBack from None
    finally:
        os.close(fd)


def _install():
    import fcntl

    name, command = _target()
    directory = os.open(DIRECTORY, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            os.stat(name, dir_fd=directory, follow_symlinks=False)
        except FileNotFoundError:
            pass
        else:
            raise FileExistsError
        _verify((VISUDO, "-c"))
        _policy(command, active=False)
        until = datetime.now(UTC).replace(microsecond=0) + timedelta(hours=24)
        _publish(directory, name, command, until)
        return until
    finally:
        os.close(directory)


def _interrupt(*_):
    raise KeyboardInterrupt


def main():
    try:
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            signal.signal(sig, _interrupt)
        until = _install()
    except FileExistsError:
        print("wizard_grant=already_exists")
        return 2
    except RolledBack:
        print("wizard_grant=rolled_back")
        return 3
    except RollbackUnverified:
        print("wizard_grant=rollback_unverified")
        return 4
    except (Exception, KeyboardInterrupt):
        print("wizard_grant=refused")
        return 1
    print("wizard_grant=active until_utc=" + until.strftime("%Y-%m-%dT%H:%M:%SZ"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
