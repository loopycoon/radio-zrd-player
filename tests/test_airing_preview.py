"""A broadcast receipt never grants the separate recording preview."""
from sqlalchemy import text

from services.api import selection
from services.api.publication_read import published
from tests.test_api import URL
from tests.test_community import api  # noqa: F401
from tests.test_moments import setup_record


def test_air_metadata_distinguishes_broadcast_only(api,engine):  # noqa: F811
    _,listener,_ = setup_record(api,engine)
    with engine.begin() as db:
        db.execute(text("""
            UPDATE track_versions SET telegram_message_id=10,telegram_file_id='fixture',
                telegram_file_unique_id='unique',bot_id=1,chat_id=-1000000000011,
                sha256=repeat('0',64),size_bytes=1999,broadcast_allowed=true,preview_allowed=false
            WHERE track_version_id='take-1'
        """))
        db.execute(text("UPDATE track_versions SET approved_at=NULL WHERE track_version_id='take-2'"))
        db.execute(text("""
            INSERT INTO playback_sessions(playback_session_id,track_version_id,station_id,sequence,ends_at)
            VALUES(gen_random_uuid(),'take-1','main',510,now()+interval '2 minutes')
        """))
    for enabled in (False, True):
        with engine.begin() as db:
            if enabled:
                db.execute(text("UPDATE track_versions SET preview_allowed=true WHERE track_version_id='take-1'"))
            result = db.execute(published(db, selection.CATALOG + f" SELECT {selection.FIELDS} FROM available"),
                                {"bot":1,"chat":-1000000000011,"max_bytes":20_000_000,"duration":480}).mappings().one()
            assert result["id"] == "take-1" and result["playable"] is enabled
            assert "telegram_file_id" not in result
        card = api.get(URL+"/radio/first",headers=listener).json()
        assert card["active"] and card["track_version_id"] == "take-1"
        assert card["details"]["playable"] is enabled
        assert "telegram_file_id" not in card["details"]
        [item] = api.post(URL+"/music/library/versions",headers=listener,json={"versions":["take-1"]}).json()
        assert bool(item["audio_url"]) is enabled
        if not enabled:
            assert api.get(URL+"/music/audio/take-1",headers=listener).status_code == 404
