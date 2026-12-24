"""Local checks only. Does not contact GitHub, the VPS, Telegram or the database."""
import argparse
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
CITY = ROOT / ".tmp/gar-20261208/unique.csv"
CITY_HASH = "ec31edca51e039741a8b34a7f92a67e4462787c92d95984f6ad954b1abbe1221"


def checked(*args):
    return subprocess.run(args, cwd=ROOT, check=True, capture_output=True, timeout=120).stdout


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--package", action="store_true",
                     help="Check a clean checkout, build the frontend and prepare a local ZIP. Requires npm ci first.")
    args = cli.parse_args()
    if sys.version_info < (3, 12):
        raise SystemExit("Use Python 3.12 or newer.")
    if not (ROOT / ".git").exists():
        raise SystemExit("Unpack the entire kit and run TEAM-INIT.py from its top folder, or use your team clone.")
    try:
        if Path(checked("git", "rev-parse", "--show-toplevel").decode().strip()).resolve() != ROOT:
            raise SystemExit("Unexpected repository root.")
        print("Local revision:", checked("git", "rev-parse", "--short", "HEAD").decode().strip())
        for task in ("audit-source.py", "check-owner-release.py"):
            print(checked(sys.executable, "-IB", "scripts/" + task).decode().strip())
        dirty = bool(checked("git", "status", "--porcelain", "--untracked-files=all"))
    except (OSError, subprocess.SubprocessError):
        raise SystemExit("Local Git/source checks failed. Run git status and python -IB scripts/audit-source.py.") from None
    print("Working tree:", "modified" if dirty else "clean")
    for tool in ("docker", "node", "npm", "ssh", "scp"):
        print(tool, "found" if shutil.which(tool) else "not found")
    catalog = (CITY.is_file() and CITY.resolve() == CITY and CITY.stat().st_size == 10_375_407
               and hashlib.sha256(CITY.read_bytes()).hexdigest() == CITY_HASH)
    print("Cities:", "verified" if catalog else "not ready for a live release; see TEAM.md")
    print("Local checks only. Server access, service ownership and live playback are NOT tested.")
    if not args.package:
        return
    if dirty or not catalog:
        raise SystemExit("Package not created. Use a clean checkout and the verified city data.")
    npm = shutil.which("npm.cmd" if sys.platform == "win32" else "npm")
    if not npm or not (ROOT / "apps/web/node_modules").is_dir():
        raise SystemExit("Install Node.js and run npm --prefix apps/web ci.")
    subprocess.run([npm, "--prefix", "apps/web", "run", "build"], check=True, cwd=ROOT)
    if checked("git", "status", "--porcelain", "--untracked-files=all"):
        raise SystemExit("Uncommitted changes after the build.")
    digest = checked(sys.executable, "-IB", "scripts/app-bundle.py", "deploy", "--with-cities").decode().strip()
    if len(digest) != 64 or any(c not in "0123456789abcdef" for c in digest):
        raise SystemExit("Unexpected package ID.")
    artifact = ROOT / ".tmp" / ("incoming.zip." + digest)
    if artifact.resolve() != artifact or hashlib.sha256(artifact.read_bytes()).hexdigest() != digest:
        raise SystemExit("Unexpected package contents.")
    print("LOCAL PACKAGE ONLY. SHA-256:", digest)


if __name__ == "__main__":
    main()
