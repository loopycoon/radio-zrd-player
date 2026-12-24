"""Private inspection of regenerated ID3. This service never replaces a published asset."""
from base64 import b64encode
from dataclasses import dataclass
from hashlib import sha256
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Response
from pydantic import Field, StrictBool, StringConstraints
from sqlalchemy import text

from services.bot.storage import GET_FILE_MAX_BYTES, MediaRef, StorageError
from services.worker.audio import AudioError, _syncsafe
from services.worker.tags import MAX_ID3_PAYLOAD, _text, prepare_track

from . import studio
from .access import allowed
from .feedback import Identifier
from .preview import PreviewPool
from .settings import current

Digest = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Cover = UUID | Literal["standard"]
LIMITS = ("format", "bitrate_mode", "bitrate_kbps", "channels", "sample_rates_hz",
          "max_duration_seconds", "max_file_bytes", "max_storage_bytes")
MODE = "preview_only"


class Edit(studio.Fields):
    expected_sha256: Digest
    title: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=1000)
    cover: Cover | None = None
    rights_cover: StrictBool = False


@dataclass(frozen=True)
class Source:
    ref: MediaRef
    track: UUID
    title: str
    artist: str
    genre: str
    style: str
    details: dict
    original_cover: str | None
    cover: MediaRef | Literal["standard"] | None
    limits: dict
    audio_sha256: str | None = None


def _session(db, user):
    if not user.city_id:
        raise HTTPException(403, "city_required")
    if not db.scalar(text("""
        SELECT true FROM sessions WHERE digest=:digest AND user_id=:uid AND membership_verified
            AND expires_at>clock_timestamp()
    """), {"digest":user.digest, "uid":user.id}):
        raise HTTPException(401, "invalid_session")


def _source(db, user, version, selected=None, *, review_author=None):
    """Read the immutable original receipt, never the published revision overlay.

    Staff may inspect only the author derived from a queued revision on the server.
    """
    _session(db, user)
    owner = user.id
    if review_author is not None:
        role = db.scalar(text("SELECT role FROM users WHERE id=:uid AND city_id IS NOT NULL FOR SHARE"),
                         {"uid":user.id})
        if not allowed(role, "tracks") or review_author == user.id:
            raise HTTPException(403, "forbidden")
        owner = review_author
    settings = current(db).settings
    if not studio.active(db) or not settings["feature_flags"].get("artist_music", True):
        raise HTTPException(503, "retag_unavailable")
    row = db.execute(text("""
        SELECT v.track_id,v.bot_id,v.chat_id,v.telegram_message_id,v.telegram_file_id,
               v.telegram_file_unique_id,v.size_bytes,v.sha256,v.title,v.genre,v.style,
               u.artist,d.details,d.cover AS image_id,u.audio_sha256
        FROM track_versions v
        JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
        JOIN live_uploads u ON u.track_version_id=v.track_version_id AND u.owner_id=v.owner_id
                            AND u.track_id=v.track_id
        LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
        WHERE v.track_version_id=:version AND v.owner_id=:uid AND v.approved_at IS NOT NULL
          AND v.withdrawn_at IS NULL AND u.status='approved' AND u.rights_music AND u.rights_radio
    """), {"version":version, "uid":owner}).first()
    if row is None or not row.telegram_file_id:
        raise HTTPException(404, "preview_unavailable")
    ref = MediaRef(*row[1:8])
    if not ref.size or not 0 < ref.size <= GET_FILE_MAX_BYTES or not ref.sha256 or not ref.file_unique_id:
        raise HTTPException(503, "media_unavailable")
    details = row.details or {}
    original = "standard" if details.get("cover") == "standard" else str(row.image_id) if row.image_id else None
    chosen = selected if selected is not None else (original if original == "standard" else row.image_id)
    if chosen is None or chosen == "standard":
        cover = chosen
    else:
        receipt = db.execute(text("""
            SELECT bot_id,chat_id,message_id,file_id,file_unique_id,size_bytes,sha256
            FROM zrd_extensions.artwork WHERE id=:id AND owner_id=:uid AND kind='cover' AND state='ready'
        """), {"uid":owner, "id":chosen}).first()
        if not receipt:
            raise HTTPException(422, "invalid_cover")
        cover = MediaRef(*receipt)
    return Source(ref, row.track_id, row.title, row.artist, row.genre, row.style, details,
                  original, cover, {k:settings["uploads"][k] for k in LIMITS}, row.audio_sha256)


def _tag_text(value):
    return value.decode("utf-16").rstrip("\0")


def inspect_written_tag(path):
    """Read the actual generated v2.3 frames. The MP3 body never leaves the API."""
    try:
        with path.open("rb") as media:
            header = media.read(10)
            if len(header) != 10 or header[:6] != b"ID3\x03\0\0":
                raise AudioError("invalid_metadata")
            size = _syncsafe(header[6:])
            if not 0 < size <= MAX_ID3_PAYLOAD:
                raise AudioError("invalid_metadata")
            frames = media.read(size)
        if len(frames) != size:
            raise AudioError("invalid_metadata")
        fields, cover = [], None
        offset = 0
        while offset < size:
            name = frames[offset:offset+4].decode("ascii")
            length = int.from_bytes(frames[offset+4:offset+8], "big")
            start = offset + 10
            end = start + length
            if length < 1 or end > size or frames[offset+8:start] != b"\0\0":
                raise AudioError("invalid_metadata")
            value = frames[start:end]
            offset = end
            if name == "APIC":
                marker = b"\0image/jpeg\0\x03\0"
                if cover is not None or not value.startswith(marker):
                    raise AudioError("invalid_cover")
                jpeg = value[len(marker):]
                cover = {"mime":"image/jpeg","base64":b64encode(jpeg).decode("ascii"),
                         "size_bytes":len(jpeg),"sha256":sha256(jpeg).hexdigest()}
            elif name == "WXXX" and value.startswith(b"\x01"):
                boundary = next(i for i in range(1, len(value)-1, 2) if value[i:i+2] == b"\0\0")
                fields.append({"frame":name,"label":_tag_text(value[1:boundary]),
                               "value":value[boundary+2:].decode("ascii")})
            elif name.startswith("T") and value.startswith(b"\x01"):
                decoded = _tag_text(value[1:])
                label, content = decoded.split("\0", 1) if name == "TXXX" else (name, decoded)
                fields.append({"frame":name,"label":label,"value":content.lstrip("\ufeff")})
            else:
                raise AudioError("invalid_metadata")
    except AudioError:
        raise
    except (UnicodeError, ValueError, StopIteration):
        raise AudioError("invalid_metadata") from None
    return fields, cover


