"""Compose public per-version messages with historical airing reviews, without copying their text."""
from datetime import date, datetime, time, timedelta
from hashlib import sha256
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import text

from . import feedback_details, listeners, moments, reputation, studio
from .access import allowed
from .analytics import ZONE
from .feedback import Identifier
from .music import COMMENT_KEY
from .publication_read import published
from .settings import current
from .votes import rating_source

PAGE = 20
Review = Annotated[str, StringConstraints(pattern=r"^(?:[a-f0-9]{64}|[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12})$")]


class Batch(studio.Fields):
    versions: list[Identifier] = Field(min_length=1,max_length=128)


class Filters(studio.Fields):
    version: Identifier
    exact_version: Identifier|None = None
    airing: UUID|None = None
    since: date|None = None
    through: date|None = None
    rating: Literal["all","positive","negative","none","timed","useful","structured","private","emoji"]="all"
    read: Literal["all","read","unread"]="all"
    order: Literal["old","new"]="new"
    cursor: Review|None = None
    parent: Review|None = None
    focus: Review|None = None

    @model_validator(mode="after")
    def bounds(self):
        if self.since and self.through and self.through<self.since or self.through==date.max:
            raise ValueError("invalid_range")
        return self


class Action(studio.Fields):
    version: Identifier
    review: Review
    action: Literal["read","useful","reply"]
    body: str|None = Field(None,min_length=1,max_length=1200)
    request_id: UUID|None = None

    @model_validator(mode="after")
    def content(self):
        if self.action=="reply":
            if not self.body or not self.request_id:
                raise ValueError("reply_required")
        elif self.body is not None or self.request_id is not None:
            raise ValueError("unexpected_content")
        return self


# The same scope is checked for every request, including continuation, counts and writes.
VISIBLE = """v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL AND (t.visible OR t.owner_id=:uid)"""


def _base(db,condition):
    extended = feedback_details.installed(db)
    details = """LEFT JOIN zrd_extensions.feedback_details d ON d.public_id=m.id
        AND d.version=m.version AND d.track_id=m.track_id AND d.author=m.author
        AND m.edited_at IS NULL""" if extended else ""
    return f"""
        WITH versions AS (
            SELECT v.track_version_id AS version,v.track_id,v.owner_id,v.version_no,v.title
            FROM track_versions v JOIN tracks t ON t.id=v.track_id AND v.owner_id=t.owner_id
            WHERE {VISIBLE} AND ({condition})
        ), sources AS (
            SELECT {COMMENT_KEY} AS id,v.track_id,v.owner_id,v.version,v.version_no,
                c.voter_id AS author,c.created_at AS stamp,c.comment AS body,
                c.playback_session_id AS airing,c.comment_hash AS digest,
                NULL::uuid AS moment,pos.position_ms AS position_ms,NULL::text AS root,
                NULL::text AS emoji,NULL::timestamptz AS edited_at,
                false AS confidential,NULL::jsonb AS fields
            FROM versions v JOIN playback_sessions p ON p.track_version_id=v.version
                JOIN feedback_comments c USING(playback_session_id)
                LEFT JOIN zrd_extensions.feedback_positions pos
                 ON pos.playback_session_id=c.playback_session_id AND pos.voter_id=c.voter_id
                    AND pos.comment_hash=c.comment_hash
            UNION ALL
            SELECT m.id::text,v.track_id,v.owner_id,v.version,v.version_no,
                m.author,m.created_at,m.body,m.playback_id,NULL::bytea,m.id,m.position_ms,
                coalesce(a.review,m.root_id::text),m.emoji,m.edited_at,false,
                {"d.fields" if extended else "NULL::jsonb"}
            FROM versions v JOIN zrd_extensions.moments m ON m.version=v.version AND m.track_id=v.track_id
            LEFT JOIN zrd_extensions.feedback_answers a ON a.moment_id=coalesce(m.root_id,m.id)
            {details}
            WHERE {moments.VISIBLE}
            {feedback_details.PRIVATE if extended else ""}
        )
    """


