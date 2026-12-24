"""Verify the bounded browser lab on loopback. No external ports required."""

import json
import os
import subprocess
import sys
import time
from contextlib import closing
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from tests.broadcast import snapshot
from tests.test_radio import decode, frequency, live_frames


def get(path, port=8080):
    with closing(HTTPConnection("127.0.0.1", port, timeout=2)) as http:
        http.request("GET", path)
        with http.getresponse() as reply:
            assert reply.status == 200
            if port == 8000:
                return frequency(decode(live_frames(reply.read(16000))[0])[4800:-4800])
            assert reply.headers["Cache-Control"] == "no-store"
            return json.loads(reply.read())


def test_offline_never_leaves_a_live_marker():
    stall = SimpleNamespace(state="live", airings=[SimpleNamespace(sent=time.monotonic() - 12)])
    assert snapshot(stall, True)["state"] == "unavailable"
    assert snapshot(stall, False)["version_id"] is None


@pytest.mark.parametrize("expire", [True, False])
def test_browser_sources(tmp_path, expire):
    env = dict(os.environ, ZRD_BROADCAST_SECONDS="12", TMPDIR=str(tmp_path))
    with subprocess.Popen(
        [sys.executable, "-m", "tests.broadcast"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            for _ in range(100):
                assert process.poll() is None
                try:
                    first = get("/on-air")
                    if all(row["state"] == "live" for row in first.values()):
                        break
                except ConnectionRefusedError:
                    pass
                time.sleep(0.05)
            else:
                pytest.fail("No live synthetic source")
            assert set(first) == {"test-a", "test-b"}
            assert get("/health") == first
            if expire:
                for station, tone in (("test-a", 440), ("test-b", 880)):
                    assert first[station]["version_id"] == f"tone-{tone}"
                    assert first[station]["sequence"] == 1
                    assert abs(get(f"/{station}.mp3", 8000) - tone) < 6
                for _ in range(100):
                    second = get("/on-air")
                    if all(row["sequence"] == 2 for row in second.values()):
                        break
                    time.sleep(0.1)
                else:
                    pytest.fail("No second airing")
                time.sleep(0.25)
                for station, tone in (("test-a", 880), ("test-b", 440)):
                    assert second[station]["version_id"] == f"tone-{tone}"
                    assert first[station]["airing_id"] != second[station]["airing_id"]
                    assert abs(get(f"/{station}.mp3", 8000) - tone) < 6
            else:
                process.terminate()
            out, errors = process.communicate(timeout=6)
            assert process.returncode == 0
            assert not out and not errors
            assert not list(tmp_path.iterdir())
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    process.kill()
