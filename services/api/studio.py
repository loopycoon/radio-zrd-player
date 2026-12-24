"""Metadata, artwork and profile fields attached to existing identities and receipts."""
from base64 import b64encode
from collections import OrderedDict
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock
from time import monotonic
import json
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import (BaseModel, ConfigDict, Field, StrictBool, StringConstraints,
                      model_validator)
from sqlalchemy import text

from services.bot.storage import MediaRef, StorageError, TelegramStorage
from services.worker.artwork import IMAGE_CODECS, InvalidImage, process, standard, variant
from services.worker.tags import AudioError, _text
from .publication_read import published
from .access import allowed
from .music import external
from .preview import PreviewPool
from .settings import community_limit, current, image_policy

KEYS = [n + suffix for suffix in ("", "m")
        for n in ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")]
Word = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Labels = Annotated[list[Word], Field(max_length=12)]
Credit = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256)]
Tempo = Annotated[float, Field(gt=0, le=999, strict=True, allow_inf_nan=False)]


def active(db):
    return db.scalar(text("""
        SELECT EXISTS(SELECT FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname='zrd_extensions' AND c.relname='upload_details' AND c.relkind='r')
    """))


def versions_enabled(db):
    return db.scalar(text("""
        WITH track_indexes AS (
            SELECT i.indexrelid,i.indisunique,i.indisvalid,i.indpred
            FROM pg_index i JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=i.indkey[0]
            WHERE i.indrelid='live_uploads'::regclass AND a.attname='track_id' AND i.indnkeyatts=1
        )
        SELECT EXISTS(SELECT FROM track_indexes WHERE indexrelid=to_regclass('uploads_by_track')
                      AND indisvalid AND NOT indisunique AND indpred IS NULL)
           AND NOT EXISTS(SELECT FROM track_indexes WHERE indisunique)
    """))


def previous_recording(db, uid, track):
    row = db.execute(published(db, """
        SELECT t.id,v.title,v.genre,v.style,v.version_no,coalesce(u.artist,a.name,'') AS artist
        FROM tracks t JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
        LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id AND u.owner_id=t.owner_id
             AND u.track_id=t.id
        LEFT JOIN artist_profiles a ON a.user_id=t.owner_id
        WHERE t.id=:track AND t.owner_id=:uid AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
        ORDER BY v.version_no DESC LIMIT 1
    """), {"uid": uid, "track": track}).mappings().first()
    if row is None:
        raise HTTPException(404, "track_missing")
    return dict(row)


def vocabulary(db):
    return dict(db.execute(text("""
        SELECT revision,genres,styles FROM zrd_extensions.vocabulary ORDER BY revision DESC LIMIT 1
    """)).mappings().one())


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @model_validator(mode="after")
    def clean(self):
        for value in self.__dict__.values():
            if isinstance(value, list) and len({x.casefold() for x in value}) != len(value):
                raise ValueError("duplicate")
            for s in value if isinstance(value, list) else [value]:
                if isinstance(s, str) and s:
                    try:
                        _text(s.replace("\n", " "))
                    except AudioError:
                        raise ValueError("private data") from None
        return self


class ContributorLinks(Fields):
    vk: Credit | None = None
    telegram: Credit | None = None
    website: Credit | None = None
    other: list[Credit] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def public_urls(self):
        from urllib.parse import urlsplit

        for field, hosts in (("vk", {"vk.com", "vk.ru"}), ("telegram", {"t.me", "telegram.me", "telegram.dog"})):
            value = getattr(self, field)
            if value and urlsplit(external(value)).hostname not in hosts:
                raise ValueError("invalid_contributor_link")
        for value in ([self.website] if self.website else []) + self.other:
            external(value)
        return self


class Contributor(Fields):
    name: Credit
    links: ContributorLinks = Field(default_factory=ContributorLinks)


class Contributors(BaseModel):
    model_config = ConfigDict(extra="forbid")
    composers: list[Contributor] = Field(min_length=1, max_length=8)
    lyricists: list[Contributor] = Field(max_length=8)
    performers: list[Contributor] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def unique_names(self):
        for group in (self.composers, self.lyricists, self.performers):
            if len({member.name.casefold() for member in group}) != len(group):
                raise ValueError("duplicate_contributor")
        return self


NOTATION = re.compile(r"[A-G][#b]?m?")
CAMELOT = re.compile(r"(?:[1-9]|1[0-2])[AB]")


