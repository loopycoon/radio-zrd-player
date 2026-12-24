"""Explicit external experiment on a generated signal. No external files accepted."""

import os
import sys
import tempfile
from pathlib import Path

from .acoustid import AcoustID, UserKey
from .audio import inspect_upload
from .synthetic import write_mp3


def main():
    if sys.argv[1:] != ["--consented-noncommercial-lookup"]:
        raise SystemExit("External test disabled")
    app_key = os.getenv("ACOUSTID_APP_KEY")
    personal = os.getenv("ACOUSTID_TEST_USER_KEY")
    if not app_key:
        raise SystemExit("Application key missing")
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "signal.mp3"
        write_mp3(path)
        # This is an isolated fixture, never a service configuration source.
        import json
        limits = json.loads(Path("config/defaults.json").read_text())["uploads"]
        with inspect_upload([path.read_bytes()], limits) as audio:
            result = AcoustID(app_key, permitted=True).lookup(
                "test", audio.fingerprint, round(audio.duration_seconds),
                UserKey("test", personal) if personal else None,
            )
    print("Synthetic lookup:", result)
    if result not in ("no_match", "match_review"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
