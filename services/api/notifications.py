"""In-app notifications derived from durable application events."""

import json
from datetime import UTC, datetime, time
from typing import Annotated, Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import Depends, HTTPException, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from sqlalchemy import text

from .votes import rating_source
from .follows import subscriber_projection
from .community import POST_FOLLOW_MATCH
from .listeners import lower_ru
from .settings import current

DbId = Annotated[str, StringConstraints(pattern=r"^[a-z_]+:[a-f0-9-]{36,64}$", max_length=100)]
Clock = Annotated[str, StringConstraints(pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")]
Category = Literal["moderation", "feedback", "radio", "collaboration", "subscription", "requests", "ratings"]


class Fields(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Categories(Fields):
    moderation: StrictBool = True
    feedback: StrictBool = True
    radio: StrictBool = True
    collaboration: StrictBool = True
    subscription: StrictBool = True
    requests: StrictBool = True
    ratings: StrictBool = True


class Preferences(Fields):
    revision: int = Field(default=0, strict=True, ge=0, lt=2**31 - 1)
    categories: Categories = Field(default_factory=Categories)
    quiet: Literal["off", "always", "schedule"] = "off"
    quiet_from: Clock = "22:00"
    quiet_until: Clock = "08:00"
    timezone: str = Field(default="Europe/Samara", min_length=1, max_length=80)

    @model_validator(mode="after")
    def valid_schedule(self):
        try:
            ZoneInfo(self.timezone)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("invalid timezone") from None
        if self.quiet == "schedule" and self.quiet_from == self.quiet_until:
            raise ValueError("quiet schedule endpoints must differ")
        return self


def _quiet_now(preferences, enabled, now):
    if not enabled or preferences.quiet == "off":
        return False
    if preferences.quiet == "always":
        return True
    local = now.astimezone(ZoneInfo(preferences.timezone)).time()
    start = time.fromisoformat(preferences.quiet_from)
    stop = time.fromisoformat(preferences.quiet_until)
    return start <= local < stop if start < stop else start <= local or local < stop


def _preferences(db, uid):
    row = db.execute(text("""
        SELECT revision,settings FROM zrd_extensions.notification_preferences WHERE user_id=:uid
    """), {"uid": uid}).first()
    return Preferences(**row.settings, revision=row.revision) if row else Preferences()


def _enabled(db):
    if not db.scalar(text(
        "SELECT to_regclass('zrd_extensions.notification_preferences') IS NOT NULL"
    )):
        raise HTTPException(503, "notifications_unavailable")
    settings = current(db).settings["notifications"]
    if not settings["in_app"]:
        raise HTTPException(503, "notifications_unavailable")
    return settings["do_not_disturb_supported"]


# Subjects are selected by authenticated UUID. The ID of a comment does not expose its author.
EVENTS = f"""
    WITH rating_groups AS (
        SELECT 'rating:'||encode(sha256(convert_to(v.track_version_id||'/'||
                   CAST(e.created_at AT TIME ZONE 'UTC' AS date)::text,'UTF8')),'hex') AS legacy_id,
               max(e.created_at) AS latest, count(*) AS amount,
               v.title||' · Лайки '||count(*) FILTER (WHERE e.value=1)
                   ||' · Дизлайки '||count(*) FILTER (WHERE e.value=-1) AS title,
               v.track_id,v.track_version_id
        FROM feedback_events e JOIN track_versions v USING(track_version_id)
        WHERE e.active AND v.owner_id=:uid AND e.voter_id<>:uid AND v.withdrawn_at IS NULL
          AND v.approved_at IS NOT NULL
        GROUP BY v.track_version_id,v.track_id,v.title,CAST(e.created_at AT TIME ZONE 'UTC' AS date)
    ), events AS (
        SELECT 'review:'||u.upload_id AS id,'moderation'::text AS category,
               u.status AS kind,u.reviewed_at AS happened_at,u.title,
               'upload'::text AS target,u.upload_id AS track_id,NULL::text AS version
        FROM live_uploads u
        WHERE u.owner_id=:uid AND u.status IN ('approved','rejected') AND u.reviewed_at IS NOT NULL
        UNION ALL
        SELECT 'message:'||m.id,'moderation',m.kind,m.created_at,u.title,
               CASE WHEN m.kind='answer' THEN 'moderation' ELSE 'upload' END,u.upload_id,NULL
        FROM zrd_extensions.moderation_messages m
        JOIN live_uploads u USING(upload_id)
        LEFT JOIN zrd_extensions.moderation_messages q ON q.id=m.reply_to
        WHERE (m.kind='clarification' AND u.owner_id=:uid AND m.actor_id<>:uid)
            OR (m.kind='answer' AND q.actor_id=:uid AND m.actor_id<>:uid AND :staff)
        UNION ALL
        SELECT 'comment:'||encode(sha256(convert_to(c.voter_id::text||c.playback_session_id::text||
               encode(c.comment_hash,'hex'),'UTF8')),'hex'),
               'feedback','comment',c.created_at,v.title,'track',v.track_id,v.track_version_id
        FROM track_versions v
        JOIN playback_sessions p USING(track_version_id)
        JOIN feedback_comments c USING(playback_session_id)
        WHERE v.owner_id=:uid AND c.voter_id<>:uid
        UNION ALL
        SELECT 'air_start:'||p.playback_session_id,'radio','air_start',
               p.created_at,v.title,'track',v.track_id,v.track_version_id
        FROM track_versions v JOIN playback_sessions p USING(track_version_id)
        WHERE v.owner_id=:uid AND p.created_at<=clock_timestamp()
        UNION ALL
        SELECT 'air_end:'||p.playback_session_id,'radio','air_end',
               following.created_at,v.title,'track',v.track_id,v.track_version_id
        FROM track_versions v JOIN playback_sessions p USING(track_version_id)
        JOIN LATERAL (
            SELECT s.created_at FROM playback_sessions s
            WHERE s.station_id=p.station_id AND s.created_at>p.created_at
                AND s.created_at<=clock_timestamp() AND s.sequence>p.sequence
            ORDER BY s.created_at LIMIT 1
        ) following ON true
        WHERE v.owner_id=:uid
        UNION ALL
        SELECT 'material:'||r.id,'requests','material',r.created_at,'Материалы для рассмотрения',
               'requests',r.id,NULL
        FROM zrd_extensions.label_requests r JOIN zrd_extensions.label_cases l ON l.id=r.case_id
        WHERE l.artist_id=:uid AND r.actor_id<>:uid
        UNION ALL
        SELECT 'response:'||encode(sha256(uuid_send(p.id)||uuid_send(r.applicant_id)),'hex'),
               'collaboration','response',r.created_at,
               CASE WHEN r.state='completed' THEN p.title||' · Результат подтверждён' ELSE p.title END,
               'collaboration',p.id,NULL
        FROM zrd_extensions.community_responses r JOIN zrd_extensions.community_posts p ON p.id=r.post_id
        WHERE p.author_id=:uid AND r.applicant_id<>:uid AND p.state<>'hidden' AND r.state<>'withdrawn'
        UNION ALL
        SELECT 'award:'||e.id,'ratings','award',e.created_at,'+'||e.points||' к репутации',
               'reputation',NULL,NULL
        FROM zrd_extensions.reputation_events e WHERE e.beneficiary_id=:uid AND e.points>0
        UNION ALL
        SELECT 'follow:'||encode(sha256(uuid_send(f.user_id)||uuid_send(CAST(:uid AS uuid))),'hex'),
               'subscription','follow',f.created_at,__subscriber_name__,'music',NULL,__subscriber_handle__
        FROM zrd_extensions.community_follows f __subscriber_join__
        WHERE f.kind='artist' AND f.subject=CAST(:uid AS text) AND f.user_id<>:uid
        UNION ALL
        -- Receipts are insert-only. Preserve a pre-upgrade receipt for the votes it
        -- covered. A stale client cannot acknowledge a later revision of the digest.
        SELECT CASE WHEN prior.read_at>=g.latest THEN g.legacy_id
                    ELSE 'rating:'||encode(sha256(convert_to(g.legacy_id,'UTF8')||
                        timestamptz_send(g.latest)||int8send(g.amount)),'hex') END,
               'ratings','rating',g.latest,g.title,'track',g.track_id,g.track_version_id
        FROM rating_groups g LEFT JOIN zrd_extensions.notification_read prior
          ON prior.user_id=:uid AND prior.event_id=g.legacy_id
        UNION ALL
        SELECT 'interest_post:'||p.id,'subscription','interest_post',p.created_at,p.title,
               CASE p.kind WHEN 'release' THEN 'releases' WHEN 'event' THEN 'events' ELSE p.kind END,
               p.id,NULL
        FROM zrd_extensions.community_posts p
        LEFT JOIN users u ON u.id=p.author_id
        LEFT JOIN cities c ON c.id=u.city_id AND c.active
        LEFT JOIN zrd_extensions.artist_details d ON d.user_id=p.author_id
        WHERE p.kind<>'boost' AND p.visibility='members' AND p.state<>'hidden' AND p.author_id<>:uid
          AND EXISTS (SELECT FROM zrd_extensions.community_follows f
                      WHERE f.user_id=:uid AND f.created_at<=p.created_at AND ({POST_FOLLOW_MATCH}))
        UNION ALL
        SELECT 'interest_track:'||encode(sha256(convert_to(v.track_version_id,'UTF8')),'hex'),
               'subscription','interest_track',v.approved_at,v.title,'track',t.id,v.track_version_id
        FROM tracks t JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
        JOIN live_uploads l ON l.track_version_id=v.track_version_id AND l.track_id=t.id AND l.owner_id=t.owner_id
        LEFT JOIN zrd_extensions.upload_details details ON details.upload_id=l.upload_id
        LEFT JOIN users u ON u.id=t.owner_id
        LEFT JOIN cities c ON c.id=u.city_id AND c.active
        LEFT JOIN zrd_extensions.artist_details d ON d.user_id=u.id
        LEFT JOIN zrd_extensions.community_profiles profile ON profile.user_id=u.id
        WHERE t.owner_id<>:uid AND t.visible AND v.withdrawn_at IS NULL
          AND v.approved_at IS NOT NULL AND l.status='approved'
          AND NOT EXISTS (SELECT FROM track_versions later WHERE later.track_id=t.id
                          AND later.approved_at IS NOT NULL AND later.version_no>v.version_no)
          AND EXISTS (SELECT FROM zrd_extensions.community_follows f
                      WHERE f.user_id=:uid AND f.created_at<=v.approved_at AND (
                (f.kind='artist' AND f.subject=CAST(t.owner_id AS text) AND coalesce(profile.discoverable,true))
                OR (f.kind='city' AND d.info->>'public_city'='true' AND f.subject={lower_ru('c.canonical_name')})
                OR (f.kind='genre' AND (f.subject={lower_ru('v.genre')} OR EXISTS (
                    SELECT FROM jsonb_array_elements_text(details.details->'genres') g(name)
                    WHERE {lower_ru('g.name')}=f.subject)))
                OR (f.kind='style' AND (f.subject={lower_ru('v.style')} OR EXISTS (
                    SELECT FROM jsonb_array_elements_text(details.details->'styles') s(name)
                    WHERE {lower_ru('s.name')}=f.subject)))))
"""

RESPONSE_EVENTS = """
        UNION ALL
        SELECT 'response_state:'||e.id,'collaboration','response_'||e.state,e.happened_at,p.title,
               'collaboration',p.id,NULL
        FROM zrd_extensions.community_response_events e
        JOIN zrd_extensions.community_posts p ON p.id=e.post_id
        WHERE p.kind='collaboration' AND p.state<>'hidden' AND (
            (e.state='withdrawn' AND p.author_id=:uid AND e.applicant_id<>:uid)
            OR (e.state<>'withdrawn' AND e.applicant_id=:uid AND p.visibility='members'))
"""


def _associated(db):
    """Build projections only for installed relations. Private messages and reasons never leave their object."""
    from . import portfolio
    relations=set(db.scalars(text("""
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='zrd_extensions' AND c.relkind IN ('r','v')
    """)))
    sql="""
        UNION ALL
        SELECT 'post_comment:'||c.id,'feedback','post_comment',c.created_at,p.title,
               CASE p.kind WHEN 'release' THEN 'releases' WHEN 'event' THEN 'events' ELSE p.kind END,p.id,NULL
        FROM zrd_extensions.community_comments c JOIN zrd_extensions.community_posts p ON p.id=c.post_id
        WHERE p.author_id=:uid AND c.author_id<>:uid AND NOT c.hidden AND p.state<>'hidden'
          AND p.kind IN ('collaboration','release','event','experience')
    """
    if "feedback_details" in relations:
        sql+="""
            UNION ALL
            SELECT 'details:'||d.id,'feedback',
                   CASE WHEN d.reply_to IS NULL THEN 'feedback_private' ELSE 'feedback_reply' END,
                   d.created_at,v.title,'private/'||coalesce(d.reply_to,d.id),v.track_id,v.track_version_id
            FROM zrd_extensions.feedback_details d
            JOIN track_versions v ON v.track_id=d.track_id AND v.track_version_id=d.version
            JOIN tracks t ON t.id=v.track_id AND t.owner_id=v.owner_id
            LEFT JOIN zrd_extensions.feedback_details parent ON parent.id=d.reply_to
                AND parent.track_id=d.track_id AND parent.version=d.version
                AND parent.public_id IS NULL AND parent.reply_to IS NULL
            WHERE d.public_id IS NULL AND d.author<>:uid AND t.visible
              AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
              AND ((d.reply_to IS NULL AND v.owner_id=:uid)
                   OR (parent.author=:uid AND d.author=v.owner_id))
        """
    if "material_decisions" in relations:
        sql+="""
            UNION ALL
            SELECT 'material_decision:'||m.id,'moderation','material_'||m.action,m.stamp,
                   'Решение доступно в разделе материалов','materials',m.object_id,m.kind
            FROM zrd_extensions.material_decisions m
            WHERE m.owner_id=:uid AND m.actor<>m.owner_id
              AND m.action IN ('approved','returned','clarify','rejected','hidden','trashed','restored')
        """
    if "release_announcements" in relations:
        sql+=f"""
            UNION ALL
            SELECT 'release:'||r.id,'subscription','release',n.published_at,r.title,
                   'artist/'||r.owner_id,r.id,NULL
            FROM zrd_extensions.release_announcements n
            JOIN releases r ON r.id=n.release_id AND r.owner_id=n.owner_id
            JOIN artist_profiles profile ON profile.user_id=r.owner_id AND profile.name<>''
            WHERE r.visible AND r.owner_id<>:uid AND NOT EXISTS (
                SELECT FROM zrd_extensions.community_profiles hidden
                WHERE hidden.user_id=r.owner_id AND NOT hidden.discoverable)
              AND NOT EXISTS (SELECT FROM zrd_extensions.artist_pages a
                              WHERE a.user_id=r.owner_id AND a.hidden)
              AND EXISTS (
                SELECT FROM zrd_extensions.community_follows f
                WHERE f.user_id=:uid AND f.created_at<=n.published_at AND (
                    (f.kind='artist' AND f.subject=r.owner_id::text)
                    OR (f.kind='genre' AND f.subject={lower_ru('r.genre')})
                    OR (f.kind='style' AND f.subject={lower_ru('r.style')})))
        """
    if "report_actions" in relations:
        sql+="""
            UNION ALL
            SELECT 'report:'||d.id,'moderation',
                   CASE d.phase WHEN 'review' THEN 'report_review' ELSE 'report_decision' END,
                   d.created_at,'Откройте обращение, чтобы посмотреть решение','reports',c.id,NULL
            FROM zrd_extensions.report_actions d JOIN zrd_extensions.cases c ON c.id=d.case_id
            WHERE c.kind='complaint' AND d.phase IN ('decision','review')
              AND :uid IN (c.creator,c.artist) AND d.actor_id<>:uid
        """
    if "reputation_corrections" in relations:
        sql+="""
            UNION ALL
            SELECT 'correction:'||c.id,'ratings','correction',c.created_at,
                   'Основание доступно в истории репутации','reputation',NULL,NULL
            FROM zrd_extensions.reputation_corrections c WHERE c.beneficiary_id=:uid
        """
    if "track_publication_events" in relations:
        sql+="""
            UNION ALL
            SELECT 'edition:'||e.id,'moderation',
                   CASE WHEN e.status='published' THEN 'edition_approved' ELSE 'edition_returned' END,
                   e.created_at,v.title,'track',v.track_id,v.track_version_id
            FROM zrd_extensions.track_publication_events e
            JOIN zrd_extensions.track_publication_attempts a ON a.id=e.attempt_id
            JOIN track_versions v ON v.track_version_id=a.track_version_id AND v.owner_id=a.owner_id
            WHERE a.owner_id=:uid AND e.actor_id<>:uid AND e.status IN ('published','rejected')
              AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
        """
    if "work_reviews" in relations:
        sql+=f"""
            UNION ALL
            SELECT 'contribution:'||w.id,'collaboration','contribution',w.created_at,
                   w.title,'works',w.id,NULL
            FROM zrd_extensions.work_reviews r JOIN zrd_extensions.portfolio_works w ON w.id=r.work_id
            WHERE r.partner_id=:uid AND w.owner_id<>:uid AND NOT w.hidden AND {portfolio.available()}
              AND r.decision IS NULL
            UNION ALL
            SELECT 'work_decision:'||encode(sha256(uuid_send(w.id)||uuid_send(r.partner_id)
                       ||convert_to(r.decision,'UTF8')),'hex'),
                   'collaboration',CASE r.decision WHEN 'accepted' THEN 'work_confirmed' ELSE 'work_declined' END,
                   r.decided_at,w.title,'works',w.id,NULL
            FROM zrd_extensions.work_reviews r JOIN zrd_extensions.portfolio_works w ON w.id=r.work_id
            WHERE w.owner_id=:uid AND r.partner_id<>:uid AND NOT w.hidden
              AND r.decision IS NOT NULL AND r.decided_at IS NOT NULL
        """
    return sql


def _events(db):
    response_events = db.scalar(text("SELECT to_regclass('zrd_extensions.community_response_events')"))
    from . import moments
    answers = db.scalar(text("SELECT to_regclass('zrd_extensions.feedback_answers')"))
    link = "LEFT JOIN zrd_extensions.feedback_answers fa ON fa.moment_id=m.id" if answers else ""
    reply = "(p.author=:uid OR fa.recipient=:uid)" if answers else "p.author=:uid"
    discussion = "" if not moments.installed(db) else f"""
        UNION ALL
        SELECT 'moment:'||m.id,'feedback',
               CASE WHEN {reply} THEN 'moment_reply' ELSE 'moment' END,
               m.created_at,v.title || CASE WHEN m.position_ms IS NULL THEN ''
                    ELSE ' · '||(m.position_ms/60000)::text||':'||lpad(((m.position_ms/1000)%60)::text,2,'0')
               END,'track',m.track_id,m.version
        FROM zrd_extensions.moments m
        JOIN track_versions v ON m.version=v.track_version_id AND v.track_id=m.track_id
        JOIN tracks t ON t.id=m.track_id
        LEFT JOIN zrd_extensions.moments p ON p.id=m.parent_id AND p.state='visible'
        {link}
        WHERE m.author<>:uid AND m.body IS NOT NULL AND {moments.VISIBLE}
            AND (v.owner_id=:uid OR {reply}) AND t.visible
            AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
    """
    handle, subscribers, name = subscriber_projection(db)
    events = EVENTS.replace("feedback_events", rating_source(db)).replace("__subscriber_handle__", handle)
    events = events.replace("__subscriber_join__", subscribers).replace("__subscriber_name__", name)
    if db.scalar(text("SELECT to_regclass('zrd_extensions.effective_reputation')")):
        events = events.replace("zrd_extensions.reputation_events e","zrd_extensions.effective_reputation e")
    projects = ""
    if db.scalar(text("SELECT to_regclass('zrd_extensions.collaboration_projects')")):
        from . import projects as collaboration
        projects = """
            UNION ALL
            SELECT 'project_invite:'||j.id,'collaboration','project_invite',j.created_at,
                   'Откройте входящие предложения','projects',j.id,NULL
            FROM zrd_extensions.collaboration_projects j
            WHERE j.partner=:uid AND j.state='invited'
        """
        projects += collaboration.notification_rows() if collaboration.teams(db) else """
            UNION ALL
            SELECT 'project_change:'||e.id,'collaboration','project_'||e.action,e.stamp,
                   'Мои коллаборации','projects',j.id,NULL
            FROM zrd_extensions.collaboration_projects j
            JOIN zrd_extensions.collaboration_events e ON e.project_id=j.id
            WHERE :uid IN (j.initiator,j.partner) AND e.actor<>:uid
              AND (e.action IN ('accept','decline','resolve','dispute','review')
                   OR (e.action='confirm' AND NOT j.from_response AND j.state IN ('active','completed')))
        """
    return events + (RESPONSE_EVENTS if response_events else "") + projects + discussion + _associated(db) + ")"


INBOX = """
    , inbox AS (
        SELECT e.*,r.read_at
        FROM events e LEFT JOIN zrd_extensions.notification_read r ON r.user_id=:uid AND r.event_id=e.id
        WHERE e.category=ANY(:categories)
    )
"""


def _waiting_for_first_air(db, uid, rows):
    reviews = [row.id.removeprefix("review:") for row in rows if row.kind == "approved"]
    if not reviews:
        return set()
    return set(db.execute(text("""
        SELECT 'review:'||u.upload_id
        FROM live_uploads u JOIN tracks t ON t.id=u.track_id AND t.owner_id=u.owner_id
        JOIN track_versions v ON v.track_version_id=u.track_version_id AND v.track_id=t.id AND v.owner_id=t.owner_id
        WHERE u.owner_id=:uid AND CAST(u.upload_id AS text)=ANY(:reviews)
          AND t.visible AND u.status='approved' AND u.rights_music AND u.rights_radio
          AND v.approved_at IS NOT NULL AND v.broadcast_allowed AND v.withdrawn_at IS NULL
          AND NOT EXISTS (SELECT FROM track_versions later WHERE later.track_id=t.id
                          AND later.approved_at IS NOT NULL AND later.version_no>v.version_no)
          AND NOT EXISTS (SELECT FROM playback_sessions s WHERE s.track_version_id=v.track_version_id)
    """), {"uid": uid, "reviews": reviews}).scalars())


def _item(row, waiting):
    destination = "#" + row.target
    focus = row.track_id
    if row.target == "track" or row.target.startswith("private/"):
        destination = f"#track/{row.track_id}/version/{quote(row.version, safe='')}"
        focus = None if row.target == "track" else row.target.split("/", 1)[1]
    if row.kind == "follow":
        focus = row.version
    return {"id": row.id, "category": row.category, "kind": row.kind, "title": row.title,
            "happened_at": row.happened_at, "read_at": row.read_at, "href": destination,
            **({"focus":focus} if focus else {}),
            **({"related_href":"#following"} if row.kind=="follow" else {}),
            **({"object_kind":row.version} if row.target=="materials" else {}),
            **({"waiting_for_first_air": True} if row.id in waiting else {})}


def attach(api, connection, session):
    @api.get("/notifications")
    def inbox(response: Response, before: Annotated[DbId | None, Query()] = None,
              limit: Annotated[int, Query(ge=1, le=50)] = 25,
              unread: bool = False, category: Category | None = None, user=Depends(session), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        quiet_allowed = _enabled(db)
        prefs = _preferences(db, user.id)
        categories = [name for name, enabled in prefs.categories.model_dump().items() if enabled]
        args = {"uid": user.id, "staff": user.role in {"owner", "admin"}, "categories": categories,
                "before": before, "limit": limit+1, "unread": unread, "category": category}
        inbox = _events(db) + INBOX
        rows = db.execute(text(inbox + """
            SELECT * FROM inbox i
            WHERE (NOT :unread OR i.read_at IS NULL)
              AND (CAST(:category AS text) IS NULL OR i.category=:category) AND
                (CAST(:before AS text) IS NULL OR (i.happened_at,i.id)<
                    (SELECT happened_at,id FROM inbox WHERE id=:before))
            ORDER BY i.happened_at DESC,i.id DESC LIMIT :limit
        """), args).all()
        count = db.scalar(text(inbox + "SELECT count(*) FROM inbox WHERE read_at IS NULL"), args)
        waiting = _waiting_for_first_air(db, user.id, rows[:limit])
        return {"items": [_item(row, waiting) for row in rows[:limit]],
                "before": rows[limit-1].id if len(rows) > limit else None,
                "unread": count, "quiet_now": _quiet_now(prefs, quiet_allowed, datetime.now(UTC)),
                "quiet_supported": quiet_allowed, "preferences": prefs}

    @api.put("/notifications/read")
    def read_all(user=Depends(session), db=Depends(connection)):
        _enabled(db)
        prefs = _preferences(db, user.id)
        categories = [name for name, enabled in prefs.categories.model_dump().items() if enabled]
        # One statement snapshots the visible inbox. Concurrent and retried receipts are harmless.
        count = db.execute(text(_events(db) + INBOX + """
            INSERT INTO zrd_extensions.notification_read(user_id,event_id)
            SELECT :uid,i.id FROM inbox i WHERE i.read_at IS NULL ORDER BY i.id
            ON CONFLICT DO NOTHING
        """), {"uid": user.id, "staff": user.role in {"owner", "admin"}, "categories": categories}).rowcount
        return {"read": True, "count": count}

    @api.put("/notifications/read/{event_id}")
    def read(event_id: Annotated[DbId, Path()], user=Depends(session), db=Depends(connection)):
        _enabled(db)
        args = {"uid": user.id, "staff": user.role in {"owner", "admin"}, "id": event_id}
        issued = db.scalar(text(_events(db) + "SELECT true FROM events WHERE id=:id"), args)
        if not issued:
            raise HTTPException(404, "not_found")
        db.execute(text("""
            INSERT INTO zrd_extensions.notification_read(user_id,event_id) VALUES (:uid,:id)
            ON CONFLICT DO NOTHING
        """), args)
        return {"read": True}

    @api.put("/notifications/preferences")
    def preferences(body: Preferences, user=Depends(session), db=Depends(connection)):
        quiet_allowed = _enabled(db)
        if not quiet_allowed and body.quiet != "off":
            saved = _preferences(db, user.id)
            if (body.quiet, body.quiet_from, body.quiet_until, body.timezone) != (
                saved.quiet, saved.quiet_from, saved.quiet_until, saved.timezone
            ):
                raise HTTPException(422, "quiet_unavailable")
        args = {"uid": user.id, "revision": body.revision,
                "settings": json.dumps(body.model_dump(exclude={"revision"}))}
        if body.revision == 0:
            revision = db.scalar(text("""
                INSERT INTO zrd_extensions.notification_preferences(user_id,revision,settings)
                VALUES (:uid,1,CAST(:settings AS jsonb)) ON CONFLICT DO NOTHING RETURNING revision
            """), args)
        else:
            revision = db.scalar(text("""
                UPDATE zrd_extensions.notification_preferences SET revision=revision+1,settings=CAST(:settings AS jsonb)
                WHERE user_id=:uid AND revision=:revision RETURNING revision
            """), args)
        if revision is None:
            raise HTTPException(409, "stale_revision")
        return body.model_copy(update={"revision": revision})
