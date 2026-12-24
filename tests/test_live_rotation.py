"""Rotation through the same scheduler, actual approved MP3 and PostgreSQL."""

import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs
from unittest.mock import Mock

import httpx
from sqlalchemy import text

from services.api import broadcast_rights
from services.api.settings import rotation_schema_ready
from services.radio import live as scheduler
from services.radio.rotation import CatalogVersion, plan
from tests.test_api import CONFIG, URL, login
from tests.test_live_uploads import (AUTHOR, CHANNEL, _draft, _error, _review,
                                     _submit, live, mp3)  # noqa: F401
from tests.test_studio import meta, studio  # noqa: F401


def _settings():
    return json.loads(Path("config/defaults.json").read_text(encoding="utf-8"))


def _flag(api, owner, enabled=True):
    return api.patch(CONFIG, headers=owner, json={
        "expected_revision": 1, "reason": "Проверка очередности",
        "patch": {"feature_flags.weighted_rotation": enabled}
    })


def test_smooth_allocation_uses_confirmed_credit_and_falls_back_safely():
    now = datetime(2026, 12, 15, 2, tzinfo=UTC)
    older, newer = now - timedelta(days=40), now - timedelta(days=7)
    corpus = [
        *(CatalogVersion(f"top-{i}", "finished", older, None, 100+i, 0) for i in range(7)),
        *(CatalogVersion(f"other-{i}", "finished", older, None, 11, 2) for i in range(15)),
        *(CatalogVersion(f"new-{i}", "finished", newer, None, 10, 4) for i in range(5)),
        *(CatalogVersion(f"under-{i}", "finished", older, None, 1, 0) for i in range(6)),
    ]
    settings = _settings()
    previous = None
    result = []
    for _ in range(10):
        chosen = plan(list(reversed(corpus)), settings, now, previous, lambda _: True)
        assert chosen == plan(corpus, settings, now, previous, lambda _: True)
        assert chosen.reason == "rotation"
        result.append(chosen.bucket)
        corpus = [replace(row, last_play=now) if row.version_id == chosen.version_id else row for row in corpus]
        previous = json.loads(json.dumps([chosen.weights, chosen.credit]))
    assert Counter(result) == {"top": 3, "under_rated": 3, "recent": 2, "library": 2}
    lone = replace(corpus[0], last_play=now-timedelta(hours=1))
    assert plan([lone], settings, now, previous, lambda _: True).reason == "repeat_exception"
    assert plan([lone], settings, now, previous, lambda _: False) is None
    settings["radio"]["allow_repeat_when_insufficient_tracks"] = False
    assert plan([lone], settings, now, previous, lambda _: True) is None


def _offline_storage(secret, files):
    refs = {ref.file_id: (ref, body) for ref, body in files.items()}

    def handle(request):
        if request.method == "POST" and request.url.path.endswith("/getFile"):
            file_id = parse_qs(request.content.decode("ascii"))["file_id"][0]
            ref, _ = refs[file_id]
            return httpx.Response(200, json={"ok": True, "result": {
                "file_path": "music/" + file_id + ".mp3",
                "file_size": ref.size, "file_unique_id": ref.file_unique_id,
            }})
        if request.method == "GET":
            file_id = request.url.path.rsplit("/", 1)[-1].removesuffix(".mp3")
            return httpx.Response(200, content=refs[file_id][1])
        raise AssertionError("Unexpected Telegram operation")

    return scheduler.StationStorage(secret, CHANNEL, transport=httpx.MockTransport(handle))


def test_new_catalog_and_rotation_audit_use_real_approved_uploads(studio, mp3, engine, tmp_path,  # noqa: F811
                                                             monkeypatch):
    api = studio.api
    owner, author = login(api), login(api, AUTHOR)
    monkeypatch.setattr(scheduler, "AIR", tmp_path)
    monkeypatch.setattr(scheduler, "redis", Mock(return_value=False))
    monkeypatch.setattr(broadcast_rights, "AUTHOR_RELEASE", True)
    old_upload = _draft(api, author, details=meta(released=True))
    older = _submit(api, author, old_upload, mp3[0]).json()
    assert _review(api, owner, old_upload).status_code == 200
    new_upload = _draft(api, author, details=meta(released=False, genres=["Electronic"]), genre="Electronic")
    newer = _submit(api, author, new_upload, mp3[1]).json()
    assert _review(api, owner, new_upload).status_code == 200
    assert api.get(CONFIG, headers=owner).json()["values"]["feature_flags.weighted_rotation"] is False
    with _offline_storage(api.synthetic_secret, studio.files) as storage:
        cache = scheduler.AudioCache(tmp_path / "intake")
        main = scheduler.Scheduler(engine, storage, cache)
        with engine.begin() as db:
            assert main.pick(db)[0].version == older["track_version_id"]
            assert main.pick(db)[0].decision is None
            db.execute(text("SET LOCAL ROLE zrd_runtime"))
            assert rotation_schema_ready(db) is True
        assert _flag(api, owner).status_code == 200
        main.prepare()
        assert main.ready.track.version == newer["track_version_id"]
        assert main.ready.track.decision.reason == "premiere"
        assert main.ready.path.read_bytes()[:3] != b"ID3"
        with engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 0
        assert main.take()
        assert main.issued.handed_off_at is not None
        marker = main.issued.marker
        with engine.connect() as db:
            assert db.scalar(text("SELECT count(*) FROM zrd_extensions.rotation_decisions")) == 0
        with main.grant(marker) as uri:
            assert uri and uri.endswith(str(main.issued.path))
            main.heard(marker)
        withdrawal = api.post(URL + "/music/tracks/" + newer["track_id"] + "/withdraw-broadcast",
                              headers=author, json={"track_version_id": newer["track_version_id"], "confirm": True})
        assert withdrawal.status_code == 200, withdrawal.text
        with engine.connect() as db:
            trace = db.execute(text("""
                SELECT track_version_id,reason,bucket,eligible_at_confirmation,handed_off_at,recorded_at
                FROM zrd_extensions.rotation_decisions
            """)).one()
            assert trace.track_version_id == newer["track_version_id"]
            assert trace.reason == "premiere" and trace.bucket is None and trace.eligible_at_confirmation
            assert trace.handed_off_at <= trace.recorded_at
            assert db.scalar(text("SELECT count(*) FROM playback_sessions")) == 1
            replacement = scheduler.Scheduler(engine, storage, cache).pick(db)[0]
            assert replacement.version == older["track_version_id"] and replacement.decision.reason == "rotation"
            assert scheduler.select_track(db, storage._bot_id, storage._chat_id,
                                     station="electronic", genre="Electronic")[0] is None
    assert not list((tmp_path / "intake").glob("*.mp3"))


def test_schema_absent_preserves_the_legacy_scheduler(live):  # noqa: F811
    api = live.api
    owner = login(api)
    _error(_flag(api, owner), 503, "rotation_unavailable")
    assert api.get(CONFIG, headers=owner).json()["values"]["feature_flags.weighted_rotation"] is False