class Metadata(Fields):
    city: str = Field(min_length=1, max_length=128)
    genres: Labels = Field(min_length=1)
    styles: Labels = Field(min_length=1)
    subgenres: Labels = []
    tags: Labels = []
    description: str = Field(default="", max_length=1000)
    bpm: Tempo | None
    bpm_state: Literal["known", "unknown", "not_applicable"] | None = None
    key: Word | None
    key_mode: Literal["notation", "camelot", "manual", "unknown", "not_applicable"] | None = None
    instrumental: StrictBool
    released: StrictBool
    album: str = Field(default="", max_length=160)
    release_date: date | None = None
    links: list[Credit] = Field(default=[], max_length=8)
    composer: Credit | None = None
    lyricist: Credit | None = None
    credits: Contributors | None = None
    cover: UUID | Literal["standard"]
    rights_cover: StrictBool
    previous_track: UUID | None = None

    @model_validator(mode="after")
    def requirements(self):
        if self.bpm_state is not None and (self.bpm is not None) != (self.bpm_state == "known"):
            raise ValueError("bpm")
        if self.key_mode in ("unknown", "not_applicable") and self.key is not None:
            raise ValueError("key")
        if self.key_mode in ("notation", "camelot", "manual") and self.key is None:
            raise ValueError("key")
        if self.key_mode == "notation" and not NOTATION.fullmatch(self.key):
            raise ValueError("key")
        if self.key_mode == "camelot" and not CAMELOT.fullmatch(self.key):
            raise ValueError("key")
        if self.key_mode is None and self.key is not None and self.key not in KEYS:
            raise ValueError("key")
        if self.credits:
            composer = self.credits.composers[0].name
            lyricist = self.credits.lyricists[0].name if self.credits.lyricists else None
            if self.composer not in (None, composer) or self.lyricist not in (None, lyricist):
                raise ValueError("credits")
            # Keep the existing summary fields readable by older application releases.
            self.composer, self.lyricist = composer, lyricist
        if not self.composer or self.instrumental != (self.lyricist is None) or not self.rights_cover:
            raise ValueError("credits")
        if not self.released and self.release_date:
            raise ValueError("release")
        for url in self.links:
            external(url)
        return self

    def stored(self):
        data = self.model_dump(mode="json")
        # A retry from an older client must still match its original stored draft.
        if not data.get("subgenres"):
            data.pop("subgenres",None)
        for field in ("bpm_state", "key_mode", "credits"):
            if data[field] is None:
                del data[field]
        return data


class Profile(Fields):
    name: str = Field(min_length=1, max_length=160)
    bio: str = Field(default="", max_length=1000)
    genres: Labels = []
    styles: Labels = []
    telegram: str = Field(default="", max_length=256)
    vk: str = Field(default="", max_length=256)
    other: list[Credit] = Field(default=[], max_length=8)
    public_city: StrictBool = False
    avatar: UUID | None = None
    profile_cover: UUID | None = None
    public_cover: StrictBool = False

    @model_validator(mode="after")
    def urls(self):
        from urllib.parse import urlsplit
        for url, hosts in [(self.telegram, ("t.me",)), (self.vk, ("vk.com", "vk.ru"))]:
            if url and urlsplit(external(url)).hostname not in hosts:
                raise ValueError("social")
        for url in self.other:
            external(url)
        return self


class Dictionary(Fields):
    revision: int = Field(ge=1)
    genres: list[Word] = Field(min_length=1, max_length=200)
    styles: list[Word] = Field(min_length=1, max_length=200)


class Case(Fields):
    kind: Literal["originals", "complaint"]
    reason: Credit


def _artwork_table(kind):
    # Older releases only query artwork with their broader staff review access.
    return {"profile":"zrd_extensions.profile_artwork", "project":"zrd_extensions.project_artwork"}.get(
        kind, "zrd_extensions.artwork")


def require_art(db, uid, image, kind):
    if image and not db.scalar(text(f"""
        SELECT true FROM {_artwork_table(kind)} WHERE owner_id=:uid AND id=:id AND kind=:kind AND state='ready'
    """), {"uid": uid, "id": image, "kind": kind}):
        raise HTTPException(422, "invalid_cover")


