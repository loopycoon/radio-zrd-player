"""Receive the staging operator's settings through stdin, never the process environment."""

import argparse
import json
import sys

from services.bot import ids, preflight, roundtrip

TOKEN = "TELEGRAM_BOT_TOKEN"
BOT = {TOKEN, "TELEGRAM_BOT_USERNAME", "TELEGRAM_STORAGE_CHAT_ID", "TELEGRAM_GROUP_CHAT_ID"}
FIELDS = {
    "ids-public": {TOKEN, "link"},
    "preflight": BOT | {"PUBLIC_BASE_URL"},
    "roundtrip-test-channel": BOT,
}


def run(action: str, stream) -> int:
    try:
        raw = stream.read(4097)
        if len(raw) > 4096:
            raise ValueError
        settings = json.loads(raw)
        if not isinstance(settings, dict) or settings.keys() != FIELDS[action]:
            raise ValueError
        if not all(isinstance(value, str) and value for value in settings.values()):
            raise ValueError
    except (KeyError, OSError, ValueError, RecursionError):
        print('{"error":"invalid_configuration"}')
        return 1
    if action == "ids-public":
        return ids.show_ids(settings["link"], public_token=settings[TOKEN])
    if action == "preflight":
        return preflight.main(settings=settings)
    if action == "roundtrip-test-channel":
        return roundtrip.main(
            ["--send-to-test-channel", "--delete-test-message"], settings=settings,
        )
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("action", choices=list(FIELDS))
    raise SystemExit(run(parser.parse_args().action, sys.stdin.buffer))