def _ledger(db,condition):
    # Votes attach labels to reviews. A vote is never a second copy of the review.
    return _base(db,condition)+f"""
        , votes AS (
            SELECT e.* FROM {rating_source(db)} e JOIN versions v ON v.version=e.track_version_id
            WHERE e.active AND e.voter_id<>v.owner_id
        ), entries AS (
            SELECT s.*,
                (SELECT r.value FROM votes r WHERE r.voter_id=s.author AND r.track_version_id=s.version
                  AND (r.source_moment=s.moment OR (r.playback_session_id=s.airing AND r.comment_hash=s.digest))
                  ORDER BY r.created_at DESC,r.request_id DESC LIMIT 1) AS score,
                (s.author<>s.owner_id AND f.read_at IS NULL) AS unread,
                CASE WHEN s.moment IS NOT NULL OR s.confidential THEN coalesce(f.useful,false)
                     ELSE EXISTS(SELECT FROM zrd_extensions.effective_reputation r WHERE r.source_id=s.id
                        AND r.beneficiary_id=s.author AND r.kind IN ('useful_review_by_author','useful_review_by_moderator'))
                END AS useful
            FROM sources s LEFT JOIN zrd_extensions.feedback_receipts f
                ON f.artist_id=s.owner_id AND f.review=s.id
        )
    """


def _record(db,user,version):
    row=db.execute(published(db,f"""
        SELECT v.track_id,v.owner_id,v.title,v.version_no
        FROM track_versions v JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
        WHERE {VISIBLE} AND v.track_version_id=:version
    """),{"version":version,"uid":user.id}).first()
    if not row:
        raise HTTPException(404,"track_missing")
    return row


def _mine(db,user,after):
    args={"uid":user.id,"after":after,"take":PAGE+1}
    rows=db.execute(published(db,_ledger(db,"v.owner_id=:uid")+"""
        , page AS (
            SELECT DISTINCT ON(track_id) track_id,version,title FROM versions
            WHERE CAST(:after AS uuid) IS NULL OR track_id>:after
            ORDER BY track_id,version_no DESC LIMIT :take
        ), stats AS (
            SELECT e.track_id,
                count(e.body) FILTER(WHERE e.root IS NULL) AS total,
                count(e.body) FILTER(WHERE e.root IS NULL AND e.unread) AS unread,
                count(e.body) FILTER(WHERE e.root IS NULL AND e.score IS NULL) AS plain,
                count(e.body) FILTER(WHERE e.root IS NULL AND e.position_ms IS NOT NULL) AS timed,
                count(e.body) FILTER(WHERE e.root IS NULL AND e.useful) AS useful,
                count(e.body) FILTER(WHERE e.root IS NOT NULL) AS replies,
                count(e.fields) AS structured,
                count(e.fields) FILTER(WHERE e.confidential) AS confidential,
                count(e.emoji) AS emoji
            FROM entries e JOIN page USING(track_id) GROUP BY e.track_id
        )
        SELECT p.track_id,p.title,p.version,coalesce(s.total,0) AS total,coalesce(s.unread,0) AS unread,
            coalesce(s.plain,0) AS plain,coalesce(s.timed,0) AS timed,coalesce(s.useful,0) AS useful,
            coalesce(s.replies,0) AS replies,coalesce(s.emoji,0) AS emoji,
            coalesce(s.structured,0) AS structured,coalesce(s.confidential,0) AS confidential,
            (SELECT count(*) FROM zrd_extensions.moment_reactions r JOIN sources m ON m.moment=r.moment
             WHERE m.track_id=p.track_id AND r.active) AS reactions,
            (SELECT count(*) FROM votes r JOIN versions v ON v.version=r.track_version_id
             WHERE v.track_id=p.track_id AND r.value=1) AS likes,
            (SELECT count(*) FROM votes r JOIN versions v ON v.version=r.track_version_id
             WHERE v.track_id=p.track_id AND r.value=-1) AS dislikes,
            (SELECT count(*) FROM playback_sessions b JOIN versions v ON v.version=b.track_version_id
             WHERE v.track_id=p.track_id) AS airings
        FROM page p LEFT JOIN stats s USING(track_id) ORDER BY p.track_id
    """),args).mappings().all()
    return {"items":rows[:PAGE],"next":rows[PAGE-1].track_id if len(rows)>PAGE else None}


