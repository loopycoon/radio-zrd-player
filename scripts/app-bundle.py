"""Build the small, canonical application ZIP understood by the VPS upload gate."""

import hashlib
import io
import re
import runpy
import stat
import subprocess
import sys
import time
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCAN = ROOT / "scripts/audit-source.py"
MAX_SIZE = 8 * 1024 * 1024
GLOBS = ("services/**/*.py", "migrations/versions/*.py", "migrations/extensions/*.py",
         "apps/web/dist/index.html", "apps/web/dist/assets/*.js", "apps/web/dist/assets/*.css")
ALLOWED = re.compile(
    r"(?:services/(?:[\w-]+/)*[\w-]+\.py|migrations/(?:versions|extensions)/[\w-]+\.py|"
    r"apps/web/dist/(?:index\.html|assets/[\w-]+\.(?:css|js)))", re.ASCII)
PRIVATE = re.compile(r"(?i)(?:^|/)(?:secrets?|private|credentials?|env|id_rsa|id_ed25519)[./]")
SIGNS = [*runpy.run_path(str(SCAN))["SIGNS"],
         re.compile(rb"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]{8,}"),
         re.compile(rb"(?i)(?:bot_token|api_key|password)['\"]?\s*[:=]\s*['\"][\w./+=:-]{12,}['\"]")]


def bundle(*, migrate=False, confirm_menu=False, with_cities=False):
    files = sorted(path.relative_to(ROOT).as_posix()
                   for pattern in GLOBS for path in ROOT.glob(pattern))
    snapshot = "services/api/gar_20261208.py"
    if snapshot in files:
        raise ValueError("Generated city module must never reside in the source tree")
    if with_cities:
        if migrate or confirm_menu:
            raise ValueError("The city directory is only available for an application release")
        files.append(snapshot)
        files.sort()
    if len(files) > 1024 or len(set(s.lower() for s in files)) != len(files):
        raise ValueError("Invalid bundle file count or name collision")
    if migrate and not any(s.startswith("migrations/extensions/") for s in files):
        raise ValueError("No extension migrations to apply")
    output = io.BytesIO()
    required = {"services/api/__main__.py", "apps/web/dist/index.html"}
    if confirm_menu:
        if migrate:
            raise ValueError("Cannot confirm a menu during migration")
        required.add("services/api/rollout.py")
    script = False
    with zipfile.ZipFile(output, "w", allowZip64=False) as archive:
        for name in files:
            path = ROOT / name
            if not ALLOWED.fullmatch(name) or PRIVATE.search(name) or len(name) > 255:
                raise ValueError("Disallowed file name")
            if name == snapshot:
                seed = runpy.run_path(str(ROOT / "scripts/gar-seed.py"))["compile_snapshot"]
                data = seed(ROOT / ".tmp/gar-20261208/unique.csv")
            else:
                if (name.count("/") >= 16 or path.resolve(strict=True) != path
                        or not path.is_file() or path.stat().st_nlink != 1):
                    raise ValueError("Disallowed file or link")
                with path.open("rb") as src:
                    data = src.read(MAX_SIZE + 1)
            if len(data) > MAX_SIZE or b"\0" in data or any(p.search(data) for p in SIGNS):
                raise ValueError("Review possible secrets, binary or oversized files")
            if name.endswith(".py"):
                data = data.replace(b"\r\n", b"\n")
                if confirm_menu and name == "services/api/rollout.py":
                    marker = b"\nMENU_REQUEST = 0\n"
                    if data.count(marker) != 1:
                        raise ValueError("Unexpected request marker")
                    data = data.replace(marker, f"\nMENU_REQUEST = {int(time.time())}\n".encode())
                compile(data, name, "exec")
            if data:
                required.discard(name)
                script |= name.endswith(".js")
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | 0o644) << 16
            entry.compress_type = zipfile.ZIP_STORED
            archive.writestr(entry, data)
            if output.tell() > MAX_SIZE:
                raise ValueError("Bundle too large")
    if required or not script or output.tell() > MAX_SIZE:
        raise ValueError("Incomplete or oversized bundle")
    return output.getvalue()


def main():
    if sys.argv[1:] not in (["deploy"], ["migrate"], ["deploy", "--confirm-menu"], ["deploy", "--with-cities"]):
        raise SystemExit("Expected deploy or migrate")
    # Inspect the current index only. The bundle check also covers untracked files and dist.
    result = subprocess.run([sys.executable, "-I", "-B", str(SCAN)], cwd=ROOT, timeout=60,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    if result.returncode:
        raise SystemExit("Index check failed. Run scripts/audit-source.py locally.")
    # Plain "deploy" produces the same digest as radio.ps1 when the directory
    # was prepared. radio.ps1 additionally requires it, so a missing file cannot
    # silently remove city suggestions during subsequent production releases.
    include = "--with-cities" in sys.argv or (
        sys.argv[1:]==["deploy"] and (ROOT / ".tmp/gar-20261208/unique.csv").is_file())
    data = bundle(migrate=sys.argv[1] == "migrate", confirm_menu="--confirm-menu" in sys.argv,
                  with_cities=include)
    digest = hashlib.sha256(data).hexdigest()
    directory = ROOT / ".tmp"
    directory.mkdir(exist_ok=True)
    if directory.resolve() != directory:
        raise SystemExit("Unsafe local staging directory")
    path = directory / ("incoming.zip." + digest)
    try:
        with path.open("xb") as target:
            target.write(data)
    except FileExistsError:
        if (path.resolve() != path or not path.is_file() or path.stat().st_nlink != 1
                or path.stat().st_size != len(data) or path.read_bytes() != data):
            raise SystemExit("Existing local bundle mismatch")
    print(digest)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, SyntaxError, RuntimeError, subprocess.SubprocessError):
        raise SystemExit("Bundle rejected. Check files, migration scope and secrets.") from None
