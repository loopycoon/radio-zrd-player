"""Authenticated, purpose-limited instrumentation and calendar reports. No identity lists in reports."""
from calendar import monthrange
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from .access import allowed
from .ai_labels import route
from .publication_read import published

ZONE = timezone(timedelta(hours=4))  # Izhevsk (Europe/Samara), fixed UTC+04 across the application lifetime
Scope = Literal["global","account","track","work","post","release","playlist"]
Key = Field(None,pattern=r"^(?:[a-f0-9]{64}|[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12})$")
DAY = timedelta(days=1)
LIVE_BY_MODE = """
    SELECT station,count(*) AS listeners FROM (
        SELECT DISTINCT ON(actor) actor,station,heard_ms,finished
        FROM zrd_extensions.stats_plays
        WHERE seen>=clock_timestamp()-interval '35 seconds'
        ORDER BY actor,seen DESC,opened DESC,id DESC
    ) latest
    WHERE station IN ('main','main-split','release','ai') AND heard_ms>=2000 AND NOT finished GROUP BY station
"""
LIVE_STATIONS = f"""
    SELECT CASE WHEN station='main-split' THEN 'main' ELSE station END AS station,
           sum(listeners)::bigint AS listeners
    FROM ({LIVE_BY_MODE}) modes GROUP BY 1
"""


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event: Literal["active","view","message","link","play"]
    scope: Scope | None = None
    target: str | None = Key
    version: str | None = Field(None,min_length=1,max_length=128,pattern=r"^[a-zA-Z0-9_-]+$")
    position_ms: int | None = Field(None,ge=0,le=480000,strict=True)
    airing: UUID | None = None

    @model_validator(mode="after")
    def validate_kind(self):
        if self.event=="play":
            if not self.version or self.position_ms is None or self.target or self.scope:
                raise ValueError("playback_required")
        elif self.version or self.position_ms is not None or self.airing:
            raise ValueError("unexpected_audio")
        elif self.event=="active":
            if self.target or self.scope:
                raise ValueError("unexpected_subject")
        elif not self.target or self.scope in (None,"global"):
            raise ValueError("subject_required")
        return self


class Report(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: Scope = "account"
    target: str | None = Key
    period: Literal["today","yesterday","day","7d","15d","1m","3m","6m","1y","all","range"] = "7d"
    start: date | None = None
    end: date | None = None
    group: Literal["auto","day","week","month"] = "auto"
    compare: StrictBool = False
    export: Literal["csv","xlsx"] | None = None


def origin(db):
    if db.scalar(text("SELECT to_regclass('zrd_extensions.stats_origin') IS NOT NULL")):
        return db.scalar(text("SELECT started_at FROM zrd_extensions.stats_origin"))
    return None


def _lock(db,actor):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:u AS text),313141))"),{"u":actor})


def _touch(db,actor):
    _lock(db,actor)
    db.execute(text("""
        WITH last_visit AS (
            SELECT id FROM zrd_extensions.stats_visits WHERE actor=:actor
            AND seen>=clock_timestamp()-interval '30 minutes' ORDER BY seen DESC LIMIT 1
        ), bumped AS (
            UPDATE zrd_extensions.stats_visits SET seen=clock_timestamp()
            WHERE id IN (SELECT id FROM last_visit) AND seen<clock_timestamp()-interval '45 seconds'
        )
        INSERT INTO zrd_extensions.stats_visits(actor,opened,seen)
        SELECT :actor,statement_timestamp(),statement_timestamp() WHERE NOT EXISTS(SELECT FROM last_visit)
    """),{"actor":actor})


def visit(db,actor):
    # Losing an optional observation must not break a signed Telegram launch or an old slot.
    try:
        with db.begin_nested():
            if origin(db):
                _touch(db,actor)
    except SQLAlchemyError:
        return


