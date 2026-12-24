"""Compile a read-only GAR lookup module. No file names or source text from requests."""
import base64
import hashlib
import lzma

SHA256 = "ec31edca51e039741a8b34a7f92a67e4462787c92d95984f6ad954b1abbe1221"
SIZE = 10_375_407


def compile_snapshot(path):
    if path.resolve()!=path or not path.is_file() or path.stat().st_size!=SIZE:
        raise ValueError("Expected the reviewed settlement CSV")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest()!=SHA256:
        raise ValueError("GAR checksum mismatch")
    # The server module returns the verified bytes to the CSV validator and
    # directory. Only fixed Base64 constants, never generated executable SQL.
    payload = base64.b64encode(lzma.compress(data, preset=5))
    return b'''"""Generated from GAR, FNS Russia, 2026-12-08. Read-only application data."""
import base64
import lzma


def snapshot():
    return lzma.decompress(base64.b64decode(DATA, validate=True),memlimit=48*1024*1024)


DATA = b"''' + payload + b'"\n'
