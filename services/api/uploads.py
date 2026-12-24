"""First closed station. Signed identities, individual rights and durable upload claims."""

import json
import os
from typing import Literal
from uuid import UUID, uuid4

import anyio
from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, UUID4
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from starlette.requests import ClientDisconnect

from services.bot.storage import MediaRef, StorageError, TelegramStorage
from services.worker.tags import AudioError, prepare_track

from .publication_read import published
from .access import allowed
from .city_search import manual
from .preview import PreviewPool
from .settings import UPLOAD_ZONE, current, image_policy
from . import ai_labels, broadcast_rights, material_rights, moderation_messages, studio


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Submission(ai_labels.Declaration):
    details: studio.Metadata | None = None
    request_id: UUID4
    artist: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=160)
    genre: str = Field(min_length=1, max_length=80)
    style: str = Field(min_length=1, max_length=80)
    rights_music: StrictBool
    rights_radio: StrictBool


class Review(Fields):
    decision: Literal["approved", "rejected", "clarification"]
    broadcast: StrictBool = True
    message: str | None = Field(default=None, max_length=1000)
    request_id: UUID4 | None = None


class ClarificationAnswer(Fields):
    request_id: UUID4
    reply_to: UUID4
    message: str = Field(max_length=1000)


class Broadcast(Fields):
    enabled: StrictBool


class Settlement(Fields):
    city: str = Field(min_length=1, max_length=128)
    region: str = Field(min_length=1, max_length=128)


def _require(user, *, review=False):
    if user.city_id is None:
        raise HTTPException(403, "city_required")
    if review and not allowed(user.role, "first_track"):
        raise HTTPException(403, "forbidden")


def _storage():
    try:
        channel = int(os.environ["TELEGRAM_STORAGE_CHAT_ID"])
        name = os.environ["TELEGRAM_BOT_USERNAME"]
        if name and -1_997_852_516_352 <= channel < -1_000_000_000_000:
            return channel, name
    except (KeyError, ValueError):
        pass
    raise HTTPException(503, "media_unavailable")


def _chunks(request):
    stream = request.stream()
    while block := anyio.from_thread.run(stream.__anext__):
        yield block


def _validate_session(db, user):
    if not db.scalar(text("""
        SELECT true FROM sessions s JOIN users u ON u.id=s.user_id
         WHERE s.digest=:digest AND s.membership_verified AND s.expires_at>clock_timestamp()
           AND u.id=:uid AND u.role=:role AND u.city_id IS NOT NULL FOR SHARE OF u
    """), dict(digest=user.digest, uid=user.id, role=user.role)):
        raise HTTPException(401, "invalid_session")


def _author_lock(db, uid):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
               {"key": "uploads:" + str(uid)})