def submit_details(db, row, body, *, new=False):
    if not active(db):
        if body.details:
            raise HTTPException(503, "studio_unavailable")
        return
    meta = body.details
    details = meta.stored() if meta else None
    previous = db.scalar(text("SELECT details FROM zrd_extensions.upload_details WHERE upload_id=:id"),
                         {"id": row.upload_id})
    if previous is not None:
        if previous != details:
            raise HTTPException(409, "request_conflict")
        return
    if not meta and not new:
        return  # A draft created by the previous API can still be uploaded.
    if not meta or body.genre != meta.genres[0] or body.style != meta.styles[0]:
        raise HTTPException(422, "invalid_metadata")
    if meta.previous_track:
        if not versions_enabled(db):
            raise HTTPException(409, "version_migration")
        previous_recording(db, row.owner_id, meta.previous_track)
    cover = None if meta.cover == "standard" else meta.cover
    require_art(db, row.owner_id, cover, "cover")
    db.execute(text("""
        INSERT INTO zrd_extensions.upload_details(upload_id,details,cover)
        VALUES(:id,CAST(:body AS jsonb),:cover)
    """), {"id": row.upload_id, "body": json.dumps(details), "cover": cover})


def tags_for(db, row, tags):
    if not active(db):
        return {}, None
    data = db.execute(text("""
        SELECT d.details,a.kind,a.bot_id,a.chat_id,a.message_id,a.file_id,a.file_unique_id,
               a.size_bytes,a.sha256 FROM zrd_extensions.upload_details d
        LEFT JOIN zrd_extensions.artwork a ON a.id=d.cover AND a.owner_id=:uid AND a.kind='cover' AND a.state='ready'
        WHERE d.upload_id=:id
    """), {"uid": row.owner_id, "id": row.upload_id}).first()
    if not data:
        return {}, None
    m = data.details
    audio_metadata = sound_tags(m, tags["artist"])
    tags.update(audio_metadata)
    card = {**m, "key": audio_metadata.get("key")}
    if m["cover"] == "standard":
        return card, "standard"
    if data.kind != "cover":
        raise HTTPException(422, "invalid_cover")
    return card, MediaRef(*tuple(data)[2:])


CAMELOT_KEYS = (
    ("Abm", "B"), ("Ebm", "F#"), ("Bbm", "C#"), ("Fm", "Ab"),
    ("Cm", "Eb"), ("Gm", "Bb"), ("Dm", "F"), ("Am", "C"),
    ("Em", "G"), ("Bm", "D"), ("F#m", "A"), ("C#m", "E"),
)


def sound_tags(details, artist):
    bpm = details["bpm"]
    key = details["key"]
    mode = details.get("key_mode")
    tags = dict(
        genre=", ".join(details["genres"]), style=", ".join(details["styles"]),
        composer=details["composer"], lyricist=details["lyricist"], city=details["city"],
        album=details["album"], tags=", ".join(details["tags"]), links=" ".join(details["links"]),
        description=details["description"].replace("\n", " "), release_date=details["release_date"],
        release_status="released" if details["released"] else "unreleased",
        instrumental="yes" if details["instrumental"] else "no",
    )
    if bpm is not None:
        tags["bpm"] = format(bpm, ".0f") if bpm >= 1 else None
        if bpm != round(bpm):
            tags["bpm_exact"] = format(bpm, ".12g")
    if key is not None:
        if mode == "camelot":
            tags["camelot"] = key
            tags["key"] = CAMELOT_KEYS[int(key[:-1]) - 1][key[-1] == "B"]
        elif mode == "manual" and not NOTATION.fullmatch(key):
            tags["key_manual"] = key
        else:
            tags["key"] = key
    credits = details.get("credits")
    if not credits:
        return tags
    for role, field, link_field in (
        ("composers", "composer", "composer_links"),
        ("lyricists", "lyricist", "lyricist_links"),
        ("performers", "artist", "performer_links"),
    ):
        names = [entry["name"] for entry in credits[role]]
        if role == "performers" and artist.casefold() not in {name.casefold() for name in names}:
            names.insert(0, artist)
        tags[field] = "/".join(names)
        urls = []
        for person in credits[role]:
            links = person["links"]
            values = [(kind, links[kind]) for kind in ("vk", "telegram", "website") if links[kind]]
            values.extend((f"other {index}", url) for index, url in enumerate(links["other"], start=1))
            urls.extend((f'{person["name"]} {kind}', url) for kind, url in values)
        tags[link_field] = urls
    return tags


class ImageStorage(TelegramStorage):
    _name = "artwork.webp"