def _entries(db,user,filters):
    track=_record(db,user,filters.version)
    mine=user.id==track.owner_id
    if filters.read!="all" and not mine:
        raise HTTPException(403,"forbidden")
    args={"uid":user.id,"track":track.track_id,"take":PAGE+1,"cursor":filters.cursor,
          "parent":filters.parent,"air":filters.airing,"v":filters.exact_version,"focus":filters.focus,
          "start":datetime.combine(filters.since,time(),ZONE) if filters.since else None,
          "end":datetime.combine(filters.through+timedelta(days=1),time(),ZONE) if filters.through else None}
    sort,op=("DESC","<") if filters.order=="new" else ("ASC",">")
    rating={"all":"true","positive":"e.score=1","negative":"e.score=-1","none":"e.score IS NULL",
            "useful":"e.useful","timed":"e.position_ms IS NOT NULL",
            "structured":"e.fields IS NOT NULL","private":"e.confidential","emoji":"e.emoji IS NOT NULL"}[filters.rating]
    read={"all":"true","unread":"e.unread","read":"NOT e.unread"}[filters.read]
    rows=db.execute(published(db,_ledger(db,"v.track_id=:track")+f"""
        , filtered AS (
            SELECT e.* FROM entries e
            WHERE {"e.emoji IS NOT NULL" if filters.rating=="emoji" else "e.body IS NOT NULL"}
              AND e.root IS NOT DISTINCT FROM CAST(:parent AS text)
              AND (CAST(:focus AS text) IS NULL OR e.id=:focus)
              AND (CAST(:air AS uuid) IS NULL OR e.airing=:air)
              AND (CAST(:v AS text) IS NULL OR e.version=:v)
              AND (CAST(:start AS timestamptz) IS NULL OR e.stamp>=:start)
              AND (CAST(:end AS timestamptz) IS NULL OR e.stamp<:end)
              AND {rating} AND {read}
        ), page AS (
            SELECT * FROM filtered e WHERE CAST(:cursor AS text) IS NULL OR (e.stamp,e.id){op}(
                SELECT stamp,id FROM entries WHERE id=:cursor)
            ORDER BY stamp {sort},id {sort} LIMIT :take
        ), people AS ({listeners._visible(db,for_authors=True)})
        SELECT e.id,e.version,e.version_no,e.stamp,coalesce(e.body,e.emoji) AS body,e.emoji,e.edited_at,e.position_ms,
               e.confidential,e.fields,
               e.airing,b.created_at AS aired_at,b.sequence,e.score,e.useful,
               CASE WHEN e.owner_id=:uid THEN e.unread END AS unread,
               e.author=e.owner_id AS artist,e.author=:uid AS mine,
               coalesce(p.name,'Слушатель') AS name,p.avatar,p.photo_url,p.id AS profile,p.kind,
               (SELECT count(m.body) FROM sources m WHERE m.root=e.id) AS replies,
               (SELECT count(*) FROM zrd_extensions.moment_reactions r WHERE r.moment=e.moment AND r.active) AS reactions,
               (SELECT count(*) FROM filtered) AS total
        FROM page e LEFT JOIN people p ON p.author_id=e.author
        LEFT JOIN playback_sessions b ON b.playback_session_id=e.airing
        ORDER BY e.stamp {sort},e.id {sort}
    """),args).mappings().all()
    result={"items":[{**r,"fields":feedback_details.extract(r),
                      "photo_url":listeners.telegram_photo(r.photo_url)} for r in rows[:PAGE]],
            "next":rows[PAGE-1].id if len(rows)>PAGE else None,"total":rows[0].total if rows else 0,
            "mine":mine,"title":track.title}
    if not filters.cursor and not filters.parent:
        result["versions"]=db.execute(text(f"""
            SELECT v.track_version_id AS id,v.version_no AS number
            FROM track_versions v JOIN tracks t ON t.id=v.track_id
            WHERE v.track_id=:track AND {VISIBLE} ORDER BY v.version_no DESC
        """),args).mappings().all()
    return result


