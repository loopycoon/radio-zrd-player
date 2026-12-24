"""Disposable integration harness. Private Docker network, a local CC0 MP3, no bot."""

from array import array
from contextlib import closing
import hashlib
import math
import os
from pathlib import Path
import re
import subprocess
from threading import Thread
import time
from urllib.parse import parse_qs

from alembic import command
from alembic.config import Config
import httpx
from sqlalchemy import create_engine, text

from services.api.settings import bootstrap
from services.radio import live
from services.worker.audio import mpeg_frames
from services.worker.audio_cache import CachedAudio
from tests.test_live import BOT, CC0, CHAT, insert


def clip(start, seconds):
    """Keep the original MP3 frames. Only take an excerpt, never synthesize an input."""
    path = Path("/tmp/excerpt.mp3")
    try:
        subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", str(start), "-f", "mp3",
                        "-protocol_whitelist", "file", "-i", "/input.mp3", "-t", str(seconds),
                        "-map", "0:a:0", "-map_metadata", "-1", "-c:a", "copy", "-y", path],
                       check=True, timeout=15)
        data = path.read_bytes()
        item = CachedAudio(path, len(data), hashlib.sha256(data).hexdigest())
        frames = mpeg_frames(item, {"sample_rates_hz": [44100, 48000], "channels": 2,
                                    "bitrate_kbps": 320})
        samples, channels = live._decode(path, frames.sample_rate, 320)
        assert channels == 2
        return data, samples / frames.sample_rate
    finally:
        path.unlink(missing_ok=True)


def storage(clips):
    def handle(request):
        if request.method == "POST" and request.url.path.endswith("/getFile"):
            version, = parse_qs(request.read().decode())["file_id"]
            return httpx.Response(200, json={"ok": True, "result": {
                "file_path": f"music/{version}.mp3", "file_size": len(clips[version][0]),
                "file_unique_id": "id-" + version,
            }})
        if request.method == "GET":
            version = Path(request.url.path).stem
            return httpx.Response(200, content=clips[version][0])
        raise AssertionError("Unexpected operation")
    return live.StationStorage(f"{BOT}:" + "x" * 24, CHAT, transport=httpx.MockTransport(handle))


def pcm(data):
    audio = subprocess.run(["ffmpeg", "-v", "error", "-f", "mp3", "-i", "pipe:0",
                            "-map", "0:a:0", "-ac", "1", "-ar", "1000", "-f", "s16le", "pipe:1"],
                           input=data, capture_output=True, timeout=15, check=True)
    return array("h", audio.stdout)


def correlation(source, heard, boundary_ms):
    # Compare audible content independently of ICY. Allow decoder delay and join offset.
    fragment = source[2400:5000:10]
    energy = sum(x*x for x in fragment)
    assert energy > 0
    best = 0
    for offset in range(boundary_ms - 2000, boundary_ms + 900):
        sample = heard[2400+offset:5000+offset:10]
        if len(sample) != len(fragment):
            continue
        cross = sum(a*b for a, b in zip(fragment, sample))
        best = max(best, cross / math.sqrt(energy * max(1, sum(b*b for b in sample))))
    return best


def capture():
    """One listener, no reconnect. Inspect all full frames across the change of artist."""
    stream, changes = bytearray(), {}
    with closing(live.HTTPConnection("icecast", 8000, timeout=4)) as client:
        client.request("GET", live.MOUNT, headers={"Icy-MetaData": "1"})
        with client.getresponse() as response:
            assert response.status == 200 and response.getheader("icy-metaint") == "3840"
            for block in range(400):
                packet = response.read(3840)
                assert len(packet) == 3840, "stream closed early"
                stream.extend(packet)
                length = response.read(1)[0] * 16
                metadata = response.read(length)
                match = re.search(rb"StreamTitle='([12]-music-[12]-[0-9a-f]{32})';", metadata)
                if match:
                    changes.setdefault(match[1].decode(), block * 96)
                if len(changes) == 2 and block * 96 > list(changes.values())[1] + 6500:
                    break
    assert len(changes) == 2, "missing transition"
    first = stream.find(b"\xff\xfb\xe4")
    assert 0 <= first < 960
    end = first + ((len(stream) - first) // 960) * 960
    for i in range(first, end, 960):
        assert stream[i:i+3] == b"\xff\xfb\xe4" and stream[i+3] >> 6 != 3
    print("connection_count=1 full_frames=", (end-first)//960, "boundary_ms=", list(changes.values())[1])
    return changes, pcm(stream[first:end])


def main():
    assert os.environ["ZRD_TEST_DSN"] == "postgresql+psycopg://zrd:local-disposable@db/zrd_lab"
    data = Path("/input.mp3").read_bytes()
    assert len(data) == 20_000_000 and hashlib.sha256(data).hexdigest() == CC0
    clips = {"music-1": clip(35, 21), "music-2": clip(150, 16)}
    assert clips["music-1"][0] != clips["music-2"][0]
    engine = create_engine(os.environ["ZRD_TEST_DSN"])
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        bootstrap(db, 1000000001)
    with storage(clips) as source:
        worker = Thread(target=live.serve, args=(engine, source), daemon=True)
        worker.start()
        time.sleep(8)
        assert worker.is_alive()
        with closing(live.HTTPConnection("icecast", 8000, timeout=4)) as client:
            client.request("GET", live.MOUNT)
            assert client.getresponse().status == 404
        with engine.begin() as db:
            assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 0
            for n, (version, (excerpt, seconds)) in enumerate(clips.items(), 1):
                insert(db, version)
                db.execute(text("""
                    UPDATE live_uploads SET artist=:artist,duration_seconds=:duration
                    WHERE track_version_id=:version
                """), dict(artist=f"CC0 fixture {n}", duration=seconds, version=version))
                db.execute(text("""
                    UPDATE track_versions SET telegram_file_id=:version,telegram_file_unique_id=:uid,
                        size_bytes=:size,sha256=:sha WHERE track_version_id=:version
                """), dict(version=version, uid="id-"+version, size=len(excerpt),
                           sha=hashlib.sha256(excerpt).hexdigest()))
        print("empty=404 sessions=0 approved_fixture=cc0 bytes=20000000 excerpts=2")
        deadline = time.monotonic() + 50
        while time.monotonic() < deadline:
            with engine.connect() as db:
                row = db.execute(text("SELECT * FROM playback_sessions")).one_or_none()
            if row:
                break
            time.sleep(0.5)
        assert row and row.track_version_id == "music-1" and row.sequence == 1
        assert row.station_id == "main" and row.ends_at > row.created_at
        changes, heard = capture()
        with engine.connect() as db:
            history = db.execute(text("""
                SELECT p.playback_session_id,p.sequence,p.track_version_id,u.artist
                FROM playback_sessions p JOIN live_uploads u USING(track_version_id)
                WHERE p.station_id='main' ORDER BY sequence
            """)).all()
        assert [row.artist for row in history] == ["CC0 fixture 1", "CC0 fixture 2"]
        assert list(changes) == [
            f"{row.sequence}-{row.track_version_id}-{row.playback_session_id.hex}" for row in history
        ]
        scores = [correlation(pcm(clips[row.track_version_id][0]), heard, at)
                  for row, at in zip(history, changes.values())]
        print("audio_correlations=", [round(score, 3) for score in scores])
        assert min(scores) > 0.7
        print("radio=main icy=verified bitrate=320 samplerate=48000 sessions=2 artist_change=verified")


if __name__ == "__main__":
    main()