class Artwork:
    def __init__(self, token):
        self.token = token
        self.pool = PreviewPool()
        self.slots = BoundedSemaphore(2)
        self.cache = OrderedDict()
        self.cache_lock = Lock()

    def read(self, ref, *, kind, large=False, jpeg=False, policy=None):
        if ref == "standard":
            pic = standard(policy)
            return pic.jpeg if jpeg else pic.main if large else pic.thumb
        from .uploads import _storage
        channel, _ = _storage()
        key = (ref, channel, large, jpeg, policy)
        now = monotonic()
        with self.cache_lock:
            while self.cache and next(iter(self.cache.values()))[0] <= now:
                self.cache.popitem(last=False)
            if key in self.cache:
                return self.cache[key][1]
        if not self.slots.acquire(blocking=False):
            raise HTTPException(429, "slow_down")
        try:
            data = self.pool.load(ref, self.token, channel)
            result = data if large else variant(data, kind, jpeg=jpeg, policy=policy)
            with self.cache_lock:
                self.cache.pop(key, None)
                self.cache[key] = (monotonic() + 60, result)
                if len(self.cache) > 24:
                    self.cache.popitem(last=False)
            return result
        except (StorageError, AudioError, OSError, InvalidImage):
            raise HTTPException(503, "media_unavailable") from None
        finally:
            self.slots.release()

    def save(self, data, key, *, channel, username):
        with TemporaryDirectory() as work:
            path = Path(work) / "artwork.webp"
            with open(path, "xb", opener=_private) as image:
                image.write(data)
            with ImageStorage(self.token, channel, username=username) as provider:
                ref = provider.put(path, str(key))
        if (ref.size != len(data) or ref.sha256 != sha256(data).hexdigest()
                or ref.chat_id != channel or not ref.file_unique_id):
            raise StorageError("integrity")
        return ref


def _private(path, flags):
    import os
    return os.open(path, flags, 0o600)


def artist_details(db, uid, mine=False):
    if not active(db):
        return {}
    row = db.execute(text("""
        SELECT a.info,a.avatar,a.profile_cover,a.public_cover,c.canonical_name AS city FROM users u
        LEFT JOIN cities c ON c.id=u.city_id
        LEFT JOIN zrd_extensions.artist_details a ON a.user_id=u.id WHERE u.id=:uid
    """), {"uid": uid}).one()
    info = row.info or {}
    return {**info, "avatar": row.avatar, "city": row.city if mine or info.get("public_city") else None,
            "profile_cover": row.profile_cover if mine or row.public_cover else None,
            "public_cover": bool(row.public_cover)}


def persist_profile(db, uid, body, stage_name=None):
    db.execute(text("""
        INSERT INTO artist_profiles(user_id,name) VALUES(:id,:name)
        ON CONFLICT(user_id) DO UPDATE SET name=excluded.name
    """), {"id": uid, "name": stage_name or body.name})
    db.execute(text("""
        INSERT INTO zrd_extensions.artist_details(user_id,info,avatar,profile_cover,public_cover)
         VALUES(:id,CAST(:info AS jsonb),:avatar,:profile_cover,:public_cover) ON CONFLICT(user_id)
         DO UPDATE SET info=excluded.info,avatar=excluded.avatar,
                       profile_cover=excluded.profile_cover,public_cover=excluded.public_cover
    """), {"id": uid, "info": body.model_dump_json(exclude={"name", "avatar", "profile_cover", "public_cover"}),
           "avatar": body.avatar, "profile_cover": body.profile_cover, "public_cover": body.public_cover})


def metadata_for(db, items):
    if not items or not active(db):
        return items
    rows = db.execute(published(db, """
        SELECT u.track_version_id,u.artist,u.duration_seconds,d.details,v.broadcast_allowed,
         (SELECT count(*) FROM zrd_extensions.listens l WHERE l.version_id=v.track_version_id)
          AS personal_plays
        FROM live_uploads u JOIN track_versions v USING(track_version_id)
        LEFT JOIN zrd_extensions.upload_details d USING(upload_id)
        WHERE u.track_version_id=ANY(:ids)
    """), {"ids": [item["track_version_id"] for item in items]}).mappings()
    data = {row.track_version_id: dict(row) for row in rows}
    return [{**item, **data.get(item["track_version_id"], {})} for item in items]


