"""Exercise stale scheduling decisions against actual approved, retagged publications."""
from types import SimpleNamespace
from unittest.mock import Mock

from sqlalchemy import text

from services.api import publication_read
from services.radio import handoff, live as air
from tests.test_live_uploads import live, mp3  # noqa: F401
from tests.test_live_rotation import _flag
from tests.test_publication import Studio
from tests.test_retag_preview import _mpeg
from tests.test_studio import studio  # noqa: F401
from tests.test_track_edits import _cover


def test_publication_discards_prefetched_original_and_defers_by_effective_hash(
        studio, mp3, engine, monkeypatch, tmp_path):  # noqa: F811
    run = Studio(studio, mp3, engine, monkeypatch, legacy=True)
    monkeypatch.setattr(air, "AIR", tmp_path)
    deferred = set()
    monkeypatch.setattr(air, "redis", lambda op, key: key in deferred)
    with air.StationStorage(f"{run.ref.bot_id}:"+"x"*24, run.ref.chat_id) as storage:
        scheduler = air.Scheduler(engine, storage, air.AudioCache(tmp_path / "intake"))
        scheduler.prepare()
        old = scheduler.ready
        assert old.track.ref == run.ref and old.path.read_bytes() == _mpeg(run.audio)
        run.draft(0, details={"cover":_cover(run.api,run.author,153),"rights_cover":True})
        request = run.submit(1)
        with engine.connect() as db:
            assert scheduler.pick(db)[0].ref == old.track.ref
        run.approve(request)
        new = run.published(1)
        assert not scheduler.take() and not old.path.exists()
        assert not scheduler.issued and not scheduler.ready
        deferred.add(old.track.cooldown)
        with engine.connect() as db:
            chosen, _ = scheduler.pick(db)
            assert chosen.ref.file_id == run.head().receipt["file_id"]
            assert chosen.ref.sha256 == run.head().receipt["sha256"] != old.track.ref.sha256
            assert chosen.cooldown not in deferred
        assert _flag(run.api,run.staff).status_code == 200
        with engine.connect() as db:
            weighted, _ = scheduler.pick(db)
            assert weighted.ref == chosen.ref and weighted.decision
        deferred.add(chosen.cooldown)
        with engine.connect() as db:
            assert scheduler.pick(db)[0] is None
        deferred.remove(chosen.cooldown)
        scheduler.prepare()
        assert scheduler.ready.track.ref == chosen.ref
        assert scheduler.ready.path.read_bytes() == _mpeg(new) == _mpeg(run.audio)
        assert scheduler.take()
        with scheduler.grant(scheduler.issued.marker) as uri:
            assert uri and uri.endswith(str(scheduler.issued.path))
            scheduler.heard(scheduler.issued.marker)
        with engine.connect() as db:
            assert db.scalar(text("SELECT max(sequence) FROM playback_sessions"))==271
            assert db.scalar(text("SELECT count(*) FROM playback_sessions WHERE track_version_id=:v"),
                             {"v":run.row.track_version_id}) == 271


def test_scheduler_lease_requires_enabled_mount_and_healthy_service(
        studio, engine, monkeypatch):  # noqa: F811
    worker = SimpleNamespace(engine=engine, station="main")
    monkeypatch.setattr(handoff,"permitted",lambda:False)
    handoff.beat(worker,"private")
    with engine.begin() as db:
        assert not publication_read.scheduler_ready(db)
        db.execute(text("SET LOCAL ROLE zrd_runtime"))
        assert db.scalar(text("""
            SELECT has_column_privilege('zrd_extensions.publication_readers','ready_at','UPDATE')
        """))
    monkeypatch.setattr(handoff,"permitted",lambda:True)
    client = Mock()
    client.getresponse.return_value.status = 200
    monkeypatch.setattr(handoff,"HTTPConnection",lambda *args, **kwargs:client)
    handoff.beat(worker,"new")
    with engine.begin() as db:
        assert publication_read.scheduler_ready(db)
        db.execute(text("UPDATE zrd_extensions.publication_readers SET ready_at=now()-interval '16 seconds'"))
        assert not publication_read.scheduler_ready(db)
