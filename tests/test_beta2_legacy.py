"""Compatibility with a scheduler which reads the core tables, without AI routing."""
from alembic import command
from sqlalchemy import text

from services.api import ai_labels, publication_read
from services.radio import live
from tests.test_api import URL, login
from tests.test_broadcast_withdrawal import (
    ARTIST, BODY, VERSION, action, extension, recorded,  # noqa: F401
)
from tests.test_live import BOT, CHAT, insert


def _raw_versions(db):
    # Deliberately omit ai_labels.route and the publication overlay. The legacy
    # scheduler cannot use either to repair an unsafe core broadcast bit.
    params = dict(station="main", genre=None, bot=BOT, chat=CHAT, max_bytes=20_000_000,
                  max_duration=480, hours=8, premiere=True)
    versions = set(db.scalars(text(live.CATALOG), params))
    assert set(db.scalars(text(live.ROTATION_CATALOG), params)) == versions
    return versions


def test_legacy_catalogue_after_moderation_and_withdrawal(api, engine, extension):  # noqa: F811
    with engine.begin() as db:
        db.execute(text("SET LOCAL ROLE zrd_withdraw_test_ddl; SET LOCAL search_path=zrd_extensions"))
        extension.attributes["connection"] = db
        command.upgrade(extension, "head")
    staff, artist = login(api), login(api, ARTIST)
    with engine.begin() as db:
        assert not publication_read.scheduler_ready(db)
        track, original_upload = recorded(db)
        insert(db, "unreviewed", approved=False)
        insert(db, "denied", allowed=False)
        insert(db, "withdrawn")
        db.execute(text("UPDATE track_versions SET withdrawn_at=now() WHERE track_version_id='withdrawn'"))
        insert(db, "ai-take", allowed=False, approved=False)
        db.execute(text("UPDATE track_versions SET approved_at=NULL WHERE track_version_id='ai-take'"))
        ai_upload = db.scalar(text("""
            INSERT INTO zrd_extensions.track_ai(upload_id,track_version_id,used_ai,ai_origin,ai_parts)
            SELECT upload_id,track_version_id,true,'full',ARRAY['music'] FROM live_uploads
            WHERE track_version_id='ai-take' RETURNING upload_id
        """))
        assert _raw_versions(db) == {VERSION}

    review = URL + "/moderation/tracks/" + str(ai_upload)
    approve = {"decision": "approved", "broadcast": True}
    assert api.post(review, headers=artist, json=approve).status_code == 403
    assert api.post(review, headers=staff, json=approve).status_code == 200
    for enabled in (True, False, True):
        assert api.put(review + "/broadcast", headers=staff, json={"enabled": enabled}).status_code == 200
        with engine.connect() as db:
            assert ai_labels.broadcast(db, "ai-take", False) is enabled
            assert _raw_versions(db) == {VERSION}

    # The fixture enables the author action for this test only. Production
    # keeps it disabled until the decoder can revalidate a reserved recording.
    assert api.post(action(track), headers=artist, json=BODY).status_code == 200
    permit = URL + f"/moderation/tracks/{original_upload}/broadcast"
    assert api.put(permit, headers=staff, json={"enabled": True}).status_code == 409
    with engine.connect() as db:
        assert _raw_versions(db) == set()
