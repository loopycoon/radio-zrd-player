"""Scheduler invariants. No real Telegram access, sockets, secrets or tone fallback."""

import hashlib
import io
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import text

from services.bot.storage import MediaRef, StorageError
from services.radio import live

BOT = 123456
CHAT = -1000000000099
CC0 = "760d4dba26182a32d850797cc68a3ffddf628470080c6195bdd2cb26c150b6b9"


def insert(db, version="music-1", *, allowed=True, approved=True):
    values = {"version": version, "owner": db.scalar(text("SELECT id FROM users WHERE role='owner'")),
              "track": uuid4(), "chat": CHAT, "bot": BOT, "sha": CC0, "allowed": allowed,
              "status": "approved" if approved else "pending"}
    db.execute(text("INSERT INTO tracks(id,owner_id) VALUES (:track,:owner)"), values)
    db.execute(text("INSERT INTO feedback_versions(track_version_id,owner_id) VALUES (:version,:owner)"),
               values)
    db.execute(text("""
        INSERT INTO track_versions(track_version_id,track_id,owner_id,title,genre,style,
            version_no,status,approved_at,broadcast_allowed,telegram_message_id,
            telegram_file_id,telegram_file_unique_id,size_bytes,sha256,bot_id,chat_id)
        VALUES (:version,:track,:owner,'CC0','Test','Local',1,'finished',now(),:allowed,
                1,'file','unique',20000000,:sha,:bot,:chat)
    """), values)
    db.execute(text("""
        INSERT INTO live_uploads(request_id,owner_id,artist,title,genre,style,rights_music,rights_radio,
            status,reviewed_at,reviewer_id,duration_seconds,track_version_id,track_id)
        VALUES (gen_random_uuid(),:owner,'Local test','CC0','Test','Local',true,true,
                :status,clock_timestamp(),:owner,480,:version,:track)
    """), values)


def transport(data):
    def handle(request):
        if request.method == "POST" and request.url.path.endswith("/getFile"):
            return httpx.Response(200, json={"ok": True, "result": {
                "file_path": "music/demo.mp3", "file_size": len(data), "file_unique_id": "unique",
            }})
        if request.method == "GET" and request.url.path.endswith("/music/demo.mp3"):
            return httpx.Response(200, content=data)
        raise AssertionError("Unexpected operation")
    return live.StationStorage(f"{BOT}:" + "x" * 24, CHAT, transport=httpx.MockTransport(handle))


def test_no_eligible_tracks_no_audio_no_session(engine, monkeypatch):
    monkeypatch.setattr(live, "redis", Mock(return_value=False))
    with engine.begin() as db:
        assert live.select_track(db, BOT, CHAT)[0] is None
        insert(db, "pending", approved=False)
        insert(db, "forbidden", allowed=False)
        insert(db, "withdrawn")
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id='withdrawn'"))
        assert live.select_track(db, BOT, CHAT)[0] is None
        insert(db)
        assert live.select_track(db, BOT + 1, CHAT)[0] is None
        assert live.select_track(db, BOT, CHAT - 1)[0] is None
        assert live.select_track(db, BOT, CHAT)[0].version == "music-1"
        assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 0


def test_issue_is_not_a_playback_and_receipt_rechecked(engine, monkeypatch, tmp_path):
    monkeypatch.setattr(live, "redis", Mock(return_value=False))
    storage = SimpleNamespace(_bot_id=BOT, _chat_id=CHAT)
    station = live.Scheduler(engine, storage, None)
    with engine.begin() as db:
        insert(db)
        track, _ = station.pick(db)
    path = tmp_path / "verified.mp3"
    path.touch()
    station.ready = live.Item(track, path, float("inf"))
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET broadcast_allowed=false"))
    assert station.take() is None and not path.exists()
    with engine.begin() as db:
        db.execute(text("UPDATE track_versions SET broadcast_allowed=true"))
    path.touch()
    station.ready = live.Item(track, path, float("inf"))
    assert station.take().startswith("1-music-1-")
    marker = station.issued.marker
    assert station.take() is None
    station.heard("not-issued")
    with engine.connect() as db:
        assert not db.scalar(text("SELECT count(*) FROM playback_sessions"))
    with station.grant(marker) as uri:
        assert uri.startswith('annotate:title="1-music-1-')
        station.heard(marker)
    station.heard(marker)
    with engine.begin() as db:
        row = db.execute(text("SELECT * FROM playback_sessions")).one()
        assert row.station_id == "main" and row.sequence == 1 and marker.endswith(row.playback_session_id.hex)
        assert row.track_version_id == "music-1" and row.ends_at > row.created_at
        insert(db, "music-2")
        assert station.pick(db)[0].version == "music-2"


def test_redis_defer_and_failure_do_not_mark_as_played(engine, monkeypatch):
    redis = Mock(return_value=False)
    monkeypatch.setattr(live, "redis", redis)
    with engine.begin() as db:
        insert(db)
    storage = SimpleNamespace(_bot_id=BOT, _chat_id=CHAT,
                              prepare=Mock(side_effect=StorageError("rate_limited", 44)))
    station = live.Scheduler(engine, storage, None)
    station.prepare()
    redis.assert_called_with("SET", "zrd:main:pause", 1, "EX", 44)
    redis.return_value = True
    station.prepare()
    assert station.take() is None and storage.prepare.call_count == 1
    with engine.connect() as db:
        assert not db.scalar(text("SELECT count(*) FROM playback_sessions"))


def test_icy_marker_requires_real_mp3_header_and_exact_identity():
    marker = "1-music-1-" + "a" * 32
    tag = f"StreamTitle='{marker}';".encode().ljust(64, b"\0")
    frame = b"\xff\xfb\xe4" + bytes(957)
    response = io.BytesIO(bytes(3840) + b"\x04" + tag + frame * 4 + b"\x04" + tag)
    response.status = 200
    response.getheader = lambda key: "3840"
    assert list(live.markers(response)) == [marker]


def test_bad_download_never_reaches_source_or_leaves_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(live, "AIR", tmp_path)
    data = b"private test bytes"
    cache = live.AudioCache(tmp_path / "intake")
    expected = hashlib.sha256(b"other").hexdigest()
    ref = MediaRef(BOT, CHAT, 1, "file", "unique", len(data), expected)
    limits = {"max_storage_bytes": 1000, "format": "mp3", "bitrate_kbps": 320, "bitrate_mode": "cbr",
              "channels": 2, "max_duration_seconds": 480}
    with transport(data) as source:
        with pytest.raises(live.AudioError, match="checksum_mismatch"):
            source.prepare(live.Track("music-1", ref, 5), limits, cache)
    assert not list(Path(tmp_path).rglob("*.mp3"))
    assert not list(Path(tmp_path).rglob("*.part"))
