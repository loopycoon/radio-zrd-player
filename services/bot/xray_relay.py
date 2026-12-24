"""Linux-only byte relay. The API client owns TLS and certificate verification."""

import fcntl
import os
import re
import select
import signal
import socket
import stat
import struct
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore, Event

from services.bot.telegram_transport import open_tunnel


SOCKET = Path("/run/zrd-telegram/api.sock")
UID = 10001
WORKERS = 16
CHUNK = 64 * 1024
CONNECT = 5.0
IDLE = 90.0
LIFETIME = 360.0
POLL = 0.25


def _configured():
    match = re.fullmatch(r"socks5h://127\.0\.0\.1:([1-9][0-9]{0,4})",
                         os.environ.get("TELEGRAM_PROXY_URL", ""))
    return bool(match and int(match[1]) <= 65535)


def _trusted_peer(peer):
    credentials = peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    _, uid, gid = struct.unpack("3i", credentials)
    return uid == gid == UID


@contextmanager
def _directory():
    if not os.getuid() == os.geteuid() == os.getgid() == os.getegid() == UID:
        raise PermissionError
    directory = os.open(SOCKET.parent, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        info = os.fstat(directory)
        if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (UID, UID, 0o700):
            raise PermissionError
        yield directory
    finally:
        os.close(directory)


def _entry(directory):
    info = os.stat(SOCKET.name, dir_fd=directory, follow_symlinks=False)
    if (not stat.S_ISSOCK(info.st_mode) or info.st_nlink != 1
            or (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (UID, UID, 0o600)):
        raise PermissionError
    return info


def _unlink_own(directory, original):
    try:
        current = os.stat(SOCKET.name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return
    if os.path.samestat(current, original):
        os.unlink(SOCKET.name, dir_fd=directory)


def _clear_stale(directory):
    try:
        previous = _entry(directory)
    except FileNotFoundError:
        return
    # An uncoordinated active listener must not be displaced either.
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
        probe.settimeout(1.0)
        try:
            probe.connect(str(SOCKET))
        except ConnectionRefusedError:
            _unlink_own(directory, previous)
            return
        raise FileExistsError


@contextmanager
def _listen():
    if not _configured():
        raise ValueError
    with _directory() as directory:
        # A non-blocking lock on the shared volume protects overlapping restarts.
        # A concurrent health probe may briefly hold LOCK_SH on a stale socket.
        # Allow that reader to finish, but never displace another relay.
        deadline = time.monotonic() + 0.30
        while True:
            try:
                fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
        _clear_stale(directory)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            previous = os.umask(0o177)
            try:
                listener.bind(str(SOCKET))
            finally:
                os.umask(previous)
            original = _entry(directory)
            try:
                listener.listen(WORKERS)
                listener.settimeout(POLL)
                yield listener
            finally:
                _unlink_own(directory, original)


def _health():
    if not _configured():
        return False
    with _directory() as directory:
        _entry(directory)
        try:
            fcntl.flock(directory, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            return False
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.settimeout(1.5)
            probe.connect(str(SOCKET))
            if not _trusted_peer(probe):
                return False
            # Empty input tests the accept loop but never opens a remote tunnel.
            probe.shutdown(socket.SHUT_WR)
            return probe.recv(1) == b""


def _copy(client, upstream, stop, deadline):
    pairs = ((client, upstream), (upstream, client))
    for peer, _ in pairs:
        peer.setblocking(False)
    pending = {}
    ended = set()
    idle = time.monotonic() + IDLE
    while not stop.is_set():
        wait = min(idle, deadline) - time.monotonic()
        if wait <= 0:
            return
        # At most one unread chunk per direction. Never block the reverse path.
        read = [src for src, dst in pairs if src not in ended and dst not in pending]
        if not read and not pending:
            return
        readable, writable, _ = select.select(read, list(pending), [], min(POLL, wait))
        for dst in writable:
            try:
                sent = dst.send(pending[dst])
            except BlockingIOError:
                continue
            if not sent:
                return
            idle = time.monotonic() + IDLE
            if sent == len(pending[dst]):
                del pending[dst]
            else:
                pending[dst] = pending[dst][sent:]
        for src, dst in pairs:
            if src not in readable:
                continue
            try:
                chunk = src.recv(CHUNK)
            except BlockingIOError:
                continue
            if chunk:
                pending[dst] = memoryview(chunk)
                idle = time.monotonic() + IDLE
            else:
                # This direction has drained. The peer may still send its reply.
                ended.add(src)
                dst.shutdown(socket.SHUT_WR)


def _session(client, stop, slots):
    try:
        with client:
            if not _trusted_peer(client):
                return
            deadline = time.monotonic() + LIFETIME
            client.settimeout(CONNECT)
            if not client.recv(1, socket.MSG_PEEK) or stop.is_set() or not _configured():
                return
            with open_tunnel("api.telegram.org", CONNECT) as upstream:
                _copy(client, upstream, stop, deadline)
    except Exception:
        # An interrupted client or proxy affects only this stream. No data or
        # exception text may reach the container log. Never retry by dialing direct.
        return
    finally:
        slots.release()


def _serve(stop):
    slots = BoundedSemaphore(WORKERS)
    with _listen() as listener, ThreadPoolExecutor(max_workers=WORKERS) as pool:
        try:
            while not stop.is_set():
                # Acquire before accepting so the executor queue cannot grow unbounded.
                if not slots.acquire(timeout=POLL):
                    continue
                try:
                    client, _ = listener.accept()
                except TimeoutError:
                    slots.release()
                    continue
                try:
                    pool.submit(_session, client, stop, slots)
                except Exception:
                    client.close()
                    raise
        finally:
            stop.set()


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    try:
        if args == ["--health"]:
            return 0 if _health() else 1
        if args or not _configured():
            return 2
        stop = Event()
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: stop.set())
        _serve(stop)
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
