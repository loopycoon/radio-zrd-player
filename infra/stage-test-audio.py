"""Ubuntu operator helper. python3 -I -B stage-test-audio.py < test.mp3

No output. Exit 0 means verified and guarded, 2 wrong invocation/user,
3 wrong file, 4 occupied destination, 5 unsafe mount or local failure.
"""

import hashlib
import os
import pwd
import resource
import signal
import stat
import sys
import time
from pathlib import Path

DEPLOY = "zrd-deploy"
SIZE = 20_000_000
DIGEST = "760d4dba26182a32d850797cc68a3ffddf628470080c6195bdd2cb26c150b6b9"
TTL = 2 * 60 * 60
NAME = "test.mp3"
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def trusted_mount(fd):
    # Match the open descriptor to its Linux mount, even with overlaid mounts.
    info = os.fstat(fd)
    if info.st_uid != 0 or not info.st_mode & stat.S_ISVTX:
        return False
    fields = Path(f"/proc/self/fdinfo/{fd}").read_text("ascii").splitlines()
    mount = next(row.split()[1] for row in fields if row.startswith("mnt_id:"))
    with open("/proc/self/mountinfo", "rb") as mounts:
        for line in mounts:
            left, right = line.split(b" - ", 1)
            parts = left.split()
            if parts[0] == mount.encode():
                return parts[4] == b"/dev/shm" and right.split()[0] == b"tmpfs"
    return False


def same_entry(parent, name, original):
    try:
        current = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return False
    return os.path.samestat(current, os.fstat(original))


def guard(shm, uid, data, ready):
    if not trusted_mount(shm):
        return 5
    folder = f"radio-zrd-{uid}"
    os.mkdir(folder, 0o700, dir_fd=shm)  # Never reuse an existing directory.
    directory = os.open(folder, DIRECTORY, dir_fd=shm)
    try:
        info = os.fstat(directory)
        if info.st_uid != uid or stat.S_IMODE(info.st_mode) != 0o700:
            return 5
        flags = os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_RDWR
        fd = os.open(NAME, flags, 0o600, dir_fd=directory)
        try:
            with os.fdopen(fd, "r+b", closefd=False) as output:
                output.write(data)
                data.clear()
                output.seek(0)
                info = os.fstat(fd)
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1
                        or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size != SIZE
                        or hashlib.file_digest(output, "sha256").hexdigest() != DIGEST
                        or not same_entry(shm, folder, directory)
                        or not same_entry(directory, NAME, fd)):
                    return 5
            # Holding both descriptors prevents inode reuse after early removal.
            deadline = time.clock_gettime(time.CLOCK_BOOTTIME) + TTL
            ready.write(b"\x00")
            ready.close()
            while same_entry(directory, NAME, fd) and same_entry(shm, folder, directory):
                remaining = deadline - time.clock_gettime(time.CLOCK_BOOTTIME)
                if remaining <= 0:
                    break
                time.sleep(min(5.0, remaining))
        finally:
            if same_entry(directory, NAME, fd):
                os.unlink(NAME, dir_fd=directory)
            os.close(fd)
    finally:
        if same_entry(shm, folder, directory):
            os.rmdir(folder, dir_fd=shm)  # Empty only, never recursive.
        os.close(directory)
    return 0


def terminate(*_):
    raise SystemExit(5)


def detach(ready, uid, data):
    os.setsid()
    if os.fork():
        os._exit(0)
    os.chdir("/")
    os.umask(0o077)
    # The SSH channel must not remain open while the private timer runs.
    os.dup2(ready, 3)
    null = os.open("/dev/null", os.O_RDWR)
    for fd in range(3):
        os.dup2(null, fd)
    os.closerange(4, os.sysconf("SC_OPEN_MAX"))
    signal.signal(signal.SIGTERM, terminate)
    with os.fdopen(3, "wb", buffering=0) as reply:
        try:
            result = guard(os.open("/dev/shm", DIRECTORY), uid, data, reply)
        except FileExistsError:
            result = 4
        except Exception:
            result = 5
        if result and not reply.closed:
            reply.write(bytes([result]))


def main():
    uid = os.getuid()
    try:
        user = pwd.getpwuid(uid)
    except KeyError:
        return 2
    if (not sys.flags.isolated or len(sys.argv) != 1 or not uid or uid != os.geteuid()
            or user.pw_name != DEPLOY or user.pw_uid != uid or sys.stdin.isatty()):
        return 2
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    data = bytearray(sys.stdin.buffer.read(SIZE + 1))
    if len(data) != SIZE or hashlib.sha256(data).hexdigest() != DIGEST:
        return 3
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    read_end, write_end = os.pipe()
    pid = os.fork()
    if not pid:
        try:
            os.close(read_end)
            detach(write_end, uid, data)
        finally:
            os._exit(0)
    os.close(write_end)
    os.waitpid(pid, 0)
    result = os.read(read_end, 1)
    return result[0] if result else 5


if __name__ == "__main__":
    try:
        code = main()
    except (Exception, KeyboardInterrupt):
        code = 5
    raise SystemExit(code)
