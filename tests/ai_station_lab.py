"""Run two real encoders against one ephemeral database, with local CC0 excerpts."""
import hashlib
import os
from pathlib import Path
import sys
import time
from contextlib import closing
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from services.api.ai_labels import station_ready
from services.api.settings import bootstrap
from services.radio import live
from tests.live_lab import CC0, clip, insert, storage


def initialize(engine, clips):
    with engine.begin() as db:
        cfg = Config("alembic.ini")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        bootstrap(db, 1000000001)
        db.execute(text("CREATE SCHEMA zrd_extensions; CREATE ROLE zrd_runtime NOLOGIN"))
        db.execute(text("SET LOCAL search_path=zrd_extensions"))
        cfg = Config()
        cfg.set_main_option("script_location","migrations")
        cfg.set_main_option("version_locations","migrations/extensions")
        cfg.attributes["connection"] = db
        command.upgrade(cfg, "head")
        db.execute(text("SET LOCAL search_path=public"))
        for version,(excerpt,duration) in clips.items():
            generated = version=="music-2"
            insert(db, version, allowed=not generated)
            db.execute(text("""
                UPDATE live_uploads SET duration_seconds=:seconds WHERE track_version_id=:v
            """),dict(seconds=duration, v=version))
            db.execute(text("""
                UPDATE track_versions SET telegram_file_id=:v,telegram_file_unique_id=:uid,
                   size_bytes=:size,sha256=:sha WHERE track_version_id=:v
            """),dict(v=version,uid="id-"+version,size=len(excerpt),sha=hashlib.sha256(excerpt).hexdigest()))
            db.execute(text("""
                INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai,requested_broadcast)
                SELECT upload_id,track_version_id,:ai,true FROM live_uploads WHERE track_version_id=:v
            """), dict(ai=generated,v=version))


def verify(engine):
    expected = {"main":"music-1","ai":"music-2"}
    for _ in range(40):
        with engine.connect() as db:
            rows = db.execute(text("""
                SELECT station_id,track_version_id,count(*) FROM playback_sessions GROUP BY 1,2
            """)).all()
            assert all(expected[s]==v for s,v,_ in rows)
            if len(rows)==2 and min(r[2] for r in rows)>=2 and station_ready(db):
                break
        time.sleep(1)
    else:
        raise RuntimeError(rows)
    for host,key in [("icecast","main"),("icecast-ai","ai")]:
        with closing(live.HTTPConnection(host,8000,timeout=4)) as client:
            client.request("GET",live.MOUNT,headers={"Icy-MetaData":"1"})
            with client.getresponse() as response:
                marker = next(live.markers(response))
                assert expected[key] in marker, marker
                print(key,expected[key],"verified",flush=True)
    print(rows)


if __name__=="__main__":
    assert os.environ["ZRD_TEST_DSN"]=="postgresql+psycopg://zrd:local-disposable@db/zrd_lab"
    engine = create_engine(os.environ["ZRD_TEST_DSN"])
    if sys.argv[1:]==["verify"]:
        verify(engine)
    else:
        assert hashlib.sha256(Path("/input.mp3").read_bytes()).hexdigest()==CC0
        clips = {"music-1":clip(35,10),"music-2":clip(150,10)}
        if os.environ.get("ZRD_STATION_ID")!="ai":
            initialize(engine,clips)
        with storage(clips) as source:
            live.serve(engine,source)