def _action(db,user,request,body):
    _record(db,user,body.version)
    track=moments._write(db,user,body.version)
    if track.owner_id!=user.id:
        raise HTTPException(403,"forbidden")
    args={"uid":user.id,"version":body.version,"key":body.review}
    source=db.execute(text(_base(db,"v.track_version_id=:version")+"""
        SELECT * FROM sources WHERE id=:key AND body IS NOT NULL AND root IS NULL AND author<>:uid
    """),args).first()
    if not source:
        raise HTTPException(404,"not_found")
    if body.action=="reply" and source.confidential:
        feedback_details.answer(db,user,source,body)
    elif body.action=="reply":
        digest=sha256(("artist-reply:"+body.model_dump_json()).encode()).digest()
        args.update(fingerprint=digest,request=body.request_id,parent=source.moment,
                    airing=source.airing,ms=source.position_ms,track=source.track_id,
                    body=body.body,recipient=source.author)
        previous=db.execute(text("""
            SELECT fingerprint FROM zrd_extensions.moments WHERE author=:uid AND request_id=:request
        """),args).first()
        if previous and previous.fingerprint!=digest:
            raise HTTPException(409,"idempotency_conflict")
        if not previous:
            moments.comment_quota(db,user.id)
            ident=db.scalar(text("""
                INSERT INTO zrd_extensions.moments
                    (author,request_id,fingerprint,track_id,version,position_ms,playback_id,parent_id,root_id,body)
                VALUES (:uid,:request,:fingerprint,:track,:version,:ms,:airing,:parent,:parent,:body) RETURNING id
            """),args)
            if not source.moment:
                db.execute(text("""
                    INSERT INTO zrd_extensions.feedback_answers(moment_id,review,recipient)
                    VALUES(:reply,:key,:recipient)
                """),{**args,"reply":ident})
            moments.bump(db,body.version)
    if body.action=="useful" and not source.moment and not source.confidential:
        # Preserve the existing accounting policy, including correction and duplicate guards.
        kind="useful_review_by_author"
        event=reputation._award(db,kind=kind,source=body.review,beneficiary=source.author,user=user)
        if event is not None:
            studio.audit(db,request,user,"reputation.confirmed",event.id,{"kind":kind,"points":event.points})
    db.execute(text("""
        INSERT INTO zrd_extensions.feedback_receipts AS f(artist_id,review,useful)
        VALUES(:uid,:key,:useful) ON CONFLICT(artist_id,review)
        DO UPDATE SET useful=f.useful OR excluded.useful
    """),{**args,"useful":body.action=="useful"})
    return {"ok":True}


def attach(api,connection,session):
    def member(response:Response,user=Depends(session),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not user.city_id or not allowed(user.role,"participate"):
            raise HTTPException(403,"city_required")
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_receipts')")):
            raise HTTPException(503,"archive_unavailable")
        if not current(db).settings["feature_flags"].get("artist_music",True):
            raise HTTPException(403,"music_disabled")
        return user

    @api.post("/feedback/archive/details")
    def details(body:feedback_details.Detail,user=Depends(member),db=Depends(connection)):
        return feedback_details.send(db,user,body)

    @api.post("/feedback/archive/counts")
    def counts(body:Batch,user=Depends(member),db=Depends(connection)):
        rows=db.execute(text(_base(db,f"""
            v.track_id IN (SELECT v.track_id FROM track_versions v JOIN tracks t ON t.id=v.track_id
                            WHERE v.track_version_id=ANY(:versions) AND {VISIBLE})
        """)+"""
            SELECT v.version,v.owner_id=:uid AS mine,count(s.body) AS total
            FROM versions v LEFT JOIN sources s ON s.track_id=v.track_id
              AND s.root IS NULL AND s.body IS NOT NULL
            WHERE v.version=ANY(:versions) GROUP BY v.version,v.owner_id
        """),{"uid":user.id,"versions":body.versions}).mappings().all()
        return {"items":rows}

    @api.get("/feedback/archive/mine")
    def mine(after:UUID|None=None,user=Depends(member),db=Depends(connection)):
        return _mine(db,user,after)

    @api.post("/feedback/archive/items")
    def entries(body:Filters,user=Depends(member),db=Depends(connection)):
        return _entries(db,user,body)

    @api.get("/feedback/archive/airings/{version}")
    def history(version:Identifier,after:UUID|None=None,user=Depends(member),db=Depends(connection)):
        track=_record(db,user,version)
        rows=db.execute(text(_base(db,"v.track_id=:track")+"""
            SELECT b.playback_session_id AS id,v.version_no AS number,b.created_at AS aired_at,b.sequence,
                (SELECT count(s.body) FROM sources s WHERE s.airing=b.playback_session_id AND s.root IS NULL) AS total
            FROM playback_sessions b JOIN versions v ON v.version=b.track_version_id
            WHERE CAST(:after AS uuid) IS NULL OR (b.created_at,b.playback_session_id)<(
                SELECT p.created_at,p.playback_session_id FROM playback_sessions p
                JOIN versions z ON z.version=p.track_version_id WHERE p.playback_session_id=:after)
            ORDER BY b.created_at DESC,b.playback_session_id DESC LIMIT :take
        """),{"uid":user.id,"track":track.track_id,"take":PAGE+1,"after":after}).mappings().all()
        return {"items":rows[:PAGE],"next":rows[PAGE-1].id if len(rows)>PAGE else None}

    @api.post("/feedback/archive/action")
    def act(body:Action,request:Request,user=Depends(member),db=Depends(connection)):
        return _action(db,user,request,body)