def _cancellations_available(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.upload_cancellations') IS NOT NULL")))


def _cancelled(db, upload_id, owner):
    return _cancellations_available(db) and bool(db.scalar(text("""
        SELECT true FROM zrd_extensions.upload_cancellations WHERE upload_id=:id AND owner_id=:uid
    """), {"id":upload_id, "uid":owner}))


def _attempt(db, request_id, owner):
    if not _cancellations_available(db):
        raise HTTPException(503, "upload_recovery_unavailable")
    row = db.execute(text("""
        SELECT u.upload_id,u.status,u.artist,u.title,u.genre,u.style,v.size_bytes,
               c.upload_id IS NOT NULL AS cancelled
        FROM live_uploads u LEFT JOIN track_versions v USING(track_version_id)
        LEFT JOIN zrd_extensions.upload_cancellations c ON c.upload_id=u.upload_id AND c.owner_id=u.owner_id
        WHERE u.request_id=:request_id AND u.owner_id=:uid
    """), {"request_id":request_id, "uid":owner}).mappings().one_or_none()
    if row is None:
        return {"status":"missing"}
    result = {key:value for key,value in row.items() if key != "cancelled"}
    if row.status == "draft" and row.cancelled:
        result["status"] = "cancelled"
    elif row.status == "draft" and material_rights.active(db):
        detail = db.scalar(text("""
            SELECT details FROM zrd_extensions.upload_details WHERE upload_id=:upload
        """), {"upload":row.upload_id}) or {}
        result["rights_requirements"] = {
            "vocal":detail.get("instrumental") is not True,
            "customCover":detail.get("cover") not in (None,"standard"),
        }
    return result


def _queued_for_author(db, uid):
    eligible = "v.broadcast_allowed"
    if ai_labels.active(db):
        eligible += """ OR EXISTS (SELECT FROM zrd_extensions.track_ai ai WHERE ai.used_ai
            AND ai.requested_broadcast AND ai.track_version_id=v.track_version_id)"""
    return db.scalar(text(f"""
        WITH latest AS (
            SELECT DISTINCT ON (track_id) track_id,track_version_id,broadcast_allowed,withdrawn_at
            FROM track_versions WHERE owner_id=:uid AND approved_at IS NOT NULL
            ORDER BY track_id,version_no DESC
        )
        SELECT count(*) FROM latest v JOIN live_uploads u USING(track_version_id,track_id)
        WHERE u.owner_id=:uid AND u.status='approved' AND u.rights_music AND u.rights_radio
            AND ({eligible}) AND v.withdrawn_at IS NULL
            AND NOT EXISTS (SELECT FROM playback_sessions p WHERE p.track_version_id=v.track_version_id)
    """), {"uid": uid})


def _check_queue(db, uid, before):
    if before is not None:
        limit = current(db).settings["uploads"]["queue_limit_per_user"]
        if _queued_for_author(db, uid) > max(limit, before):
            raise HTTPException(409, "queue_full")


def _claim(engine, user, entry, item, policy, *, version, scope, cover, previous_track=None):
    with engine.begin() as db:
        _author_lock(db, user.id)
        _validate_session(db, user)
        if _cancelled(db, entry.upload_id, user.id):
            raise HTTPException(409, "upload_cancelled")
        if previous_track:
            if not studio.versions_enabled(db):
                raise HTTPException(409, "version_migration")
            studio.previous_recording(db, user.id, previous_track)
        limits = current(db).settings["uploads"]
        if limits != policy:
            raise HTTPException(409, "stale_revision")
        used = db.scalar(text("""
            SELECT count(*) FROM live_uploads WHERE owner_id=:uid AND
             claimed_at >= date_trunc('day', clock_timestamp(), :zone)
        """), {"uid": user.id, "zone": limits.get("time_zone", UPLOAD_ZONE)})
        if used >= limits["daily_limit_per_user"]:
            raise HTTPException(429, "upload_quota")
        try:
            claimed = db.scalar(text("""
                UPDATE live_uploads SET status='processing', claimed_at=clock_timestamp(),
                    source_sha256=:source, audio_sha256=:audio, fingerprint=:fingerprint,
                    source_size_bytes=:size, duration_seconds=:duration
                 WHERE upload_id=:id AND owner_id=:uid AND status='draft'
                 RETURNING true
            """), dict(id=entry.upload_id, uid=user.id, source=item.source_sha256,
                       audio=item.audio_sha256, fingerprint=item.fingerprint,
                       size=item.source_size_bytes, duration=item.duration_seconds))
        except IntegrityError:
            raise HTTPException(409, "duplicate_audio") from None
        if not claimed:
            raise HTTPException(409, "upload_claimed")
        material_rights.attach_audio(db,user,entry.upload_id,version,item,scope,cover)


def _save(db, entry, track_id, version, ref, card):
    data = dict(uid=entry.owner_id, track=track_id, version=version, artist=entry.artist,
                title=entry.title, genre=entry.genre, style=entry.style, upload=entry.upload_id,
                message=ref.message_id, file=ref.file_id, unique=ref.file_unique_id,
                bot=ref.bot_id, chat=ref.chat_id, sha=ref.sha256, size=ref.size)
    db.execute(text("""
        INSERT INTO artist_profiles(user_id,name) VALUES (:uid,:artist)
        ON CONFLICT(user_id) DO NOTHING
    """), data)
    if card.get("previous_track"):
        _author_lock(db, entry.owner_id)
        number = db.scalar(text("""
            SELECT max(version_no)+1 FROM track_versions WHERE track_id=:track AND owner_id=:uid
        """), data)
        if not number:
            raise StorageError("delivery_unknown")
    else:
        db.execute(text("INSERT INTO tracks(id,owner_id) VALUES (:track,:uid)"), data)
        number = 1
    data.update(number=number, bpm=card.get("bpm"), key=card.get("key"),
                state="released" if card.get("released") else "demo")
    db.execute(text("INSERT INTO feedback_versions VALUES (:version,:uid)"), data)
    db.execute(text("""
        INSERT INTO track_versions(track_version_id,track_id,owner_id,title,genre,style,
            version_no,status,telegram_file_id,telegram_file_unique_id,telegram_message_id,
            bot_id,chat_id,sha256,size_bytes,bpm,key)
        VALUES (:version,:track,:uid,:title,:genre,:style,:number,:state,:file,:unique,:message,
                :bot,:chat,:sha,:size,:bpm,:key)
    """), data)
    if not db.scalar(text("""
        UPDATE live_uploads SET status='pending',track_id=:track,track_version_id=:version
            WHERE upload_id=:upload AND status='processing' RETURNING true
    """), data):
        raise StorageError("delivery_unknown")
    ai_labels.assign(db, entry.upload_id, version)


def _receipt(db, upload_id, owner):
    return db.execute(text("""
        SELECT u.upload_id,u.status,u.source_sha256,u.audio_sha256,u.source_size_bytes,
               u.track_id,u.track_version_id,v.sha256,v.size_bytes
          FROM live_uploads u LEFT JOIN track_versions v USING(track_version_id)
         WHERE u.upload_id=:id AND u.owner_id=:owner
    """), {"id": upload_id, "owner": owner}).mappings().one()


def attach_uploads(api, connection, session, bot_token, workers, closed_ids, artwork, *, require_pair=False):
    previews = PreviewPool()

    @api.post("/cities/manual")
    def city(body: Settlement, user=Depends(session), db=Depends(connection)):
        # No demo seed or geolocation. Closed testers may enter their settlement explicitly.
        # session() already checks both the initial pair and Owner-approved testers.
        if not closed_ids:
            raise HTTPException(403, "forbidden")
        row = manual(db, user.id, body.city, body.region)
        from .profession import card_ready
        result = {"role":row.role, "city_id":row.city_id}
        ready = card_ready(db,row)
        if ready is not None:
            result["profile_ready"] = ready
        return result

    @api.get("/uploads/options")
    def options(previous_track: UUID | None = None, user=Depends(session), db=Depends(connection)):
        _require(user)
        settings = current(db).settings
        options = settings["uploads"]
        info = db.execute(text("""
            SELECT coalesce(a.name,'') AS artist,c.canonical_name AS city
            FROM users u JOIN cities c ON c.id=u.city_id
            LEFT JOIN artist_profiles a ON a.user_id=u.id WHERE u.id=:uid
        """), {"uid": user.id}).one()
        recent = db.execute(published(db, """
            SELECT genre,style FROM live_uploads WHERE owner_id=:uid AND status='approved'
            GROUP BY genre,style ORDER BY max(reviewed_at) DESC LIMIT 10
        """), {"uid": user.id}).mappings().all()
        extra = {}
        if studio.active(db):
            extra = {"studio": True, "dictionary": studio.vocabulary(db), "keys": studio.KEYS,
                     "versions": studio.versions_enabled(db),
                     "moderation_messages": moderation_messages.active(db)}
        if material_rights.active(db):
            extra["rights_revision"] = material_rights.REVISION
        if previous_track:
            if not extra.get("versions"):
                raise HTTPException(409, "version_migration")
            extra["previous_track"] = studio.previous_recording(db, user.id, previous_track)
        return dict(artist=info.artist, city=info.city, recent=recent, genres=[], **extra,
                    max_file_bytes=min(options["max_file_bytes"],24_000_000),
                    max_storage_bytes=min(options.get("max_storage_bytes",20_000_000),20_000_000),
                    max_image_bytes=image_policy(settings, "cover").input_bytes if extra else 0,
                    max_duration_seconds=options["max_duration_seconds"],
                    cancel_enabled=_cancellations_available(db))

    @api.post("/uploads")
    def create(body: Submission, user=Depends(session), db=Depends(connection)):
        _require(user)
        from .profession import require_profile
        require_profile(db, user.id)
        if require_pair and body.used_ai:
            ai_labels.require_compatible_slots()
        if not body.rights_music or not body.rights_radio:
            raise HTTPException(422, "rights_required")
        data = body.model_dump(exclude={"details","used_ai","ai_tools","ai_origin","ai_parts"})
        for value in (body.artist, body.title, body.genre, body.style):
            if not value.isprintable():
                raise HTTPException(422, "invalid_metadata")
        _author_lock(db, user.id)
        _validate_session(db, user)
        data["uid"] = user.id
        created = db.scalar(text("""
            INSERT INTO live_uploads(owner_id,request_id,artist,title,genre,style,
                rights_music,rights_radio)
            VALUES (:uid,:request_id,:artist,:title,:genre,:style,:rights_music,:rights_radio)
            ON CONFLICT(owner_id,request_id) DO NOTHING RETURNING true
        """), data)
        row = db.execute(text("""
            SELECT * FROM live_uploads WHERE owner_id=:uid AND request_id=:request_id
        """), data).mappings().one()
        if any(row[key] != value for key, value in body.model_dump(exclude={"details","used_ai","ai_tools","ai_origin","ai_parts"}).items()):
            raise HTTPException(409, "request_conflict")
        ai_labels.store(db, row.upload_id, body, created is True)
        studio.submit_details(db, row, body, new=created is True)
        status = "cancelled" if row.status == "draft" and _cancelled(db, row.upload_id, user.id) else row.status
        return {"upload_id": row.upload_id, "status": status}

    @api.get("/uploads/attempts/{request_id}")
    def attempt(request_id: UUID, user=Depends(session), db=Depends(connection)):
        _require(user)
        return _attempt(db, request_id, user.id)

    @api.delete("/uploads/attempts/{request_id}")
    def cancel(request_id: UUID, user=Depends(session), db=Depends(connection)):
        _require(user)
        _author_lock(db, user.id)
        _validate_session(db, user)
        result = _attempt(db, request_id, user.id)
        if result["status"] == "draft":
            db.execute(text("""
                INSERT INTO zrd_extensions.upload_cancellations(upload_id,owner_id)
                VALUES(:id,:uid) ON CONFLICT(upload_id) DO NOTHING
            """), {"id":result["upload_id"], "uid":user.id})
            result["status"] = "cancelled"
        return result

    @api.put("/uploads/{upload_id}/audio")
    def submit(upload_id: UUID, request: Request, user=Depends(session), db=Depends(connection)):
        _require(user)
        row = db.execute(text("""
            SELECT * FROM live_uploads WHERE upload_id=:id AND owner_id=:uid
        """), {"id": upload_id, "uid": user.id}).mappings().first()
        if row is None:
            raise HTTPException(404, "not_found")
        if row.status == "draft" and _cancelled(db, upload_id, user.id):
            raise HTTPException(409, "upload_cancelled")
        if row.status != "draft":
            if row.status in {"processing", "uncertain"}:
                raise HTTPException(409, "upload_" + row.status)
            return _receipt(db, upload_id, user.id)
        from .profession import require_profile
        require_profile(db, user.id)
        ai_labels.before_audio(db, upload_id, require_pair=require_pair)
        policy = current(db).settings["uploads"]
        if request.headers.get("content-type") != "audio/mpeg":
            raise HTTPException(415, "invalid_format")
        size = request.headers.get("content-length")
        if size and (not size.isdecimal() or len(size) > 10 or int(size) > policy["max_file_bytes"]):
            raise HTTPException(413, "too_large")
        channel, name = _storage()
        metadata = {k: row[k] for k in ("artist", "title", "genre", "style")}
        card, cover = studio.tags_for(db, row, metadata)
        scope = material_rights.parse(db,request,card)
        previous_track = UUID(card["previous_track"]) if card.get("previous_track") else None
        if previous_track and not studio.versions_enabled(db):
            raise HTTPException(409, "version_migration")
        engine = db.engine
        db.commit()
        track = previous_track or uuid4()
        version = uuid4().hex
        metadata.update(track_id=str(track), version_id=version)
        if not workers.acquire(blocking=False):
            raise HTTPException(429, "slow_down")
        try:
            jpeg = artwork.read(cover, kind="cover", jpeg=True) if cover else None
            from . import moments
            with prepare_track(_chunks(request), policy, metadata, cover_jpeg=jpeg) as item:
                peaks = moments.amplitudes(item.path)
                # A crash after the commit cannot cause a second send, even with a new UUID.
                _claim(engine, user, row, item, policy, version=version, scope=scope, cover=cover,
                       previous_track=previous_track)
                try:
                    with TelegramStorage(bot_token, channel, username=name) as storage:
                        ref = storage.put(item.path, str(upload_id))
                    if (ref.size != item.size_bytes or ref.sha256 != item.sha256
                            or ref.chat_id != channel or not ref.file_unique_id):
                        raise StorageError("integrity")
                    with engine.begin() as writer:
                        _save(writer, row, track, version, ref, card)
                        moments.remember(writer, version, peaks)
                        return _receipt(writer, upload_id, user.id)
                except (StorageError, OSError, IntegrityError):
                    with engine.begin() as writer:
                        writer.execute(text("""
                            UPDATE live_uploads SET status='uncertain'
                            WHERE upload_id=:id AND status='processing'
                        """), {"id": upload_id})
                    raise HTTPException(503, "upload_uncertain") from None
        except ClientDisconnect:
            raise HTTPException(400, "upload_interrupted") from None
        except AudioError as exc:
            code = {"too_large": 413, "storage_too_large": 413, "cache_full": 503,
                    "media_unavailable": 503, "fingerprint_unavailable": 503}.get(exc.code, 422)
            raise HTTPException(code, exc.code) from None
        finally:
            workers.release()

    @api.get("/uploads/moderation")
    def author_moderation(upload_id: UUID | None = None, user=Depends(session), db=Depends(connection)):
        _require(user)
        if not moderation_messages.active(db):
            raise HTTPException(404, "not_found")
        rows = db.execute(published(db, """
            SELECT u.upload_id,u.artist,u.title,u.status FROM live_uploads u
            LEFT JOIN LATERAL (
                SELECT sequence FROM zrd_extensions.moderation_messages WHERE upload_id=u.upload_id
                ORDER BY sequence DESC LIMIT 1
            ) e ON true
            WHERE u.owner_id=:uid AND u.status IN ('pending','approved','rejected')
              AND ((CAST(:focus AS uuid) IS NULL AND e.sequence IS NOT NULL) OR u.upload_id=:focus)
            ORDER BY e.sequence DESC LIMIT 50
        """), {"uid": user.id, "focus": upload_id}).mappings().all()
        messages = moderation_messages.history(db, [row.upload_id for row in rows])
        return {"items": [{**row, "messages": messages.get(row.upload_id, [])} for row in rows]}

    @api.post("/uploads/{upload_id}/clarification")
    def answer_clarification(upload_id: UUID, body: ClarificationAnswer, request: Request,
                             user=Depends(session), db=Depends(connection)):
        _require(user)
        if not moderation_messages.active(db):
            raise HTTPException(404, "not_found")
        row = db.execute(text("""
            SELECT status FROM live_uploads WHERE upload_id=:id AND owner_id=:uid FOR UPDATE
        """), {"id": upload_id, "uid": user.id}).first()
        if not row:
            raise HTTPException(404, "not_found")
        if moderation_messages.replay(
            db, user.id, upload_id, body.request_id, "answer", body.message, body.reply_to
        ):
            return {"status": "answered"}
        latest = moderation_messages.latest(db, upload_id)
        if row.status != "pending" or latest is None or (
            latest.id, latest.kind
        ) != (body.reply_to, "clarification"):
            raise HTTPException(409, "clarification_closed")
        moderation_messages.add(
            db, user.id, upload_id, body.request_id, "answer", body.message, body.reply_to
        )
        studio.audit(db, request, user, "tracks.clarification_answer", upload_id,
                     {"message_id": str(body.request_id), "reply_to": str(body.reply_to)})
        return {"status": "answered"}

    @api.get("/moderation/tracks")
    def moderation(upload_id: UUID | None = None, user=Depends(session), db=Depends(connection)):
        _require(user, review=True)
        rows = db.execute(published(db, """
            SELECT u.upload_id,u.artist,u.title,u.genre,u.style,u.status,v.size_bytes,
                   u.duration_seconds,u.owner_id=:uid AS self
              FROM live_uploads u JOIN track_versions v USING(track_version_id)
             WHERE u.status IN ('pending','approved','rejected')
               AND (CAST(:focus AS uuid) IS NULL OR u.upload_id=:focus)
             ORDER BY (u.status='pending') DESC,u.created_at DESC LIMIT 100
        """), {"uid": user.id, "focus": upload_id}).mappings().all()
        if studio.active(db):
            extra = db.execute(published(db, """
                SELECT u.upload_id,u.track_version_id,u.rights_music,u.rights_radio,u.owner_id,
                       v.version_no,v.broadcast_allowed,a.name AS author,d.details
                FROM live_uploads u JOIN track_versions v USING(track_version_id)
                LEFT JOIN artist_profiles a ON a.user_id=u.owner_id
                LEFT JOIN zrd_extensions.upload_details d USING(upload_id)
                WHERE u.upload_id=ANY(:ids)
            """), {"ids": [r.upload_id for r in rows]}).mappings()
            lookup = {r.upload_id: r for r in extra}
            rows = ai_labels.decorate_review(db, [{**row, **lookup[row.upload_id]} for row in rows])
        if not moderation_messages.active(db):
            return {"items": rows}
        messages = moderation_messages.history(db, [row["upload_id"] for row in rows])
        return {"moderation_messages": True, "items": [
            {**row, "messages": messages.get(row["upload_id"], [])} for row in rows
        ]}

    @api.get("/moderation/tracks/{upload_id}/audio")
    def review_audio(upload_id: UUID, user=Depends(session), db=Depends(connection)):
        _require(user, review=True)
        receipt = published(db, """
            SELECT v.bot_id,v.chat_id,v.telegram_message_id,v.telegram_file_id,
                   v.telegram_file_unique_id,v.size_bytes,v.sha256
            FROM live_uploads u JOIN track_versions v USING(track_version_id)
            WHERE u.upload_id=:id AND u.status='pending' AND v.withdrawn_at IS NULL
        """)
        row = db.execute(receipt, {"id": upload_id}).first()
        if row is None:
            raise HTTPException(404, "not_found")
        engine = db.engine
        db.commit()
        try:
            data = previews.load(MediaRef(*row), bot_token, _storage()[0])
        except (StorageError, AudioError, OSError):
            raise HTTPException(503, "media_unavailable") from None
        with engine.begin() as check:
            _validate_session(check, user)
            if check.execute(receipt, {"id": upload_id}).first() != row:
                raise HTTPException(409, "reviewed")
        return Response(data, media_type="audio/mpeg")

    @api.post("/moderation/tracks/{upload_id}")
    def review(upload_id: UUID, body: Review, request: Request,
               user=Depends(session), db=Depends(connection)):
        _require(user, review=True)
        row = db.execute(text("""
            SELECT * FROM live_uploads WHERE upload_id=:id FOR UPDATE
        """), {"id": upload_id}).mappings().first()
        if not row or row.status not in {"pending", "approved", "rejected"}:
            raise HTTPException(404, "not_found")
        extended = moderation_messages.active(db)
        if body.decision == "clarification" and not extended:
            raise HTTPException(503, "moderation_unavailable")
        if extended and body.decision in {"clarification", "rejected"} and moderation_messages.replay(
            db, user.id, upload_id, body.request_id, body.decision, body.message
        ):
            return {"status": body.decision}
        if row.status == body.decision:
            return {"status": row.status}
        if row.status != "pending":
            raise HTTPException(409, "reviewed")
        if extended:
            latest = moderation_messages.latest(db, upload_id)
            if latest and latest.kind == "clarification":
                raise HTTPException(409, "clarification_pending")
            if body.decision in {"clarification", "rejected"}:
                moderation_messages.add(
                    db, user.id, upload_id, body.request_id, body.decision, body.message
                )
        if body.decision == "clarification":
            studio.audit(db, request, user, "tracks.clarification", upload_id,
                         {"message_id": str(body.request_id)})
            return {"status": body.decision}
        queue_before = None
        if body.decision == "approved":
            _author_lock(db, row.owner_id)
            if body.broadcast:
                queue_before = _queued_for_author(db, row.owner_id)
            if not db.scalar(text("""
                UPDATE track_versions SET approved_at=clock_timestamp(),broadcast_allowed=:broadcast
                WHERE track_version_id=:version AND approved_at IS NULL AND withdrawn_at IS NULL
                RETURNING true
            """), {"version": row.track_version_id, "broadcast": ai_labels.set_permission(
                    db, row.track_version_id, body.broadcast)}):
                raise HTTPException(409, "reviewed")
        db.execute(text("""
            UPDATE live_uploads SET status=:decision,reviewed_at=clock_timestamp(),reviewer_id=:uid
            WHERE upload_id=:id
        """), {"decision": body.decision, "id": upload_id, "uid": user.id})
        _check_queue(db, row.owner_id, queue_before)
        db.execute(text("""
            INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
            VALUES (:actor,'tracks.review',:id,CAST(:diff AS jsonb),'Manual review',:req)
        """), dict(actor=user.id, id=upload_id, req=request.state.rid,
                   diff=json.dumps({"status": ["pending", body.decision],
                                    "broadcast": body.broadcast and body.decision == "approved",
                                    **({"message_id": str(body.request_id)}
                                       if extended and body.decision == "rejected" else {})})))
        return {"status": body.decision}

    @api.put("/moderation/tracks/{upload_id}/broadcast")
    def permit(upload_id: UUID, body: Broadcast, request: Request,
               user=Depends(session), db=Depends(connection)):
        _require(user, review=True)
        row = db.execute(text("""
            SELECT u.owner_id,u.track_version_id,v.broadcast_allowed FROM live_uploads u
            JOIN track_versions v USING(track_version_id)
            WHERE u.upload_id=:id AND u.status='approved' AND u.rights_music AND u.rights_radio
              AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL FOR UPDATE OF u
        """), {"id": upload_id}).first()
        if not row:
            raise HTTPException(404, "not_found")
        if body.enabled and broadcast_rights.withdrawn(db, row.track_version_id):
            raise HTTPException(409, "broadcast_withdrawn")
        previous = ai_labels.broadcast(db, row.track_version_id, row.broadcast_allowed)
        if previous == body.enabled:
            return body
        _author_lock(db, row.owner_id)
        queue_before = _queued_for_author(db, row.owner_id) if body.enabled else None
        db.execute(text("""
            UPDATE track_versions SET broadcast_allowed=:flag WHERE track_version_id=:id
        """), {"id": row.track_version_id, "flag": ai_labels.set_permission(db,row.track_version_id,body.enabled)})
        _check_queue(db, row.owner_id, queue_before)
        studio.audit(db, request, user, "music.broadcast", upload_id,
                     {"broadcast": [previous, body.enabled]})
        return body
