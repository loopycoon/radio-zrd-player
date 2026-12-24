"""Bounded Range reader for the 2026-12-08 FNS open-data snapshot."""

import hashlib
import io
import json
import os
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WORK = ROOT / ".tmp" / "gar-20261208"
URL = "https://fias.nalog.ru/opendata/7707329152-fias/data-08122026-structure-20191024.zip"
SIZE = 58_365_305_242
# Offsets are half-open. The short tail holds the archive's ZIP64 central directory.
RANGES = json.loads(Path(__file__).with_name("ranges.json").read_bytes())


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError("unexpected redirect from FNS")


def verify(data, start, stop, digest):
    if len(data) != stop - start or hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"unexpected GAR content for bytes {start}-{stop - 1}")
    return data


def read_range(start, stop, digest, cache, offline):
    if not (0 <= start < stop <= SIZE and stop - start <= 10_000_000):
        raise ValueError("invalid byte range")
    path = cache / ("index.bin" if stop == SIZE else f"chunk-{start}-{stop}.bin")
    if path.is_symlink():
        raise ValueError("unexpected symlink in cache")
    if path.exists() or offline:
        with path.open("rb") as handle:
            return verify(handle.read(stop - start + 1), start, stop, digest)

    request = urllib.request.Request(
        URL,
        headers={"Range": f"bytes={start}-{stop - 1}", "Accept-Encoding": "identity"},
    )
    with urllib.request.build_opener(NoRedirect()).open(request, timeout=60) as response:
        if (
            response.status != 206
            or response.headers.get("Content-Range") != f"bytes {start}-{stop - 1}/{SIZE}"
        ):
            raise ValueError("FNS did not return the requested slice")
        data = verify(response.read(stop - start + 1), start, stop, digest)

    cache.mkdir(exist_ok=True, parents=True)
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as file:
        file.write(data)
    os.replace(file.name, path)
    return data


class Snapshot(io.RawIOBase):
    """Serve ZipFile seeks from pinned slices only. Never request an unknown offset."""

    def __init__(self, *, offline=False, cache=None):
        super().__init__()
        self.offline = offline
        self.cache = cache or WORK / "cache"
        self.pos = 0
        self.start = -1
        self.chunk = b""

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=os.SEEK_SET):
        target = {os.SEEK_SET: 0, os.SEEK_CUR: self.pos, os.SEEK_END: SIZE}[whence] + offset
        if not 0 <= target <= SIZE:
            raise ValueError("outside archive")
        self.pos = target
        return target

    def read(self, size=-1):
        end = min(self.pos + size, SIZE) if size >= 0 else SIZE
        if self.pos == end:
            return b""
        if not (self.start <= self.pos and end <= self.start + len(self.chunk)):
            for lo, hi, digest in reversed(RANGES):
                if lo <= self.pos and end <= hi:
                    self.chunk = read_range(lo, hi, digest, self.cache, self.offline)
                    self.start = lo
                    break
            else:
                raise ValueError("ZIP read outside pinned slices")
        data = self.chunk[self.pos - self.start : end - self.start]
        self.pos = end
        return data
