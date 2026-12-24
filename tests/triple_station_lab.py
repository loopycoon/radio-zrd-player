"""Three live, separate Liquidsoap + Icecast chains using real CC0 audio and mocked Telegram."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import sys
import time

from sqlalchemy import create_engine, text

from services.radio import live
from tests.ai_station_lab import CC0, clip, initialize, storage


def verify(engine):
    expected = {"main":"music-1","ai":"music-2","release":"music-3"}
    for _ in range(50):
        with engine.connect() as db:
            rows = db.execute(text("""
                SELECT station_id,track_version_id,count(*) FROM playback_sessions GROUP BY 1,2
            """)).all()
            assert all(expected[s]==v for s,v,_ in rows)
            if len(rows)==3 and min(r[2] for r in rows)>=2:
                break
        time.sleep(1)
    else:
        raise RuntimeError(rows)
    for key,version in expected.items():
        host = "icecast" if key=="main" else "icecast-"+key
        with closing(live.HTTPConnection(host,8000,timeout=4)) as client:
            client.request("GET",live.MOUNT,headers={"Icy-MetaData":"1"})
            with client.getresponse() as response:
                marker = next(live.markers(response))
                assert version in marker, marker
                print(key,version,"verified",flush=True)
    print(rows)


if __name__=="__main__":
    assert os.environ["ZRD_TEST_DSN"]=="postgresql+psycopg://zrd:local-disposable@db/zrd_lab"
    engine = create_engine(os.environ["ZRD_TEST_DSN"])
    if sys.argv[1:]==["verify"]:
        verify(engine)
    else:
        assert hashlib.sha256(Path("/input.mp3").read_bytes()).hexdigest()==CC0
        clips = {"music-1":clip(35,10),"music-2":clip(150,10),"music-3":clip(270,10)}
        if os.environ.get("ZRD_STATION_ID","main")=="main":
            initialize(engine,clips)
            with engine.begin() as db:
                db.execute(text("""
                    INSERT INTO zrd_extensions.upload_details(upload_id,details)
                    SELECT upload_id,jsonb_build_object('released',true) FROM live_uploads
                    WHERE track_version_id='music-3'
                """))
        with storage(clips) as source:
            live.serve(engine,source)