def audit(db, request, user, action, target, changes):
    db.execute(text("""
        INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
        VALUES (:uid,:action,:target,CAST(:diff AS jsonb),'Mini App',:rid)
    """), {"uid": user.id, "action": action, "target": target, "diff": json.dumps(changes),
           "rid": request.state.rid})


def attach(api, connection, session, artwork):
    def enabled(user=Depends(session), db=Depends(connection)):
        if not active(db):
            raise HTTPException(503, "studio_unavailable")
        return user

    def staff(user=Depends(enabled)):
        if not allowed(user.role, "first_track") or not user.city_id:
            raise HTTPException(403, "forbidden")
        return user

    @api.get("/studio/dictionary")
    def dictionary(user=Depends(enabled), db=Depends(connection)):
        return {**vocabulary(db), "keys": KEYS}

    @api.put("/studio/dictionary")
    def edit(body: Dictionary, request: Request, user=Depends(enabled), db=Depends(connection)):
        if not allowed(user.role, "genres") or not user.city_id:
            raise HTTPException(403, "forbidden")
        db.execute(text("SELECT pg_advisory_xact_lock(740052)"))
        old = vocabulary(db)
        if old["revision"] != body.revision:
            raise HTTPException(409, "stale_revision")
        db.execute(text("""
            INSERT INTO zrd_extensions.vocabulary(revision,genres,styles,editor)
             VALUES(:next,CAST(:genres AS jsonb),CAST(:styles AS jsonb),:uid)
        """), {"next": body.revision+1, "genres": json.dumps(body.genres),
               "styles": json.dumps(body.styles), "uid": user.id})
        audit(db, request, user, "music.dictionary", user.id,
              {"revision": [body.revision, body.revision+1]})
        return dictionary(user, db)

    @api.get("/studio/images/options")
    def image_options(user=Depends(enabled), db=Depends(connection)):
        settings = current(db).settings
        cover = image_policy(settings, "cover")
        avatar = image_policy(settings, "avatar")
        profile = image_policy(settings, "profile")
        return {"max_input_bytes": cover.input_bytes,
                "cover_pixels": cover.main[0], "avatar_pixels": avatar.main[0],
                "profile_pixels": profile.main[0], "project_pixels": image_policy(settings, "project").main[0]}

    @api.put("/studio/images/{kind}")
    def image(kind: Literal["avatar", "cover", "profile", "project"], request: Request,
              user=Depends(enabled), db=Depends(connection)):
        from .uploads import _chunks, _validate_session, _author_lock, _storage
        if not user.city_id:
            raise HTTPException(403, "city_required")
        settings = current(db).settings
        if kind == "profile" and not settings["feature_flags"].get("artist_music", True):
            raise HTTPException(403, "forbidden")
        table = _artwork_table(kind)
        policy = image_policy(settings, kind)
        size = request.headers.get("content-length", "")
        if not size.isdecimal() or len(size) > 8 or not 0 < int(size) <= policy.input_bytes:
            raise HTTPException(413, "image_size")
        content_type = request.headers.get("content-type")
        if content_type not in IMAGE_CODECS:
            raise HTTPException(415, "invalid_cover")
        if not artwork.slots.acquire(blocking=False):
            raise HTTPException(429, "slow_down")
        engine = db.engine
        try:
            db.commit()
            raw = bytearray()
            for block in _chunks(request):
                if len(raw)+len(block) > int(size):
                    raise HTTPException(413, "image_size")
                raw.extend(block)
            if len(raw) != int(size):
                raise HTTPException(422, "invalid_cover")
            picture = process(bytes(raw), kind, content_type=content_type, policy=policy)
            sizes = {"size": len(picture.main), "thumb_size": len(picture.thumb),
                     "width": picture.width, "height": picture.height}
            digest = sha256(picture.main).hexdigest()
            with engine.begin() as writer:
                _validate_session(writer, user)
                _author_lock(writer, user.id)
                args = {"uid": user.id, "kind": kind, "sha": digest, **sizes}
                existing = writer.execute(text(f"""
                    SELECT id,state FROM {table}
                    WHERE owner_id=:uid AND kind=:kind AND sha256=:sha
                """), args).first()
                if existing:
                    if existing.state != "ready":
                        raise HTTPException(409, "upload_uncertain")
                    return {"id": existing.id, **sizes}
                if kind == "project":
                    # Preserve a previously uploaded cover when the optimized document is identical.
                    legacy = writer.scalar(text("""
                        SELECT id FROM zrd_extensions.artwork
                        WHERE owner_id=:uid AND kind='cover' AND sha256=:sha AND state='ready'
                    """), args)
                    if legacy:
                        return {"id": legacy, **sizes}
                count = writer.scalar(text("""
                    SELECT
                      (SELECT count(*) FROM zrd_extensions.artwork
                        WHERE owner_id=:uid AND created_at>now()-interval '24 hours') +
                      (SELECT count(*) FROM zrd_extensions.profile_artwork
                        WHERE owner_id=:uid AND created_at>now()-interval '24 hours') +
                      (SELECT count(*) FROM zrd_extensions.project_artwork
                        WHERE owner_id=:uid AND created_at>now()-interval '24 hours')
                """), args)
                if count >= community_limit(current(writer).settings, "daily_images"):
                    raise HTTPException(429, "slow_down")
                channel, name = _storage()
                key = writer.scalar(text(f"""
                    INSERT INTO {table}(owner_id,kind,sha256,size_bytes,width,height)
                    VALUES(:uid,:kind,:sha,:size,:width,:height) RETURNING id
                """), args)
            try:
                ref = artwork.save(picture.main, key, channel=channel, username=name)
            except (StorageError, OSError):
                with engine.begin() as writer:
                    writer.execute(text(f"""
                        UPDATE {table} SET state='uncertain' WHERE id=:id
                    """), {"id": key})
                raise HTTPException(503, "upload_uncertain") from None
            with engine.begin() as writer:
                writer.execute(text(f"""
                    UPDATE {table}
                    SET state='ready',bot_id=:bot,chat_id=:chat,message_id=:message,
                        file_id=:file,file_unique_id=:unique WHERE id=:id AND state='sending'
                """), {"id": key, "bot": ref.bot_id, "chat": ref.chat_id,
                       "message": ref.message_id, "file": ref.file_id, "unique": ref.file_unique_id})
            return {"id": key, **sizes}
        except InvalidImage:
            raise HTTPException(422, "invalid_cover") from None
        finally:
            artwork.slots.release()

    @api.get("/studio/images/{image}")
    def read_image(image: UUID | Literal["standard"], large: bool = False,
                   user=Depends(enabled), db=Depends(connection)):
        def authorized(connection):
            if not connection.scalar(text("""
                SELECT true FROM sessions WHERE user_id=:uid AND digest=:token
                    AND expires_at>clock_timestamp() AND membership_verified
            """), {"uid": user.id, "token": user.digest}):
                raise HTTPException(401, "invalid_session")
            role = connection.scalar(text("SELECT role FROM users WHERE id=:uid"), {"uid": user.id})
            args = {"uid": user.id, "id": image,
                    "review": bool(role) and allowed(role, "first_track") and bool(user.city_id),
                    "catalog": current(connection).settings["feature_flags"].get("artist_music", True)}
            from . import listeners
            avatar = listeners.avatar_predicate(connection)
            release = "false"
            if connection.scalar(text("SELECT to_regclass('zrd_extensions.release_tracklists') IS NOT NULL")):
                release = """EXISTS(SELECT FROM zrd_extensions.release_tracklists ext
                    JOIN releases r ON r.id=ext.release_id AND r.owner_id=ext.owner_id
                    WHERE ext.cover=a.id AND ext.owner_id=a.owner_id AND r.visible)"""
            from . import library, portfolio
            release = f"({release}) OR ({library.cover_predicate(connection)}) OR ({portfolio.cover_predicate(connection)})"
            shared = connection.execute(published(connection, f"""
                SELECT a.kind,a.bot_id,a.chat_id,a.message_id,a.file_id,a.file_unique_id,
                       a.size_bytes,a.sha256 FROM zrd_extensions.artwork a
                WHERE a.id=:id AND a.state='ready' AND (a.owner_id=:uid OR
                    (:review AND EXISTS (
                        SELECT FROM zrd_extensions.upload_details d JOIN live_uploads u USING(upload_id)
                        WHERE d.cover=a.id AND u.owner_id=a.owner_id
                          AND u.status IN ('pending','approved','rejected')
                    )) OR (:catalog AND (
                    EXISTS(SELECT FROM zrd_extensions.artist_details WHERE avatar=a.id)
                    OR (a.kind='avatar' AND ({avatar})) OR (a.kind='cover' AND ({release}))
                    OR EXISTS(SELECT FROM zrd_extensions.upload_details d
                        JOIN live_uploads u USING(upload_id) JOIN track_versions v USING(track_version_id)
                        JOIN tracks t ON t.id=v.track_id
                        WHERE d.cover=a.id AND u.status='approved' AND t.visible
                         AND v.withdrawn_at IS NULL AND v.approved_at IS NOT NULL))))
            """), args).first()
            if shared:
                return shared
            return connection.execute(text("""
                SELECT a.kind,a.bot_id,a.chat_id,a.message_id,a.file_id,a.file_unique_id,
                       a.size_bytes,a.sha256 FROM zrd_extensions.profile_artwork a
                WHERE a.id=:id AND a.state='ready' AND (a.owner_id=:uid OR (:catalog AND EXISTS(
                    SELECT FROM zrd_extensions.artist_details p
                    WHERE p.profile_cover=a.id AND p.user_id=a.owner_id AND p.public_cover)))
            """), args).first()

        if image == "standard":
            data = artwork.read("standard", kind="cover", large=large,
                                policy=image_policy(current(db).settings, "cover"))
        else:
            row = authorized(db)
            if not row:
                raise HTTPException(404, "not_found")
            policy = image_policy(current(db).settings, row.kind)
            engine = db.engine
            db.commit()
            data = artwork.read(MediaRef(*tuple(row)[1:]), kind=row.kind, large=large, policy=policy)
            with engine.connect() as verify:
                if authorized(verify) != row:
                    raise HTTPException(404, "not_found")
        return {"webp": b64encode(data).decode("ascii")}

    @api.put("/studio/profile")
    def update(body: Profile, user=Depends(enabled), db=Depends(connection)):
        if not user.city_id or not current(db).settings["feature_flags"].get("artist_music", True):
            raise HTTPException(403, "forbidden")
        artwork_fields = {"avatar", "profile_cover", "public_cover"}
        if artwork_fields - body.model_fields_set:
            previous = artist_details(db, user.id, True)
            for name in artwork_fields - body.model_fields_set:
                setattr(body, name, previous.get(name, False if name == "public_cover" else None))
        require_art(db, user.id, body.avatar, "avatar")
        require_art(db, user.id, body.profile_cover, "profile")
        if not body.profile_cover:
            body.public_cover = False
        from .artist_pages import check_legacy_write
        check_legacy_write(db,user.id)
        persist_profile(db,user.id,body)
        return {"name": body.name, **artist_details(db, user.id, True)}

    @api.post("/studio/cases/{version}")
    def create_case(version: str, body: Case, request: Request,
                    user=Depends(enabled), db=Depends(connection)):
        if body.kind == "originals":
            staff(user)
        if not user.city_id or not 0 < len(version) <= 128 or "\0" in version:
            raise HTTPException(422, "invalid_body")
        row = db.execute(text("""
            SELECT v.owner_id FROM track_versions v JOIN tracks t ON t.id=v.track_id
            JOIN live_uploads u USING(track_version_id)
            WHERE v.track_version_id=:v AND v.withdrawn_at IS NULL
              AND ((:staff AND u.status IN ('pending','approved')) OR
                   (t.visible AND v.approved_at IS NOT NULL AND u.status='approved'))
        """), {"v": version, "staff": body.kind == "originals"}).first()
        if not row:
            raise HTTPException(404, "not_found")
        case = db.scalar(text("""
            INSERT INTO zrd_extensions.cases(version_id,creator,artist,kind,reason)
              VALUES(:v,:uid,:artist,:kind,:reason) ON CONFLICT DO NOTHING RETURNING id
        """), {"uid": user.id, "artist": row.owner_id, "v": version, **body.model_dump()})
        if case:
            audit(db, request, user, "music."+body.kind, case, {"created": True})
        return {"saved": True}

    @api.get("/studio/cases")
    def inbox(user=Depends(enabled), db=Depends(connection)):
        rows = db.execute(published(db, """
            SELECT c.id,c.kind,c.reason,c.created_at,v.title,v.version_no
            FROM zrd_extensions.cases c JOIN track_versions v ON v.track_version_id=c.version_id
            WHERE c.kind='originals' AND (:staff OR c.artist=:uid)
            ORDER BY c.created_at DESC LIMIT 100
        """), {"staff": allowed(user.role, "first_track") and bool(user.city_id),
               "uid": user.id}).mappings().all()
        return {"items": rows}
