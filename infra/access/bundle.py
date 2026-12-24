"""Verify an untrusted app ZIP as inert data. No archive module is run on the host."""

import hashlib
import io
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import zipfile


LIMIT = 8 * 1024 * 1024
MAX_FILES = 1024
ALLOWED = re.compile(
    r"services/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_-]+\.py"
    r"|migrations/(?:versions|extensions)/[A-Za-z0-9_-]+\.py"
    r"|apps/web/dist/(?:index\.html|assets/[A-Za-z0-9_-]+\.(?:css|js))"
)


def _require(ok):
    if not ok:
        raise ValueError("invalid application bundle")


def _contents(data):
    # Bound central directory allocation before zipfile constructs its ZipInfo list.
    # Single disk, ordinary ZIP, no comment. ZIP64 is unnecessary at this size.
    _require(type(data) is bytes and 22 <= len(data) <= LIMIT)
    sig, disk, first, count, total, size, offset, comment = struct.unpack_from(
        "<4s4H2LH", data, len(data) - 22
    )
    _require(sig == b"PK\x05\x06" and disk == first == comment == 0
             and 3 <= count == total <= MAX_FILES and offset + size == len(data) - 22
             and size <= count * (46 + 255))
    result = {}
    seen = set()
    canonical = io.BytesIO()
    remaining = LIMIT
    with zipfile.ZipFile(io.BytesIO(data)) as archive, zipfile.ZipFile(canonical, "w") as clean:
        _require(len(archive.infolist()) == count)
        for item in archive.infolist():
            name = item.orig_filename
            _require(0 < len(name) <= 255 and name.count("/") < 16
                     and ALLOWED.fullmatch(name) and name.lower() not in seen
                     and item.create_system == 3 and not item.flag_bits
                     and item.external_attr == (stat.S_IFREG | 0o644) << 16
                     and item.compress_type == zipfile.ZIP_STORED
                     and 0 <= item.file_size == item.compress_size <= remaining)
            seen.add(name.lower())
            remaining -= item.file_size
            result[name] = archive.read(item)
            # Reproduce the client's fixed format, including both headers, CRC
            # and offsets. Reject hidden bytes, extra fields or ambiguous headers.
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            clean.writestr(entry, result[name])
    _require(canonical.getvalue() == data and result.get("services/api/__main__.py")
             and result.get("apps/web/dist/index.html")
             and any(body for name, body in result.items() if name.endswith(".js")))
    return result


def unpack(data: bytes, destination: Path) -> None:
    """Write only into an empty, private staging directory supplied by the manager."""
    meta = destination.lstat()
    _require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == os.geteuid()
             and stat.S_IMODE(meta.st_mode) == 0o700 and not any(destination.iterdir()))
    try:
        files = _contents(data)
    except (zipfile.BadZipFile, NotImplementedError, ValueError, EOFError, struct.error):
        raise ValueError("invalid application bundle") from None
    # All validation finishes before the first write. The parent stays root-private.
    for name, body in files.items():
        target = destination / name
        folder = destination
        for part in name.split("/")[:-1]:
            folder = folder / part
            folder.mkdir(mode=0o700, exist_ok=True)
            folder.chmod(0o755)
        with target.open("xb") as output:
            output.write(body)
            os.fchmod(output.fileno(), 0o644)
    destination.chmod(0o755)


def receive(digest: str, destination: Path) -> None:
    """Read as zrd-deploy. Check and unpack exactly those bytes, never reopen the upload."""
    _require(isinstance(digest, str) and re.fullmatch("[0-9a-f]{64}", digest))
    _require(os.geteuid() == 0 and destination.is_absolute() and ".." not in destination.parts)
    for folder in destination.parents:
        meta = folder.lstat()
        _require(stat.S_ISDIR(meta.st_mode) and meta.st_uid == 0 and not meta.st_mode & 0o022)
    data = subprocess.run(
        ["/usr/sbin/runuser", "-u", "zrd-deploy", "--", "/usr/bin/head", "-c",
         str(LIMIT + 1), "/home/zrd-deploy/radio-zrd/incoming.zip." + digest],
        cwd="/", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"},
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=15, check=True,
    ).stdout
    _require(len(data) <= LIMIT and hashlib.sha256(data).hexdigest() == digest)
    unpack(data, destination)
