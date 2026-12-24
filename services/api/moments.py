"""Authenticated version discussions, separate from the voting and radio feedback ledger."""
from array import array
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys
from threading import BoundedSemaphore
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import Field, StrictBool, field_validator, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from services.bot.storage import StorageError
from services.worker.audio import AudioError
from . import listeners, preview, studio, votes
from .access import allowed
from .community import acquire_writer, quota
from .feedback import Identifier
from .settings import current
from .uploads import _validate_session

POSTS = "zrd_extensions.moments"
REACTIONS = "zrd_extensions.moment_reactions"
STREAMS = "zrd_extensions.moment_streams"
PREFS = "zrd_extensions.moment_preferences"
VISIBLE = """m.state='visible' AND (m.root_id IS NULL OR EXISTS
    (SELECT FROM zrd_extensions.moments ancestor WHERE ancestor.id=m.root_id AND ancestor.state='visible'))"""
Offset = Annotated[int,Query(ge=0,le=1000000)]
PAGE = 25


def installed(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.moments') IS NOT NULL")))


def amplitudes(path: Path | bytes):
    """Bounded, offline audio-only decoding. Never simulate peaks on decoder failure."""
    try:
        data = path if isinstance(path,bytes) else path.read_bytes()
        if not 0<len(data)<=20_000_000:
            return b""
        env = {"PATH":os.defpath,"LC_ALL":"C"}
        if os.name=="nt" and os.environ.get("SystemRoot"):
            env["SystemRoot"]=os.environ["SystemRoot"]
        result = subprocess.run([
            "ffmpeg","-nostdin","-v","error","-threads","1","-protocol_whitelist","pipe",
            "-f","mp3","-i","pipe:0","-map","0:a:0","-vn","-t","480","-ac","2",
            "-ar","8000","-f","s16le","pipe:1",
        ],input=data,capture_output=True,timeout=15,check=True,env=env)
        if not result.stdout or result.stderr:
            return b""
        samples = array("h",result.stdout)
        if sys.byteorder!="little":
            samples.byteswap()
        bins = min(len(samples)//2,1024)
        def peak(i):
            part = samples[i*len(samples)//bins:(i+1)*len(samples)//bins]
            return min(255,(max(max(part),-min(part))*255+16384)//32768)
        return bytes(peak(i) for i in range(bins))
    except (OSError,subprocess.SubprocessError,ValueError):
        return b""


def remember(db,version,peaks,*,via_preview=False):
    """Waveform storage is best-effort. It cannot turn a received upload into an uncertain one."""
    if peaks:
        try:
            with db.begin_nested():
                if installed(db):
                    db.execute(text(f"""
                        INSERT INTO {STREAMS} AS s(version,peaks,via_preview) VALUES(:v,:p,:via)
                        ON CONFLICT(version) DO UPDATE SET peaks=excluded.peaks,via_preview=excluded.via_preview
                        WHERE s.peaks IS NULL
                    """), {"v":version,"p":peaks,"via":via_preview})
        except SQLAlchemyError:
            return


def bump(db,version):
    db.execute(text(f"""
        INSERT INTO {STREAMS} AS s(version,revision) VALUES(:v,1)
        ON CONFLICT(version) DO UPDATE SET revision=s.revision+1
    """), {"v":version})


def visible_author(db,value):
    if not installed(db):
        return None
    return db.scalar(text(f"""
        SELECT m.author FROM {POSTS} m JOIN track_versions v ON m.version=v.track_version_id
        JOIN tracks t ON t.id=v.track_id WHERE m.id=:id AND t.visible AND v.approved_at IS NOT NULL
          AND v.withdrawn_at IS NULL AND {VISIBLE}
    """), {"id":value})


def _emoji(value):
    if value is None:
        return None
    # Accept one pictograph, optionally with skin tone, variation selectors or ZWJ parts.
    import re
    unit = r"[\U0001F000-\U0001FAFF\u2600-\u27bf\u231a\u231b\u2b50\u2b55]\ufe0f?[\U0001F3FB-\U0001F3FF]?"
    if not re.fullmatch(unit+"(?:\u200d"+unit+"){0,6}",value):
        raise ValueError("invalid_emoji")
    return value


class Message(studio.Fields):
    request_id: UUID
    track_id: UUID
    position_ms: int | None = Field(None,ge=0,le=480000,strict=True)
    playback_id: UUID | None = None
    parent_id: UUID | None = None
    body: str | None = Field(None,min_length=1,max_length=1200)
    emoji: str | None = Field(None,max_length=28)
    valid_emoji = field_validator("emoji")(_emoji)

    @model_validator(mode="after")
    def check(self):
        if bool(self.body) == bool(self.emoji) or self.emoji and (self.position_ms is None or self.parent_id):
            raise ValueError("invalid_message")
        return self


class Reaction(studio.Fields):
    emoji: str | None = Field(max_length=28)
    valid_emoji = field_validator("emoji")(_emoji)


class Edit(studio.Fields):
    body: str = Field(min_length=1,max_length=1200)


class Moderation(studio.Fields):
    hidden: StrictBool
    reason: str = Field(min_length=3,max_length=1000)


class Preference(studio.Fields):
    enabled: StrictBool


def _track(db,version):
    row = db.execute(text("""
        SELECT v.track_id,v.owner_id,round(u.duration_seconds*1000)::int AS duration
        FROM track_versions v JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
        LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id
        WHERE v.track_version_id=:v AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
            AND t.visible AND (u.upload_id IS NULL OR u.status='approved')
    """), {"v":version}).first()
    if not row:
        raise HTTPException(404,"track_missing")
    return row


def _write(db,user,version):
    acquire_writer(db,user.id)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:v,153915))"),{"v":version})
    _validate_session(db,user)
    return _track(db,version)


def _find(db,version,key):
    row = db.execute(text(f"""
        SELECT m.* FROM {POSTS} m WHERE m.id=:id AND m.version=:v AND {VISIBLE} FOR UPDATE
    """),{"v":version,"id":key}).first()
    if not row:
        raise HTTPException(404,"not_found")
    return row


def _items(db,version,viewer,sort,offset,parent,start,until):
    track = _track(db,version)
    args = {"v":version,"uid":viewer.id,"artist":track.owner_id,"parent":parent,
            "offset":offset,"take":PAGE+1,"start":start,"until":until}
    order = {"time":"position_ms ASC NULLS LAST,created_at ASC","new":"created_at DESC",
             "popular":"score DESC,created_at DESC"}[sort]
    # Page messages before joining only the profile fields visible to this listener.
    rows = db.execute(text(f"""
        WITH page AS (
            SELECT m.id,m.author,m.position_ms,m.parent_id,m.created_at,m.edited_at,m.body,m.emoji,
                (SELECT count(*) FROM {POSTS} r WHERE r.root_id=m.id AND r.state='visible') AS replies,
                (SELECT count(*) FROM {REACTIONS} e WHERE e.moment=m.id AND e.active)
                + (SELECT count(*) FROM {POSTS} r WHERE r.root_id=m.id AND r.state='visible') AS score
            FROM {POSTS} m WHERE m.version=:v AND {VISIBLE}
              AND m.root_id IS NOT DISTINCT FROM CAST(:parent AS uuid)
              AND (CAST(:start AS int) IS NULL OR m.position_ms>=:start)
              AND (CAST(:until AS int) IS NULL OR m.position_ms<:until)
            ORDER BY {order},id LIMIT :take OFFSET :offset
        ), people AS ({listeners._visible(db,for_authors=True)})
        SELECT e.id,e.position_ms,e.parent_id,e.created_at,e.edited_at,e.body,e.emoji,e.replies,
               e.author=:uid AS mine,e.author=:artist AS artist,
               coalesce(p.name,'Слушатель') AS name,p.kind,p.id AS profile,p.avatar,p.photo_url,
               coalesce((SELECT jsonb_agg(jsonb_build_object('emoji',counts.emoji,'total',counts.n,'mine',counts.mine))
                         FROM (SELECT r.emoji,count(*) AS n,bool_or(r.author=:uid) AS mine FROM {REACTIONS} r
                               WHERE r.moment=e.id AND r.active GROUP BY r.emoji) counts),'[]'::jsonb) AS reactions
        FROM page e LEFT JOIN people p ON p.author_id=e.author ORDER BY {order},e.id
    """),args).mappings().all()
    items = [{**row,"photo_url":listeners.telegram_photo(row.photo_url)} for row in rows[:PAGE]]
    return {"items":items,"next":offset+PAGE if len(rows)>PAGE else None}


def comment_quota(db,author):
    source=POSTS
    if db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_details')")):
        # Public structured feedback already has one moment. Only add the private rows here.
        source=f"""(SELECT author,created_at FROM {POSTS}
            UNION ALL SELECT author,created_at FROM zrd_extensions.feedback_details
            WHERE public_id IS NULL) comments"""
    quota(db,source,"author",author,"daily_comments")


def add_message(db,user,version,body):
    track = _write(db,user,version)
    if track.track_id!=body.track_id:
        raise HTTPException(409,"wrong_airing")
    fingerprint = sha256(version.encode()+b"\x00"+body.model_dump_json().encode()).digest()
    params = {**body.model_dump(),"uid":user.id,"v":version,"digest":fingerprint}
    saved = db.execute(text(f"""
        SELECT id,fingerprint FROM {POSTS} WHERE author=:uid AND request_id=:request_id
    """),params).first()
    if saved:
        if saved.fingerprint!=fingerprint:
            raise HTTPException(409,"idempotency_conflict")
        return {"id":saved.id}
    if body.playback_id and not db.scalar(text("""
        SELECT 1 FROM playback_sessions WHERE playback_session_id=:playback_id AND track_version_id=:v
    """),params):
        raise HTTPException(409,"wrong_airing")
    params["root"] = None
    if body.parent_id:
        parent = _find(db,version,body.parent_id)
        params.update(root=parent.root_id or parent.id,position_ms=parent.position_ms)
    if params["position_ms"] is not None and (not track.duration or params["position_ms"]>=track.duration):
        raise HTTPException(422,"invalid_position")
    comment_quota(db,user.id)
    key = db.scalar(text(f"""
        INSERT INTO {POSTS}
          (author,request_id,fingerprint,track_id,version,position_ms,playback_id,parent_id,root_id,body,emoji)
        VALUES(:uid,:request_id,:digest,:track_id,:v,:position_ms,:playback_id,:parent_id,:root,:body,:emoji)
        ON CONFLICT DO NOTHING RETURNING id
    """),params)
    if not key:
        raise HTTPException(409,"duplicate_reaction")
    bump(db,version)
    return {"id":key}


def _on_air(db):
    """Only the actual, still permitted main recording. Never accept a caller's source."""
    from .publication_read import published
    from .station_catalog import route
    if not installed(db) or not current(db).settings["feature_flags"].get("artist_music",True):
        return None
    row = db.execute(published(db,route(db,"""
        WITH aired AS (
            SELECT track_version_id,created_at,ends_at FROM playback_sessions
            WHERE station_id='main' AND created_at<=now() ORDER BY sequence DESC LIMIT 1
        )
        SELECT v.track_version_id,v.preview_allowed,
               v.bot_id,v.chat_id,v.telegram_message_id,v.telegram_file_id,
               v.telegram_file_unique_id,v.size_bytes,v.sha256
        FROM aired p JOIN track_versions v USING(track_version_id)
        JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
        JOIN live_uploads u ON u.track_version_id=v.track_version_id AND u.track_id=t.id
            AND u.owner_id=t.owner_id
        WHERE t.visible AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
          AND u.status='approved' AND u.rights_music AND u.rights_radio AND v.broadcast_allowed
          AND u.duration_seconds BETWEEN 1 AND 480 AND v.telegram_file_id IS NOT NULL
          AND coalesce(p.ends_at,p.created_at+u.duration_seconds*interval '1 second')>clock_timestamp()
          AND NOT EXISTS(SELECT FROM zrd_extensions.broadcast_withdrawals w
                         WHERE w.track_version_id=v.track_version_id)
    """,None))).first()
    if row:
        return row[0], row[1], preview.checked_ref(row[2:])


def _decode(pool,ref,bot_token,channel):
    try:
        audio = pool.load(ref,bot_token,channel)
        if len(audio)!=ref.size or sha256(audio).hexdigest()!=ref.sha256:
            raise HTTPException(503,"media_unavailable")
        return amplitudes(audio)
    except (StorageError,AudioError,OSError):
        raise HTTPException(503,"media_unavailable") from None


def _cache(db,version):
    return db.execute(text(f"SELECT peaks,via_preview FROM {STREAMS} WHERE version=:v"),
                      {"v":version}).first()


def _result(values, hit):
    return {"state":"cached" if hit else "computed", "bins":len(values),
            "levels":len(set(values)), "wave_digest":sha256(values).hexdigest()[:16]}


def prime_current(db,slots,pool,bot_token):
    """Fill missing display metadata, like upload processing. No audio or peaks in the reply."""
    source = _on_air(db)
    if not source:
        return {"state":"unavailable"}
    version,can_preview,ref = source
    row = _cache(db,version)
    if row and row.peaks:
        return _result(row.peaks,True)
    if not slots.acquire(blocking=False):
        return {"state":"busy"}
    try:
        engine = db.engine
        db.commit()
        values = _decode(pool,ref,bot_token,preview._channel())
        if not values:
            return {"state":"decode_failed"}
        with engine.begin() as check:
            if _on_air(check)!=source:
                return {"state":"changed"}
            remember(check,version,values,via_preview=can_preview)
            stored = _cache(check,version)
            if not stored or stored.peaks!=values:
                return {"state":"cache_failed"}
        return _result(values,False)
    finally:
        slots.release()


def attach(api,connection,session,bot_token,*,operator_app=None):
    slots = BoundedSemaphore(1)
    pool = preview.PreviewPool()
    if operator_app is not None:
        from .membership_observation import local_operator

        @operator_app.post("/_maintenance/airing-waveform",include_in_schema=False)
        def prime(request:Request, db=Depends(connection)):
            local_operator(request)
            if request.query_params:
                raise HTTPException(422,"invalid_body")
            return prime_current(db,slots,pool,bot_token)

    def member(response:Response,user=Depends(session),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not user.city_id or not allowed(user.role,"participate"):
            raise HTTPException(403,"city_required")
        if not installed(db):
            raise HTTPException(503,"community_unavailable")
        if not current(db).settings["feature_flags"].get("artist_music",True):
            raise HTTPException(403,"music_disabled")
        return user

    @api.get("/music/versions/{version}/peaks")
    def waveform(version:Identifier,user=Depends(member),db=Depends(connection)):
        _track(db,version)
        entry = _cache(db,version)
        values = entry.peaks if entry else None
        if entry and entry.via_preview:
            preview._authorized(db,user,version)
        if values:
            return {"peaks":list(values)}
        try:
            ref = preview._authorized(db,user,version)
        except HTTPException as error:
            if error.status_code==404:
                return {"peaks":[],"state":"unavailable"}
            raise
        channel = preview._channel()
        if not slots.acquire(blocking=False):
            # Keep peaks for pre-update clients. New clients poll the DB cache with backoff.
            return {"peaks":[],"state":"busy"}
        try:
            engine = db.engine
            db.commit()
            values = _decode(pool,ref,bot_token,channel)
            with engine.begin() as check:
                _validate_session(check,user)
                if preview._authorized(check,user,version)!=ref:
                    raise HTTPException(404,"track_missing")
                _track(check,version)
                if not values:
                    return {"peaks":[],"state":"decode_failed"}
                remember(check,version,values,via_preview=True)
            return {"peaks":list(values)}
        finally:
            slots.release()

    @api.get("/moments/preferences")
    def get_preference(user=Depends(member),db=Depends(connection)):
        return {"enabled":bool(db.scalar(text(f"SELECT autoplay_comments FROM {PREFS} WHERE user_id=:uid"),
                                        {"uid":user.id}))}

    @api.put("/moments/preferences")
    def set_preference(body:Preference,user=Depends(member),db=Depends(connection)):
        db.execute(text(f"""
            INSERT INTO {PREFS}(user_id,autoplay_comments) VALUES(:uid,:enabled)
            ON CONFLICT(user_id) DO UPDATE SET autoplay_comments=excluded.autoplay_comments
        """), {"uid":user.id,"enabled":body.enabled})
        return body.model_dump()

    @api.get("/moments/{version}/markers")
    def markers(version:Identifier,revision:int=-1,user=Depends(member),db=Depends(connection)):
        track = _track(db,version)
        n = db.scalar(text(f"SELECT revision FROM {STREAMS} WHERE version=:v"),{"v":version}) or 0
        if revision==n:
            return {"revision":n}
        hits = db.execute(text(f"""
            WITH marks AS (
                SELECT min(position_ms) AS ms,count(*) AS total,
                    CASE WHEN count(emoji)=count(*) AND min(emoji)=max(emoji) THEN min(emoji) END AS emoji,
                    (array_agg(id ORDER BY position_ms,created_at,id))[1] AS first
                FROM {POSTS} WHERE version=:v AND state='visible' AND position_ms IS NOT NULL
                  AND root_id IS NULL GROUP BY position_ms/1000
            ), people AS ({listeners._visible(db,for_authors=True)})
            SELECT marks.*,p.avatar,p.name,p.photo_url FROM marks JOIN {POSTS} m ON m.id=marks.first
            LEFT JOIN people p ON p.author_id=m.author AND marks.emoji IS NULL ORDER BY marks.ms
        """), {"v":version,"uid":user.id}).mappings().all()
        hits = [{**item,"photo_url":listeners.telegram_photo(item.photo_url)} for item in hits]
        return {"revision":n,"duration_ms":track.duration,"items":hits}

    @api.get("/moments/{version}/items")
    def items(version:Identifier,offset:Offset=0,sort:Literal["time","new","popular"]="time",
              parent:UUID|None=None,start:int|None=None,until:int|None=None,
              user=Depends(member),db=Depends(connection)):
        return _items(db,version,user,sort,offset,parent,start,until)

    @api.post("/moments/{version}/items")
    def create(version:Identifier,body:Message,user=Depends(member),db=Depends(connection)):
        return add_message(db,user,version,body)

    @api.patch("/moments/{version}/items/{key}")
    def edit(version:Identifier,key:UUID,body:Edit,user=Depends(member),db=Depends(connection)):
        _write(db,user,version)
        row = _find(db,version,key)
        if user.id!=row.author or row.emoji:
            raise HTTPException(403,"forbidden")
        if row.body!=body.body:
            if votes.linked(db,key):
                votes.check(current(db).settings,body.body)
            db.execute(text(f"UPDATE {POSTS} SET body=:body,edited_at=clock_timestamp() WHERE id=:id"),
                       {"id":key,"body":body.body})
            bump(db,version)
        return {"id":key}

    @api.delete("/moments/{version}/items/{key}")
    def delete(version:Identifier,key:UUID,user=Depends(member),db=Depends(connection)):
        _write(db,user,version)
        if user.id!=_find(db,version,key).author:
            raise HTTPException(403,"forbidden")
        if votes.linked(db,key):
            raise HTTPException(409,"vote_linked")
        db.execute(text(f"UPDATE {POSTS} SET state='deleted' WHERE id=:id"),{"id":key})
        bump(db,version)
        return {"id":key}

    @api.put("/moments/{version}/items/{key}/reaction")
    def react(version:Identifier,key:UUID,body:Reaction,user=Depends(member),db=Depends(connection)):
        _write(db,user,version)
        row = _find(db,version,key)
        if row.author==user.id:
            raise HTTPException(403,"forbidden")
        args = {"id":key,"uid":user.id,"emoji":body.emoji}
        if body.emoji is None:
            db.execute(text(f"UPDATE {REACTIONS} SET active=false WHERE moment=:id AND author=:uid"),args)
        else:
            if not db.scalar(text(f"SELECT true FROM {REACTIONS} WHERE moment=:id AND author=:uid"),args):
                quota(db,REACTIONS,"author",user.id,"daily_comments")
            db.execute(text(f"""
                INSERT INTO {REACTIONS}(moment,author,emoji,active) VALUES(:id,:uid,:emoji,true)
                ON CONFLICT(moment,author) DO UPDATE SET emoji=excluded.emoji,active=true
            """),args)
        bump(db,version)
        return {"id":key}

    @api.post("/moment-reports/{case_id}")
    def moderate(case_id:UUID,body:Moderation,request:Request,user=Depends(member),db=Depends(connection)):
        from .reports import _access, _row
        report = _row(db,case_id)
        if not _access(report,user)[0] or not allowed(user.role,"comments") or report.target_kind!="comment":
            raise HTTPException(403,"forbidden")
        row = db.execute(text(f"""
            SELECT id,state,version FROM {POSTS} WHERE id::text=:target AND author=:subject FOR UPDATE
        """),{"target":report.target,"subject":report.artist}).first()
        if not row or row.state=="deleted":
            raise HTTPException(404,"not_found")
        _validate_session(db,user)
        state = "hidden" if body.hidden else "visible"
        if state!=row.state:
            if not body.hidden:
                from .materials import guard
                guard(db,"moment",row.id)
            if body.hidden and votes.linked(db,row.id):
                db.execute(text("""
                    UPDATE zrd_extensions.version_votes SET active=false
                    WHERE active AND source_moment=:id
                """),{"id":row.id})
            db.execute(text(f"UPDATE {POSTS} SET state=:state WHERE id=:id"),{"state":state,"id":row.id})
            db.execute(text("""
                INSERT INTO zrd_extensions.moment_reviews(report,actor,moment,hidden,reason)
                VALUES(:report,:uid,:id,:hidden,:reason)
            """),{"report":case_id,"uid":user.id,"id":row.id,**body.model_dump()})
            studio.audit(db,request,user,"moment."+state,row.id,{"hidden":body.hidden})
            bump(db,row.version)
        return {"hidden":body.hidden}
