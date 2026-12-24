"""Seal one exact scheduler update against a previously checked local application package."""
from hashlib import sha256
from pathlib import Path
import re
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def command(digest):
    if not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("invalid SHA-256")
    # A failed hash check must fail loudly. Always execute the exact bytes that were checked.
    return ("/usr/sbin/runuser -u zrd-deploy -- /usr/bin/head -c 32769 /home/zrd-deploy/radio-zrd/ZRD2"
            " | /usr/bin/python3 -IBc 'import sys,hashlib;verified=sys.stdin.buffer.read(32769);"
            f'hashlib.sha256(verified).hexdigest()=="{digest}" or sys.exit("blocked=hash");'
            "exec(verified)'")


def seal(pin):
    if not re.fullmatch("[0-9a-f]{64}", pin):
        raise ValueError("invalid package")
    path = ROOT / ".tmp" / ("incoming.zip." + pin)
    if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != pin:
        raise ValueError("unknown package")
    with zipfile.ZipFile(path) as package:
        for name in ("services/radio/live.py", "services/radio/handoff.py",
                     "services/api/publication_read.py", "migrations/extensions/0024_readers.py"):
            if package.read(name) != (ROOT / name).read_bytes().replace(b"\r\n", b"\n"):
                raise ValueError("unexpected contents")
        if package.testzip():
            raise ValueError("corrupt package")
    source = (ROOT / "infra/reader_install.py").read_bytes().replace(b"\r\n", b"\n")
    if source.count(b"REPLACE_WITH_RELEASE_SHA256") != 1:
        raise ValueError("invalid template")
    source = source.replace(b"REPLACE_WITH_RELEASE_SHA256", pin.encode())
    if len(source)>32768:
        raise ValueError("oversized installer")
    compile(source, "install.py", "exec")
    digest = sha256(source).hexdigest()
    target = ROOT / ".tmp/ZRD2"
    if not target.exists():
        with target.open("xb") as output:
            output.write(source)
    if (target.resolve() != target or not target.is_file() or target.stat().st_nlink != 1
            or sha256(target.read_bytes()).hexdigest() != digest):
        raise ValueError("existing installer does not match")
    print("application=" + pin)
    print("installer=" + digest)
    print(command(digest))


if __name__ == "__main__":
    seal(sys.argv[1])
