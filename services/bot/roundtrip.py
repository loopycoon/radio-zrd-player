"""Opt-in P0-B smoke test. Never called by the app or the test collection."""

import argparse
import hashlib
import json
import os
import re
import signal
import stat
import subprocess
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from services.bot.storage import GET_FILE_MAX_BYTES, StorageError, StorageProvider, TelegramStorage
from services.worker.audio import AudioCache, AudioError, inspect_upload
from services.worker.synthetic import write_mp3


def probe(storage: StorageProvider, *, delete: bool = False) -> dict:
    with TemporaryDirectory() as work:
        root = Path(work)
        source = root / "synthetic.mp3"
        cache = AudioCache(root / "cache")
        # Fixed test vector for the approved P0 boundary, not a user upload policy.
        write_mp3(source, seconds=480, bitrate=320, size_bytes=GET_FILE_MAX_BYTES)
        with (
            source.open("rb") as stream,
            cache.store(iter(lambda: stream.read(65536), b""), limit=GET_FILE_MAX_BYTES) as cached,
        ):
            source.unlink()
            started = perf_counter()
            ref = storage.put(cached.path, idempotency_key="p0-synthetic")
            verified = perf_counter()
        if cached.path.exists():
            raise StorageError("cache_not_released")
        reread = root / "reread.mp3"
        fetching = perf_counter()
        storage.fetch(ref, reread)
        finished = perf_counter()
        with reread.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if (
            cached.sha256 != digest
            or ref.sha256 != digest
            or cached.size_bytes != reread.stat().st_size
            or cached.size_bytes != GET_FILE_MAX_BYTES
        ):
            raise StorageError("integrity")
        if delete:
            storage.delete(ref)
        return {
            "bytes": cached.size_bytes,
            "source_seconds": 480,
            "put_and_verify_ms": round((verified - started) * 1000),
            "fetch_ms": round((finished - fetching) * 1000),
            "sha256": digest,
            "test_message_deleted": delete,
        }


@contextmanager
def _deadline():
    """Total CLI deadline, including subprocesses, reads, retries and slow transfers."""

    def stop(*_):
        raise StorageError("roundtrip_timeout")

    previous = signal.signal(signal.SIGALRM, stop)
    signal.setitimer(signal.ITIMER_REAL, 240)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _download_hash(storage, ref):
    with TemporaryDirectory(dir="/dev/shm") as work:
        path = Path(work) / "download.mp3"
        storage.fetch(ref, path)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if path.stat().st_size != ref.size or digest != ref.sha256:
            raise StorageError("integrity")
        return digest


class _MusicStorage(TelegramStorage):
    """put() already calls verify(). Capture the first read, not a third download."""

    first_digest = None

    def verify(self, ref):
        self.first_digest = _download_hash(self, ref)


def _connected(config):
    values = (
        "TELEGRAM_BOT_TOKEN",
        "TELEGRAM_BOT_USERNAME",
        "TELEGRAM_STORAGE_CHAT_ID",
        "TELEGRAM_GROUP_CHAT_ID",
        "TELEGRAM_TEST_CHANNEL_ID",
    )
    if not isinstance(config, dict) or not all(
        isinstance(config.get(key), str) and config[key] for key in values
    ):
        raise StorageError("invalid_config")
    token, username, channel, group, confirmed = (config[key] for key in values)
    if not re.fullmatch(r"@?[A-Za-z0-9_]{5,32}", username) or not all(
        re.fullmatch(r"-1[0-9]{12}", key) and -1_997_852_516_352 <= int(key) < -1_000_000_000_000
        for key in (channel, group)
    ):
        raise StorageError("invalid_config")
    if confirmed != channel or group == channel:
        raise StorageError("unconfirmed_test_channel")
    return _MusicStorage(token, int(channel), username=username)


