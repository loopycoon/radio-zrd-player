"""Build a narrow, deterministic source archive. No Git metadata, media or credentials."""

import hashlib
from pathlib import Path
import zipfile

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / ".tmp"
PATTERNS = [
    "services/**/*.py", "migrations/**/*.py", "tests/*.py", "config/defaults.json",
    "pyproject.toml", "alembic.ini", "apps/web/dist/index.html", "apps/web/dist/assets/*.js",
    "apps/web/dist/assets/*.css", "infra/secrets.py", "infra/requirements.lock.txt",
    "infra/ops/vps-preflight.sh", "infra/ops/reload-radio-zrd.sh",
    "infra/ops/radio-zrd.staging.conf", "infra/stage.sh", "infra/staging.yaml",
    "infra/Dockerfile", "apps/web/src/*.tsx", "apps/web/src/*.ts", "apps/web/src/*.css",
    "apps/web/index.html", "apps/web/*.json", "apps/web/tests/*.tsx", "apps/web/tests/*.ts",
    "infra/requirements.txt", ".dockerignore", "scripts/db-*.sh", "scripts/systemd/zrd-*",
    "infra/vps-probe.sh", "infra/install-runtime.sh", "infra/connect-telegram.py",
    "infra/test-connect-telegram.py", "infra/telegram-setup.py", "infra/stage-test-audio.py",
    "infra/telegram-relay.yaml", "infra/closed-launch.py", "infra/grant-wizard.py",
    "infra/closed-site.py", "infra/private-menu.py", "infra/live-activate.py",
    "infra/closed-policy.py", "infra/live/compose.yaml", "infra/live/main.liq",
]


def main():
    OUT.mkdir(exist_ok=True)
    paths = sorted({file for pattern in PATTERNS for file in ROOT.glob(pattern)
                    if file.name != "live_lab.py"})
    if not (ROOT / "apps/web/dist/index.html").is_file():
        raise SystemExit("Build the web client first")
    with zipfile.ZipFile(OUT / "p1.zip", "w") as archive:
        for path in paths:
            if path.is_symlink() or not path.resolve().is_relative_to(ROOT):
                raise ValueError("Invalid source")
            data = path.read_bytes()
            if path.suffix in (".sh", ".py", ".service", ".timer"):
                data = data.replace(b"\r\n", b"\n")
            info = zipfile.ZipInfo(path.relative_to(ROOT).as_posix())
            archive.writestr(info, data, compress_type=zipfile.ZIP_DEFLATED)
        binding = OUT / "closed-binding.json"
        if binding.exists():
            if binding.is_symlink() or binding.stat().st_size > 512:
                raise ValueError("Unsafe binding")
            data = binding.read_bytes()
            import json
            fields = json.loads(data)
            if set(fields) != {"owner", "admin", "bot", "invite_digest", "public_name"}:
                raise ValueError("Unexpected operator data")
            archive.writestr(zipfile.ZipInfo("infra/closed-binding.json"), data)
    print(hashlib.sha256((OUT / "p1.zip").read_bytes()).hexdigest())


if __name__ == "__main__":
    main()