class Retag:
    """One bounded preparation, with both audio and the source receipt independently checked."""

    def __init__(self, bot_token, artwork):
        self.bot_token = bot_token
        self.artwork = artwork
        self.downloads = PreviewPool()
        self.slots = BoundedSemaphore(2)

    def prepare(self, db, user, version, edit, *, card_tags=None, verify_card=None, review_author=None):
        source = _source(db, user, version, edit.cover, review_author=review_author)
        if source.ref.sha256 != edit.expected_sha256:
            raise HTTPException(409, "retag_stale")
        if card_tags is None and edit.cover is not None and edit.cover != "standard" and not edit.rights_cover:
            raise HTTPException(422, "rights_required")
        from .uploads import _storage
        channel, _ = _storage()
        if not self.slots.acquire(blocking=False):
            raise HTTPException(429, "slow_down")
        engine = db.engine
        try:
            db.commit()
            try:
                original = self.downloads.load(source.ref, self.bot_token, channel)
            except AudioError:
                raise HTTPException(503, "media_unavailable") from None
            if len(original) != source.ref.size or sha256(original).hexdigest() != source.ref.sha256:
                raise StorageError("integrity")
            tags = {"artist":source.artist, "title":edit.title or source.title, "genre":source.genre,
                    "style":source.style, "track_id":str(source.track), "version_id":version}
            if card_tags is not None:
                tags.update(card_tags)
            elif source.details:
                details = dict(source.details)
                if edit.description is not None:
                    details["description"] = edit.description
                tags.update(studio.sound_tags(details, source.artist))
            elif edit.description:
                tags["description"] = edit.description.replace("\n", " ")
            jpeg = self.artwork.read(source.cover, kind="cover", jpeg=True) if source.cover else None
            with prepare_track((original,), source.limits, tags, jpeg,
                               allow_missing_genre_style=card_tags is not None) as prepared:
                if (prepared.source_sha256 != source.ref.sha256 or
                        source.audio_sha256 and prepared.audio_sha256 != source.audio_sha256):
                    raise StorageError("integrity")
                try:
                    from .retag_storage import verified_tags
                    fields, cover = verified_tags(prepared, tags, jpeg)
                except AudioError:
                    raise HTTPException(503, "retag_unavailable") from None
                report = {"mode":MODE, "storage_replace_available":False, "mpeg_unchanged":True,
                          "source_sha256":prepared.source_sha256, "prepared_sha256":prepared.sha256,
                          "mpeg_sha256":prepared.audio_sha256, "size_bytes":prepared.size_bytes,
                          "duration_seconds":prepared.duration_seconds, "fields":fields,
                          "cover":cover}
            with engine.connect() as verify:
                if verify_card is not None:
                    verify_card(verify)
                if _source(verify, user, version, edit.cover, review_author=review_author) != source:
                    raise HTTPException(409, "retag_stale")
            if _storage()[0] != channel:
                raise HTTPException(409, "retag_stale")
            return report
        except (StorageError, OSError):
            raise HTTPException(503, "media_unavailable") from None
        except AudioError as error:
            code = 413 if error.code in {"too_large", "storage_too_large"} else (
                503 if error.code in {"cache_full", "media_unavailable", "fingerprint_unavailable"} else 422)
            raise HTTPException(code, error.code) from None
        finally:
            self.slots.release()


def attach(api, connection, session, bot_token, artwork):
    from . import track_edits
    service = Retag(bot_token, artwork)
    track_edits.attach(api, connection, session, service)

    @api.get("/studio/retag/{version}")
    def ready(version: Identifier, response: Response, user=Depends(session), db=Depends(connection)):
        source = _source(db, user, version)
        try:
            _text(source.title)
            if description := source.details.get("description"):
                _text(description.replace("\n", " "))
        except AudioError:
            raise HTTPException(422, "invalid_metadata") from None
        covers = db.execute(text("""
            SELECT id,width,height,created_at FROM zrd_extensions.artwork
            WHERE owner_id=:uid AND kind='cover' AND state='ready'
            ORDER BY created_at DESC,id LIMIT 20
        """), {"uid":user.id}).mappings().all()
        response.headers["Cache-Control"] = "private, no-store"
        return {"sha256":source.ref.sha256,"title":source.title,
                "description":source.details.get("description",""), "cover":source.original_cover,
                "covers":covers,"mode":MODE,"storage_replace_available":False}

    @api.post("/studio/retag/{version}/preview")
    def preview(version: Identifier, body: Edit, response: Response,
                user=Depends(session), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        return service.prepare(db, user, version, body)