def _open_regular(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise StorageError("invalid_file")
    return os.fdopen(fd, "rb")


def music_probe(source, *, storage=None, delete=False):
    """Fixed P0 eligibility check only. Never creates a track or modifies the library."""
    limits = json.loads(Path("config/defaults.json").read_text(encoding="utf-8"))["uploads"]
    limits["max_file_bytes"] = min(limits["max_file_bytes"], GET_FILE_MAX_BYTES)
    with TemporaryDirectory(dir="/dev/shm") as work:
        cache = AudioCache(Path(work), max_bytes=GET_FILE_MAX_BYTES)
        with inspect_upload(iter(lambda: source.read(65536), b""), limits, cache=cache) as item:
            result = {
                "bytes": item.size_bytes,
                "source_seconds": item.duration_seconds,
                "bitrate_kbps": item.bitrate_kbps,
                "sample_rate_hz": item.sample_rate,
                "channels": item.channels,
                "source_sha256": item.sha256,
            }
            if storage is None:
                return {**result, "mode": "local_only"}
            started = perf_counter()
            ref = storage.put(item.path, idempotency_key="p0-licensed-" + item.sha256)
            verified = perf_counter()
        if item.path.exists():
            raise StorageError("cache_not_released")
        if ref.size != item.size_bytes or storage.first_digest != item.sha256:
            raise StorageError("integrity")
        fetching = perf_counter()
        second = _download_hash(storage, ref)
        finished = perf_counter()
        if second != item.sha256:
            raise StorageError("integrity")
        if delete:
            storage.delete(ref)
        return {
            **result,
            "mode": "test_channel",
            "first_fetch_sha256": storage.first_digest,
            "second_fetch_sha256": second,
            "test_message_deleted": delete,
            "put_and_verify_ms": round((verified - started) * 1000),
            "fetch_ms": round((finished - fetching) * 1000),
        }


def _licensed(args, settings):
    with _deadline():
        if args.send_to_test_channel:
            if not args.confirm_no_audience:
                raise StorageError("unconfirmed_test_channel")
            if args.settings_stdin:
                line = sys.stdin.buffer.readline(4097)
                if len(line) > 4096 or not line.endswith(b"\n"):
                    raise StorageError("invalid_config")
                settings = json.loads(line)
            adapter = _connected(settings)
        else:
            adapter = nullcontext(None)
        with adapter as storage:
            handle = (
                nullcontext(sys.stdin.buffer)
                if args.licensed_file == "-"
                else _open_regular(args.licensed_file)
            )
            with handle as source:
                return music_probe(source, storage=storage, delete=args.delete_test_message)


def main(argv=None, *, settings=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--send-to-test-channel", action="store_true")
    parser.add_argument("--delete-test-message", action="store_true")
    parser.add_argument("--licensed-file", help="Approved local MP3 path or - for stdin")
    parser.add_argument("--settings-stdin", action="store_true")
    parser.add_argument("--confirm-no-audience", action="store_true")
    args = parser.parse_args(argv)
    if args.licensed_file == "":
        parser.error("expected a file or -")
    if not args.licensed_file and not args.send_to_test_channel:
        parser.error("select a local licensed file or opt in to the synthetic test")
    if (
        (args.confirm_no_audience or args.settings_stdin)
        and not args.licensed_file
        or not args.send_to_test_channel
        and (args.confirm_no_audience or args.settings_stdin or args.delete_test_message)
    ):
        parser.error("invalid test mode")
    config = os.environ if settings is None else settings
    try:
        if args.licensed_file:
            print(json.dumps(_licensed(args, settings)))
            return 0
        token = config.get("TELEGRAM_BOT_TOKEN", "")
        username = config.get("TELEGRAM_BOT_USERNAME", "")
        if not username:
            raise StorageError("missing_username")
        chat_id = int(config.get("TELEGRAM_STORAGE_CHAT_ID", ""))
        if chat_id == int(config.get("TELEGRAM_GROUP_CHAT_ID", "")):
            raise StorageError("invalid_config")
        with TelegramStorage(token, chat_id, username=username) as storage:
            print(json.dumps(probe(storage, delete=args.delete_test_message)))
    except AudioError as exc:
        print(json.dumps({"error": exc.code}))
        return 1
    except StorageError as exc:
        print(json.dumps({"error": exc.code, "retry_after": exc.retry_after}))
        return 1
    except (ValueError, OSError, subprocess.SubprocessError, RecursionError):
        print('{"error":"check_test_configuration_or_media_tools"}')
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
