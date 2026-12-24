"""Live, isolated cancellation of a reserved successor with waveform verification."""
from contextlib import closing
import hashlib
import os
from pathlib import Path
import re
from threading import Thread
import time
from sqlalchemy import create_engine, text

from services.radio import live
from tests.ai_station_lab import CC0, initialize, clip, storage
from tests.live_lab import correlation, pcm


def seed(engine, clips):
    initialize(engine,clips)
    with engine.begin() as db:
        db.execute(text("""
            UPDATE zrd_extensions.track_ai SET used_ai=true WHERE track_version_id IN ('music-5','music-6');
            UPDATE track_versions SET broadcast_allowed=false WHERE track_version_id IN ('music-5','music-6')
        """))


def verify(engine, clips):
    station = os.environ.get("ZRD_STATION_ID","main")
    first, banned, next_up = (("music-2","music-5","music-6") if station=="ai"
                               else ("music-1","music-3","music-4"))
    source = pcm(clips[next_up][0])
    denied = pcm(clips[banned][0])
    for _ in range(100):
        with engine.connect() as db:
            if db.scalar(text("SELECT true FROM playback_sessions WHERE station_id=:s"),{"s":station}):
                break
        time.sleep(.25)
    with closing(live.HTTPConnection("icecast",8000,timeout=6)) as client:
        client.request("GET",live.MOUNT,headers={"Icy-MetaData":"1"})
        audio, markers = bytearray(), {}
        with client.getresponse() as response:
            assert response.status == 200 and response.getheader("icy-metaint")=="3840"
            for i in range(240):
                packet = response.read(3840)
                assert len(packet)==3840, "connection interrupted"
                audio += packet
                tag = response.read(response.read(1)[0]*16)
                match = re.search(rb"StreamTitle='([0-9]+)-(music-[1-6])-[a-f0-9]{32}';", tag)
                if match:
                    markers.setdefault(match[2].decode(),i*96)
                if i==40:
                    # Inspect the actual live scheduler. Never synthesize a reservation.
                    assert instance.issued.track.version==banned and not instance.issued.started
                    with engine.begin() as db:
                        target = db.execute(text("""
                            SELECT * FROM live_uploads WHERE track_version_id=:v FOR UPDATE
                        """), {"v":banned}).one()
                        db.execute(text("""
                            UPDATE track_versions SET broadcast_allowed=false WHERE track_version_id=:v;
                        """),{"v":banned})
                        db.execute(text("""
                            UPDATE zrd_extensions.track_ai SET requested_broadcast=false WHERE track_version_id=:v
                        """),{"v":banned})
                        db.execute(text("""
                            INSERT INTO zrd_extensions.broadcast_withdrawals(
                                track_version_id,track_id,upload_id,owner_id,was_allowed)
                            VALUES (:v,:track,:upload,:owner,true)
                        """),{"v":banned,"track":target.track_id,"upload":target.upload_id,"owner":target.owner_id})
                    print(station,"revoked reserved",banned)
                if next_up in markers and i*96>markers[next_up]+6200:
                    break
    assert list(markers)==[first,next_up],markers
    heard = pcm(audio)
    # At 1 kHz a half-sample offset in the capture can obscure an otherwise
    # exact waveform match. Check the same two phases for both candidates.
    half = [(a+b)*.5 for a,b in zip(heard,heard[1:])]
    intended = max(correlation(source,p,markers[next_up]) for p in (heard,half))
    excluded = max(correlation(denied,p,markers[next_up]) for p in (heard,half))
    assert intended>.80 and excluded<.5,(intended,excluded)
    with engine.connect() as db:
        assert db.scalars(text("""
            SELECT track_version_id FROM playback_sessions WHERE station_id=:s ORDER BY sequence
        """),{"s":station}).all()==[first,next_up]
    print("verified",station,markers,"expected",intended,"revoked",excluded,flush=True)
    Path("/tmp/verified").touch()


if __name__=="__main__":
    assert os.environ["ZRD_TEST_DSN"]=="postgresql+psycopg://zrd:local-disposable@db/zrd_lab"
    assert hashlib.sha256(Path("/input.mp3").read_bytes()).hexdigest()==CC0
    engine = create_engine(os.environ["ZRD_TEST_DSN"])
    clips = {f"music-{n}":clip(start,13) for n,start in enumerate([35,150,215,270,216,271],1)}
    if os.environ.get("ZRD_STATION_ID")!="ai":
        seed(engine,clips)
    original = live.Scheduler
    def build(*args,**kwargs):
        global instance
        instance = original(*args,**kwargs)
        return instance
    live.Scheduler = build
    with storage(clips) as source:
        Thread(target=verify,args=(engine,clips),daemon=True).start()
        live.serve(engine,source)