def _object(db,scope,key):
    if not key or (len(key)==64 and scope!="account"):
        return None
    if scope=="work":
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.portfolio_works')")):
            return None
        from .portfolio import visible
        return db.execute(text(f"""SELECT w.id,w.owner_id AS owner,w.title,
            ({visible(db, 'w')}) AS public FROM zrd_extensions.portfolio_works w WHERE w.id=:key"""),
            {"key":UUID(key)}).first()
    if scope=="account":
        match = "encode(sha256(uuid_send(u.id)),'hex')=:key" if len(key)==64 else "u.id=:key"
        query = f"""
            SELECT u.id,u.id AS owner,
                   coalesce(nullif(a.name,''),nullif(l.display_name,''),'Участник') AS title,
                   u.city_id IS NOT NULL AND coalesce(p.discoverable,true) AND NOT coalesce(ap.hidden,false) AS public
            FROM users u LEFT JOIN artist_profiles a ON a.user_id=u.id
                LEFT JOIN zrd_extensions.listener_profiles l ON l.user_id=u.id
                LEFT JOIN zrd_extensions.community_profiles p ON p.user_id=u.id
                LEFT JOIN zrd_extensions.artist_pages ap ON ap.user_id=u.id
            WHERE {match}
        """
    else:
        query = {
            "post":"""SELECT id,author_id AS owner,title,visibility='members' AND state<>'hidden' AS public
                FROM zrd_extensions.community_posts WHERE id=:key""",
            "track":"""SELECT t.id,t.owner_id AS owner,v.title,
                t.visible AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL AS public
                FROM tracks t JOIN track_versions v ON v.track_id=t.id WHERE t.id=:key
                ORDER BY (v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL) DESC,v.version_no DESC LIMIT 1""",
            "playlist":"""SELECT p.id,p.owner_id AS owner,p.name AS title,coalesce(v.is_public,false) AS public
                FROM zrd_extensions.playlists p LEFT JOIN zrd_extensions.playlist_visibility v ON v.playlist_id=p.id
                WHERE p.id=:key""",
            "release":"SELECT id,owner_id AS owner,title,visible AS public FROM releases WHERE id=:key",
        }[scope]
    return db.execute(published(db,query) if scope=="track" else text(query),
                      {"key":key if len(key)==64 else UUID(key)}).first()


def _event(db,actor,body):
    record = _object(db,body.scope,body.target)
    # An invalid or hidden object and a duplicate get the same empty response.
    if not record or not record.public or record.owner==actor:
        return
    if body.scope=="work":
        from .portfolio import extended
        if extended(db) and db.scalar(text("""
            SELECT true FROM zrd_extensions.work_reviews
            WHERE work_id=:work AND partner_id=:actor AND public_credit AND decision='accepted'
        """),{"work":record.id,"actor":actor}):
            return
    _lock(db,actor)
    db.execute(text("""
        INSERT INTO zrd_extensions.stats_events(actor,scope,subject,kind)
        SELECT :actor,:scope,:subject,:kind WHERE NOT EXISTS (
            SELECT FROM zrd_extensions.stats_events WHERE actor=:actor AND subject=:subject
            AND kind=:kind AND scope=:scope AND stamp>now()-interval '5 minutes'
        ) AND (SELECT count(*) FROM zrd_extensions.stats_events
               WHERE actor=:actor AND stamp>now()-interval '1 minute')<40
    """),{"actor":actor,"scope":body.scope,"subject":record.id,"kind":body.event})


def _play(db,actor,body):
    # No credit on a fetch, on an ICY marker alone, on a jump or with a client-supplied duration.
    _lock(db,actor)
    args = {"actor":actor,"v":body.version,"air":body.airing,"point":body.position_ms}
    source = db.execute(text(route(db,"""
        SELECT p.station_id,round(u.duration_seconds*1000)::int AS duration,clock_timestamp() AS stamp
        FROM track_versions v JOIN tracks t ON t.id=v.track_id
        JOIN live_uploads u ON u.track_version_id=v.track_version_id
        LEFT JOIN playback_sessions p ON p.playback_session_id=:air AND p.track_version_id=v.track_version_id
        WHERE t.visible AND v.track_version_id=:v AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
          AND u.status='approved' AND u.duration_seconds IS NOT NULL
          AND CASE WHEN CAST(:air AS uuid) IS NULL THEN v.preview_allowed
              ELSE p.station_id IS NOT NULL AND v.broadcast_allowed AND p.created_at<=now()
                  AND coalesce(p.ends_at,p.created_at+u.duration_seconds*interval '1 second')
                      >=now()-interval '2 minutes' END
    ""","manual")),args).first()
    if not source or body.position_ms>source.duration+1000:
        return
    last = db.execute(text("""
        SELECT * FROM zrd_extensions.stats_plays WHERE actor=:actor
        ORDER BY seen DESC LIMIT 1
    """),args).first()
    elapsed = int((source.stamp-last.seen).total_seconds()*1000) if last else 0
    if last and elapsed<500:
        return
    if (not last or last.version_id!=body.version or last.airing!=body.airing
            or elapsed>45_000 or last.finished):
        if last and last.finished and last.version_id==body.version and elapsed<3000:
            return
        # Preserve the mode observed at the start of this listen. A newer
        # scheduler heartbeat must never reclassify past common-air traffic.
        station = source.station_id
        if station == "main":
            from .station_catalog import ready
            if ready(db, "main"):
                station = "main-split"
        db.execute(text("""
            INSERT INTO zrd_extensions.stats_plays(actor,version_id,airing,station,opened,seen,point_ms)
            SELECT :actor,:v,:air,:station,:stamp,:stamp,:point
            WHERE (SELECT count(*) FROM zrd_extensions.stats_plays
                   WHERE actor=:actor AND opened>now()-interval '1 minute')<15
        """),{**args,"station":station,"stamp":source.stamp})
        return
    delta = body.position_ms-last.point_ms
    if delta==0:
        return
    credit = min(delta,elapsed) if 0<delta<=elapsed+1250 else 0
    heard = min(last.heard_ms+credit,source.duration)
    db.execute(text("""
        UPDATE zrd_extensions.stats_plays SET point_ms=:point,seen=:stamp,heard_ms=:heard,finished=:complete
        WHERE id=:id
    """),{**args,"stamp":source.stamp,"id":last.id,"heard":heard,
          "complete":heard>=source.duration*.95 and body.position_ms>=source.duration-1500})


