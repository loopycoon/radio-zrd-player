"""Restore the pinned city CSV from a local release's gar_20261208.py as inert bytes."""

import argparse
import base64
import hashlib
import lzma
import os
import tempfile
from pathlib import Path

WORK = Path(__file__).resolve().parents[2] / ".tmp" / "gar-20261208"
SIZE = 10_375_407
SHA256 = "ec31edca51e039741a8b34a7f92a67e4462787c92d95984f6ad954b1abbe1221"
MAX_MODULE = 8 * 1024 * 1024
PREFIX = b'''"""Generated from GAR, FNS Russia, 2026-12-08. Read-only application data."""
import base64
import lzma


def snapshot():
    return lzma.decompress(base64.b64decode(DATA, validate=True),memlimit=48*1024*1024)


DATA = b"'''
SUFFIX = b'"\n'


def decode(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_MODULE:
        raise ValueError("expected a regular local module of at most 8 MiB")
    with path.open("rb") as f:
        raw = f.read(MAX_MODULE + 1)
    if len(raw) > MAX_MODULE or not raw.startswith(PREFIX) or not raw.endswith(SUFFIX):
        raise ValueError("unexpected module format")
    stream = base64.b64decode(raw[len(PREFIX):-len(SUFFIX)], validate=True)
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_XZ, memlimit=48 * 1024 * 1024)
    data = decoder.decompress(stream, max_length=SIZE + 1)
    if not decoder.eof or decoder.unused_data or len(data) != SIZE:
        raise ValueError("invalid compressed data or CSV size")
    if hashlib.sha256(data).hexdigest() != SHA256:
        raise ValueError("CSV checksum mismatch")
    return data


def restore(path):
    data = decode(path)
    if WORK.resolve() != WORK:
        raise ValueError("linked output directory")
    WORK.mkdir(parents=True, exist_ok=True)
    dest = WORK / "unique.csv"
    # Link a complete file exclusively. Never replace an existing file, even on a race.
    out = tempfile.NamedTemporaryFile(dir=WORK, delete=False)
    tmp = Path(out.name)
    try:
        with out:
            out.write(data)
        try:
            os.link(tmp, dest)
        except FileExistsError:
            if dest.is_symlink() or not dest.is_file() or dest.stat().st_size != SIZE:
                raise ValueError("refusing to replace existing output") from None
            with dest.open("rb") as f:
                if f.read(SIZE + 1) != data:
                    raise ValueError("refusing to replace different CSV") from None
            return "already verified"
        return "restored"
    finally:
        tmp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("module", type=Path, help="local copy of the generated gar_20261208.py")
    args = parser.parse_args()
    try:
        status = restore(args.module)
    except (OSError, ValueError, lzma.LZMAError, RuntimeError) as exc:
        parser.error(str(exc))
    print(f"CSV {status}: .tmp/gar-20261208/unique.csv  SHA-256 {SHA256}")


if __name__ == "__main__":
    main()
