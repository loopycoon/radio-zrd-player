"""Check the operator guide and optionally verify the exact ZIP, including the built web app."""

import argparse
import hashlib
import json
import re
import runpy
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def check_guide(text):
    values = re.findall(r"\bh=([0-9a-f]{64});", text)
    require(len(values) == 1, "Expected one installer checksum")
    digest = values[0]
    tag = "check-" + digest[:12]
    require(set(re.findall(r"\bcheck-[a-f0-9]{12}\b", text)) == {tag}, "Release reference mismatch")
    install = re.findall(r"^/bin/bash -c .*?$", text, re.M)
    require(len(install) == 1, "One administrator command required")
    steps = ["set -euo pipefail", "umask 077", "h=" + digest, 'r=check-' + "$" + "{h:0:12}",
             "/usr/bin/mkdir -m 700", "runuser -u zrd-deploy", "source.zip",
             "/usr/bin/sha256sum -c -", "zipfile -e source.zip app", 'closed-policy.py" --resume --main-group-only']
    positions = [install[0].find(piece) for piece in steps]
    require(min(positions) >= 0 and positions == sorted(positions), "Verify before install and grant")
    require("--initial" not in install[0], "No interactive tokens during installation")
    launcher = (ROOT / "scripts/start-owner.ps1").read_text(encoding="utf-8")
    require("$release = '" + tag + "'" in launcher and
            "/usr/bin/python3 -I -B /opt/radio-zrd/$release/app/infra/telegram-setup.py --initial" in launcher
            and "sudo -n -- $entry" in launcher, "Mismatch in SSH entry point")
    helper = (ROOT / "infra/stage-test-audio.py").read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(helper).hexdigest() in launcher, "Wrong test audio helper checksum")
    require('start-owner.ps1' in text and 'wizard_grant=active' in text, "Missing owner instructions")
    settings = json.loads((ROOT / "config/defaults.json").read_text(encoding="utf-8"))["membership"]
    require(settings["invite_urls"] == ["", ""], "Do not commit community invite URLs")
    ids = settings["chat_ids"]
    require(len(set(ids)) == 2 and text.index(str(ids[0])) < text.index(str(ids[1])),
            "Review community order in the operator guide")
    return digest


def compare_zip(path, digest):
    require(hashlib.sha256(path.read_bytes()).hexdigest() == digest, "Archive SHA-256 mismatch")
    patterns = runpy.run_path(str(ROOT / "infra/package-release.py"))["PATTERNS"]
    expected = {file.relative_to(ROOT).as_posix() for glob in patterns for file in ROOT.glob(glob)
                if file.name != "live_lab.py"}
    required = {"services/bot/membership.py", "services/api/membership.py", "infra/telegram-setup.py",
                "infra/connect-telegram.py", "infra/grant-wizard.py", "infra/closed-launch.py",
                "infra/telegram-relay.yaml", "services/bot/telegram_transport.py",
                "services/bot/xray_relay.py", "services/bot/route_check.py", "config/defaults.json", "migrations/versions/0005_membership.py",
                "apps/web/dist/index.html", "infra/closed-policy.py", "infra/live/main.liq",
                "infra/live/compose.yaml", "services/radio/live.py"}
    with zipfile.ZipFile(path) as package:
        names = package.namelist()
        binding = "infra/closed-binding.json"
        require(binding in names and package.read(binding) ==
                (ROOT/".tmp/closed-binding.json").read_bytes(), "Check private operator binding")
        names.remove(binding)
        require(len(names) == len(expected) and set(names) == expected and required <= expected,
                "Check archive paths and rebuild the web app")
        for name in sorted(expected):
            source = ROOT / name
            require(source.resolve().is_relative_to(ROOT) and not source.is_symlink(), "Unsafe path")
            data = source.read_bytes()
            if source.suffix in (".sh", ".py", ".service", ".timer"):
                data = data.replace(b"\r\n", b"\n")
            require(package.read(name) == data, "Archive is stale: " + name)
        print(f"Verified {len(names)} files and SHA-256 {digest}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    checksum = check_guide((ROOT / "OWNER_ACTIONS.md").read_text(encoding="utf-8"))
    print("Owner guide references check-" + checksum[:12])
    if args.archive:
        compare_zip(args.archive, checksum)


if __name__ == "__main__":
    main()
