"""The version owner can revoke future broadcast selection independently of public visibility."""

from fastapi import HTTPException
from sqlalchemy import text


# First ship the immutable ledger and the moderator guard to the rollback
# slot. A caller must not be able to override a withdrawal via the old API.
AUTHOR_RELEASE = False


def active(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.broadcast_withdrawals')")) is not None


def withdrawn(db, version):
    return active(db) and bool(db.scalar(text("""
        SELECT true FROM zrd_extensions.broadcast_withdrawals WHERE track_version_id=:version
    """), {"version": version}))


ELIGIBLE = """
    FROM live_uploads u JOIN tracks t ON t.id=u.track_id AND t.owner_id=u.owner_id
    JOIN track_versions v ON v.track_version_id=u.track_version_id AND v.track_id=t.id AND v.owner_id=t.owner_id
    WHERE u.owner_id=:uid AND u.track_id=:track AND u.status='approved' AND u.rights_music AND u.rights_radio
      AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
"""


def controls(db, owner_id, track_id):
    if not active(db):
        return {}
    rows = db.execute(text(f"""
        SELECT v.track_version_id,v.broadcast_allowed,
            (SELECT w.withdrawn_at FROM zrd_extensions.broadcast_withdrawals w
             WHERE w.track_version_id=v.track_version_id) AS withdrawn_at
        {ELIGIBLE}
    """), {"uid": owner_id, "track": track_id}).mappings()
    from . import ai_labels
    return {r["track_version_id"]: {"allowed": r["broadcast_allowed"], "withdrawn_at": r["withdrawn_at"]}
            for r in ai_labels.decorate_review(db,list(rows))}


def withdraw(db, request, user, track_id, version):
    from .studio import audit
    from .uploads import _author_lock

    if not active(db):
        raise HTTPException(503, "withdrawal_unavailable")
    args = {"uid": user.id, "track": track_id, "version": version}
    upload_id = db.scalar(text(f"""
        SELECT u.upload_id {ELIGIBLE}
        AND v.track_version_id=:version FOR UPDATE OF u
    """), args)
    if upload_id is None:
        raise HTTPException(404, "track_missing")
    # Review and its broadcast toggle acquire the same locks in the same order.
    _author_lock(db, user.id)
    if previous := db.scalar(text("""
        SELECT withdrawn_at FROM zrd_extensions.broadcast_withdrawals WHERE track_version_id=:version
    """), args):
        return {"allowed": False, "withdrawn_at": previous}
    before = db.scalar(text("""
        SELECT broadcast_allowed FROM track_versions WHERE track_version_id=:version FOR UPDATE
    """), args)
    db.execute(text("""
        UPDATE track_versions SET broadcast_allowed=false
        WHERE track_version_id=:version AND track_id=:track AND owner_id=:uid
    """), args)
    from . import ai_labels
    if ai_labels.active(db):
        before = ai_labels.broadcast(db,version,before)
        db.execute(text("""
            UPDATE zrd_extensions.track_ai SET requested_broadcast=false WHERE track_version_id=:version
        """),args)
    stamp = db.scalar(text("""
        INSERT INTO zrd_extensions.broadcast_withdrawals(track_version_id,track_id,upload_id,owner_id,was_allowed)
        VALUES(:version,:track,:upload,:uid,:allowed) RETURNING withdrawn_at
    """), {**args, "upload": upload_id, "allowed": before})
    audit(db, request, user, "music.broadcast_withdrawn", upload_id,
          {"version": version, "broadcast": [before, False]})
    return {"allowed": False, "withdrawn_at": stamp}
