"""Local, offline handoff acceptance only. Requires the existing CC0 boundary file."""
from contextlib import closing
from hashlib import sha256
import os
from pathlib import Path
import re
import sys
import time

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from services.api.settings import bootstrap
from services.radio import live
from tests.live_lab import clip, correlation, pcm, storage
from tests.test_live import CC0, insert


def config(db, *, extensions=False):
    cfg = Config("alembic.ini")
    if extensions:
        cfg.set_main_option("version_locations", "migrations/extensions")
        cfg.set_main_option("path_separator", "os")
    cfg.attributes["connection"] = db
    return cfg


def initialize(engine, clips):
    with engine.begin() as db:
        assert not db.scalar(text("SELECT to_regclass('playback_sessions')"))
        command.upgrade(config(db), "0008")
        bootstrap(db, 1000000001)
        db.execute(text("CREATE SCHEMA zrd_extensions; CREATE ROLE zrd_runtime NOLOGIN"))
        db.execute(text("SET LOCAL search_path=zrd_extensions"))
        command.upgrade(config(db, extensions=True), "readers24")
        db.execute(text("SET LOCAL search_path=public"))
        for version, (excerpt, seconds) in clips.items():
            insert(db, version)
            db.execute(text("""
                UPDATE live_uploads SET duration_seconds=:duration WHERE track_version_id=:version
            """), {"duration": seconds, "version": version})
            db.execute(text("""
                UPDATE track_versions SET telegram_file_id=:version,telegram_file_unique_id=:uid,
                       size_bytes=:size,sha256=:sha WHERE track_version_id=:version
            """), dict(version=version, uid="id-" + version, size=len(excerpt),
                       sha=sha256(excerpt).hexdigest()))


def observe(engine, clips):
    """A single listener must receive the same authorized audio all the way through takeover."""
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        with engine.connect() as db:
            if db.scalar(text("SELECT count(*) FROM playback_sessions")):
                break
        time.sleep(.25)
    heard, marks = bytearray(), {}
    with closing(live.HTTPConnection("icecast", 8000, timeout=6)) as client:
        client.request("GET", live.MOUNT, headers={"Icy-MetaData": "1"})
        with client.getresponse() as response:
            assert response.status == 200 and response.getheader("icy-metaint") == "3840"
            for index in range(2000):
                block = response.read(3840)
                assert len(block) == 3840
                heard.extend(block)
                meta = response.read(response.read(1)[0] * 16)
                tag = re.search(rb"StreamTitle='([123]-music-[123]-[0-9a-f]{32})';", meta)
                if tag:
                    marker = tag[1].decode("ascii")
                    if marker not in marks:
                        print("confirmed_marker=" + marker[:9], flush=True)
                    marks.setdefault(marker, index * 96)
                if len(marks) == 3 and index * 96 > list(marks.values())[-1] + 7500:
                    break
    with engine.connect() as db:
        rows = db.execute(text("""
            SELECT playback_session_id,sequence,track_version_id
            FROM playback_sessions WHERE station_id='main' ORDER BY sequence
        """)).all()
        assert list(marks) == [f"{row.sequence}-{row.track_version_id}-{row.playback_session_id.hex}"
                               for row in rows]
        assert [row.track_version_id for row in rows] == list(clips)
        assert db.scalar(text("""
            SELECT contract=1 AND ready_at > now()-interval '15 seconds'
            FROM zrd_extensions.publication_readers WHERE station_id='main'
        """))
    start = heard.find(b"\xff\xfb\xe4")
    assert 0 <= start < 960
    end = start + (len(heard)-start)//960 * 960
    for offset in range(start, end, 960):
        assert heard[offset:offset+3] == b"\xff\xfb\xe4" and heard[offset+3] >> 6 != 3
    decoded = pcm(heard[start:end])
    for index in (1, 2):
        score = correlation(pcm(clips[rows[index].track_version_id][0]), decoded, list(marks.values())[index])
        print(f"sequence={index+1} audio_correlation={score:.3f}", flush=True)
        assert score > .7
    print(f"single_connection=yes frames={(end-start)//960} bitrate=320 stereo=yes seq=1,2,3 lease=ok")


def main(mode):
    assert os.environ["ZRD_TEST_DSN"] == "postgresql+psycopg://zrd:local-disposable@db/zrd_lab"
    assert sha256(Path("/input.mp3").read_bytes()).hexdigest() == CC0
    engine = create_engine(os.environ["ZRD_TEST_DSN"])
    if mode == "verify":
        from services.radio import handoff
        handoff.verify(engine)
        print("reader=verify", flush=True)
        return
    if mode == "fence":
        from services.radio import handoff
        # Shorten the guard windows in this isolated 64s test only.
        handoff.MIN_REMAINING = 12
        handoff.FENCE_SECONDS = 22
        handoff.fence(engine, live.AIR)
        print("reader=fence", flush=True)
        return
    clips = {"music-1": clip(30, 45), "music-2": clip(160, 64), "music-3": clip(270, 22)}
    if mode == "observe":
        observe(engine, clips)
        return
    if mode == "old":
        with engine.connect() as db:
            initialize_db = not db.scalar(text("SELECT to_regclass('playback_sessions')"))
        if initialize_db:
            initialize(engine, clips)
    else:
        assert mode == "new"
    with storage(clips) as source:
        live.serve(engine, source)


if __name__ == "__main__":
    main(sys.argv[1])
