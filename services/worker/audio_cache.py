"""Short-lived, process-safe leases on a dedicated Linux tmpfs."""

import fcntl
import hashlib
import hmac
import os
import re
import time
import uuid
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path


class AudioError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class CachedAudio:
    path: Path
    size_bytes: int
    sha256: str


class AudioCache:
    """Keep the original bytes leased until processing or playback ends."""

    def __init__(self, root: Path, *, max_bytes: int = 128 * 1024**2, ttl_seconds: int = 900):
        self.root = root.absolute()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.is_symlink() or self.root.stat().st_uid != os.getuid():
            raise ValueError("unsafe_cache")
        if self.root.stat().st_mode & 0o022 or max_bytes <= 0 or ttl_seconds <= 0:
            raise ValueError("unsafe_cache")
        self.max_bytes = max_bytes
        self.ttl_seconds = ttl_seconds
        self.cleanup(startup=True)

    @contextmanager
    def _exclusive(self):
        # A separate open per critical section also synchronizes sibling threads.
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
        finally:
            os.close(fd)

    def _files(self):
        return (
            path
            for path in self.root.iterdir()
            if re.fullmatch(r"zrd-[a-f0-9]{32}\.(?:part|mp3)", path.name)
            and not path.is_symlink()
            and path.is_file()
        )

    def cleanup(self, *, startup: bool = False) -> int:
        """Purge abandoned leases only. A live lease can outlast the TTL."""
        expired = time.time() - self.ttl_seconds
        removed = 0
        with self._exclusive():
            for path in self._files():
                if not startup and path.stat().st_mtime > expired:
                    continue
                with path.open("rb") as media:
                    try:
                        fcntl.flock(media, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        continue
                    path.unlink()
                    removed += 1
        return removed

    @contextmanager
    def store(
        self, chunks: Iterable[bytes], *, limit: int, expected_sha256: str | None = None
    ) -> Iterator[CachedAudio]:
        """Stream a single file, exposing the local path only after integrity checks."""
        self.cleanup()
        path = self.root / f"zrd-{uuid.uuid4().hex}.part"
        size = 0
        digest = hashlib.sha256()
        with self._exclusive():
            media = open(path, "xb", opener=lambda name, flags: os.open(name, flags, 0o600))
            fcntl.flock(media, fcntl.LOCK_EX)
        with media:
            try:
                for chunk in chunks:
                    if not chunk:
                        continue
                    size += len(chunk)
                    if size > limit:
                        raise AudioError("too_large")
                    with self._exclusive():
                        used = sum(p.stat().st_size for p in self._files())
                        if used + len(chunk) > self.max_bytes:
                            raise AudioError("cache_full")
                        media.write(chunk)
                        media.flush()
                    digest.update(chunk)
                if not size:
                    raise AudioError("invalid_format")
                if expected_sha256 is not None and not hmac.compare_digest(
                    digest.hexdigest(), expected_sha256
                ):
                    raise AudioError("checksum_mismatch")
                with self._exclusive():
                    path = path.rename(path.with_suffix(".mp3"))
                yield CachedAudio(path, size, digest.hexdigest())
            finally:
                with self._exclusive():
                    path.unlink(missing_ok=True)