def _shift(day,months):
    year,month = divmod(day.year*12+day.month-1+months,12)
    return date(year,month+1,min(day.day,monthrange(year,month+1)[1]))


def _calendar(body,observed,first):
    now = observed.astimezone(ZONE)
    today = now.date()
    end = today
    p = body.period
    if p=="all":
        start = min(first.astimezone(ZONE).date(),today)
    elif p in ("day","range"):
        start,end = body.start,body.start if p=="day" else body.end
    elif p in ("today","yesterday"):
        end = start = today-DAY if p=="yesterday" else today
    elif p in ("7d","15d"):
        start = today-DAY*(int(p[:-1])-1)
    else:
        start = _shift(today+DAY,-{"1m":1,"3m":3,"6m":6,"1y":12}[p])
    if not start or not end or start>end or end>today or start.year<1970:
        raise HTTPException(422,"invalid_period")
    days = (end-start).days+1
    grain = "hour" if days==1 else body.group
    if grain=="auto":
        grain = "day" if days<=62 else "week" if days<=180 else "month"
    if grain=="day" and days>1096 or grain=="week" and days>7320:
        raise HTTPException(422,"period_too_wide")
    since = datetime.combine(start,time(),ZONE)
    until = min(datetime.combine(end+DAY,time(),ZONE),now)
    previous = since-days*DAY if body.compare and p!="all" else None
    tick = since-DAY*start.weekday() if grain=="week" else since.replace(day=1) if grain=="month" else since
    points = []
    while tick.date()<=end:
        points.append(tick)
        if grain=="month":
            tick=datetime.combine(_shift(tick.date(),1),time(),ZONE)
        else:
            tick+={"week":7*DAY,"day":DAY,"hour":timedelta(hours=1)}[grain]
    return {"since":since,"until":until,"old":previous or since,
            "prev_end":previous+(until-since) if previous else since,
            "grain":grain,"start":start,"end":end,"points":points}


def attach(api,connection,session):
    def member(user=Depends(session)):
        if not allowed(user.role,"participate"):
            raise HTTPException(403,"forbidden")
        return user

    @api.get("/stats/radio")
    def radio(response:Response,user=Depends(member),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not origin(db):
            raise HTTPException(503,"analytics_unavailable")
        rows=db.execute(text(LIVE_STATIONS)).mappings().all()
        return {"stations":rows}

    @api.post("/stats/observe",status_code=204)
    def measure(body:Observation,user=Depends(member),db=Depends(connection)):
        if not origin(db):
            return
        if body.event=="active":
            _touch(db,user.id)
        elif user.city_id:
            if body.event=="play":
                _play(db,user.id,body)
            else:
                _event(db,user.id,body)

    @api.post("/stats/report")
    def report(body:Report,response:Response,user=Depends(member),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not user.city_id:
            raise HTTPException(403,"city_required")
        first = origin(db)
        if not first:
            raise HTTPException(503,"analytics_unavailable")
        staff = allowed(user.role,"statistics")
        if body.scope=="global":
            if not staff or body.target:
                raise HTTPException(403,"forbidden")
            subject,title = None,"Вся платформа"
        else:
            record = _object(db,body.scope,body.target or (str(user.id) if body.scope=="account" else None))
            if not record or (not staff and record.owner!=user.id):
                raise HTTPException(403,"forbidden")
            subject,title = record.id,record.title
        clock = db.execute(text("""
            SELECT clock_timestamp() AS now,least(min(created_at),:first) AS earliest FROM users
        """),{"first":first}).one()
        data = _calendar(body,clock.now,clock.earliest)
        args = {**data,"scope":body.scope,"target":subject,"origin":first,"now":clock.now}
        from .analytics_summary import result
        rows = result(db,args,title,clock.earliest)
        if body.export:
            from .analytics_export import pack
            return pack(rows,body.export)
        return rows
