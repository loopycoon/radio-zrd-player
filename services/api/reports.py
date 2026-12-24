"""Handle existing complaint receipts and independent appeals without imposing sanctions."""
import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from pydantic import Field, StringConstraints
from sqlalchemy import text

from .access import allowed
from .feedback import _valid_session
from .music import COMMENT_KEY, COMMENT_SOURCE
from .studio import Fields, audit

Target = Literal["track", "comment", "profile", "project"]
Category = Literal["rights", "genre", "spam", "abuse", "manipulation", "fraud", "other"]
State = Literal["open", "decided", "appealed", "reviewed"]
Scope = Literal["mine", "staff"]
Page = Annotated[int, Query(ge=1, le=500)]
Reason = Annotated[str, StringConstraints(
    strip_whitespace=True, min_length=3, max_length=1500, pattern=r"^[^\x00]+$")]
PAGE_SIZE = 25
SNAPSHOT = """
    SELECT c.id,c.report_kind AS target_kind,COALESCE(c.version_id,c.report_target) AS target,
           COALESCE(c.report_category,'other') AS category,c.creator,c.artist,c.reason,c.created_at,
           v.title,d.outcome AS decision,d.actor_id AS decider,a.actor_id AS appellant,r.outcome AS review,
           CASE
             WHEN r.id IS NOT NULL THEN 'reviewed'
             WHEN a.id IS NOT NULL THEN 'appealed'
             WHEN d.id IS NOT NULL THEN 'decided'
             ELSE 'open'
           END AS state
    FROM zrd_extensions.cases c
    LEFT JOIN track_versions v ON v.track_version_id=c.version_id
    LEFT JOIN zrd_extensions.report_actions d ON d.case_id=c.id AND d.phase='decision'
    LEFT JOIN zrd_extensions.report_actions a ON a.case_id=c.id AND a.phase='appeal'
    LEFT JOIN zrd_extensions.report_actions r ON r.case_id=c.id AND r.phase='review'
    WHERE c.kind='complaint'
"""


class Complaint(Fields):
    kind: Target
    target: str = Field(min_length=1, max_length=128)
    category: Category
    reason: Reason


class Explanation(Fields):
    reason: Reason


class Decision(Explanation):
    outcome: Literal["supported", "dismissed"]


class Review(Explanation):
    outcome: Literal["uphold", "overturn"]


def _uuid(target):
    try:
        return str(UUID(target))
    except ValueError:
        raise HTTPException(422, "invalid_body") from None


def _target(db, kind, value):
    if kind == "track":
        query = """
            SELECT v.owner_id FROM track_versions v JOIN tracks t ON t.id=v.track_id
            WHERE v.track_version_id=:target AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
              AND t.visible
        """
    elif kind == "comment" and re.fullmatch(r"[a-f0-9]{64}", value):
        query = f"""
            SELECT c.voter_id {COMMENT_SOURCE}
            JOIN track_versions v USING(track_version_id) JOIN tracks t ON t.id=v.track_id
            WHERE {COMMENT_KEY}=:target AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
              AND t.visible
        """
    else:
        value = _uuid(value)
        if kind == "comment":
            from . import moments
            if subject := moments.visible_author(db,value):
                return value, subject
            query = """
                SELECT c.author_id FROM zrd_extensions.community_comments c
                JOIN zrd_extensions.community_posts p ON p.id=c.post_id
                WHERE c.id=:target AND NOT c.hidden AND p.state<>'hidden' AND p.visibility='members'
            """
        elif kind == "profile":
            query = "SELECT user_id FROM artist_profiles WHERE user_id=:target"
        else:
            query = """
                SELECT author_id FROM zrd_extensions.community_posts
                WHERE id=:target AND state<>'hidden' AND visibility='members'
            """
    subject = db.scalar(text(query), {"target": value})
    if subject is None:
        raise HTTPException(404, "not_found")
    return value, subject


def _staff(user):
    return bool(user.city_id) and allowed(user.role, "reports")


def _access(row, user):
    involved = user.id in (row.creator, row.artist)
    staff = _staff(user) and not involved
    reporter = user.id == row.creator
    if not (staff or reporter or (row.decision and user.id == row.artist)):
        raise HTTPException(404, "not_found")
    return staff, reporter


def _result(row, user, staff, reporter):
    appeal_party = row.creator if row.decision == "dismissed" else row.artist
    return {"id":row.id, "target_kind":row.target_kind, "target":row.target, "category":row.category,
            "title":row.title, "created_at":row.created_at, "state":row.state,
            "decision":row.decision, "review":row.review, "evidence":row.reason if staff or reporter else None,
            "can_decide":staff and row.state == "open",
            "can_appeal":row.state == "decided" and user.id == appeal_party,
            "can_review":staff and row.state == "appealed" and user.id != row.decider}


def _row(db, case_id):
    row = db.execute(text(SNAPSHOT+" AND c.id=:id"), {"id":case_id}).first()
    if row is None:
        raise HTTPException(404, "not_found")
    return row


def _write(db, request, user, case_id, phase, outcome, reason):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:id AS text),741280))"), {"id":case_id})
    _valid_session(db, user)
    row = _row(db, case_id)
    staff, reporter = _access(row, user)
    flags = _result(row, user, staff, reporter)
    if phase == "review" and (not staff or user.id == row.decider):
        raise HTTPException(403, "forbidden")
    if phase == "decision" and not staff:
        raise HTTPException(403, "forbidden")
    if phase == "appeal" and user.id not in (row.creator, row.artist):
        raise HTTPException(403, "forbidden")
    args = {"id":case_id, "actor":user.id, "phase":phase, "outcome":outcome, "reason":reason}
    previous = db.execute(text("""
        SELECT id,actor_id,outcome,reason FROM zrd_extensions.report_actions WHERE case_id=:id AND phase=:phase
    """), args).first()
    if previous:
        if (previous.actor_id, previous.outcome, previous.reason) == (user.id, outcome, reason):
            return {"id":previous.id}
        raise HTTPException(409, "report_transition")
    gate = {"decision":"can_decide", "appeal":"can_appeal", "review":"can_review"}[phase]
    if not flags[gate]:
        raise HTTPException(409, "report_transition")
    event = db.scalar(text("""
        INSERT INTO zrd_extensions.report_actions(case_id,actor_id,phase,outcome,reason)
        VALUES(:id,:actor,:phase,:outcome,:reason) RETURNING id
    """), args)
    audit(db, request, user, "reports." + phase, case_id, {"outcome":outcome} if outcome else {"appealed":True})
    return {"id":event}


def attach(api, connection, session):
    def enabled(user=Depends(session), db=Depends(connection)):
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.report_actions') IS NOT NULL")):
            raise HTTPException(503, "reports_unavailable")
        return user

    @api.post("/reports")
    def report(body: Complaint, request: Request, user=Depends(enabled), db=Depends(connection)):
        if not user.city_id:
            raise HTTPException(403, "city_required")
        if "\0" in body.target:
            raise HTTPException(422, "invalid_body")
        target, subject = _target(db, body.kind, body.target)
        if subject == user.id:
            raise HTTPException(403, "forbidden")
        args = {"uid":user.id, "subject":subject, "kind":body.kind, "target":target,
                "category":body.category, "reason":body.reason}
        report_id = db.scalar(text("""
            INSERT INTO zrd_extensions.cases
                (version_id,creator,artist,kind,reason,report_kind,report_target,report_category)
            VALUES(CASE WHEN :kind='track' THEN :target END,:uid,:subject,'complaint',:reason,
                :kind,CASE WHEN :kind<>'track' THEN :target END,:category)
            ON CONFLICT DO NOTHING RETURNING id
        """), args)
        if report_id:
            audit(db, request, user, "reports.received", report_id, {"category":body.category, "target_kind":body.kind})
            return {"id":report_id}
        duplicate = db.scalar(text("""
            SELECT id FROM zrd_extensions.cases
            WHERE creator=:uid AND kind='complaint' AND report_kind=:kind
              AND (version_id=:target OR report_target=:target)
        """), args)
        return {"id":duplicate}

    @api.get("/reports")
    def listing(scope: Scope = "mine", state: State | None = None, page: Page = 1,
                user=Depends(enabled), db=Depends(connection)):
        if scope == "staff" and not _staff(user):
            raise HTTPException(403, "forbidden")
        rows = db.execute(text(f"""
            SELECT * FROM ({SNAPSHOT}) q
            WHERE ((:staff AND q.creator<>:uid AND q.artist<>:uid) OR
                   (NOT :staff AND (q.creator=:uid OR (q.artist=:uid AND q.decision IS NOT NULL))))
              AND (CAST(:state AS text) IS NULL OR q.state=:state)
            ORDER BY q.created_at DESC,q.id LIMIT :limit OFFSET :offset
        """), {"uid":user.id, "staff":scope=="staff", "state":state,
               "limit":PAGE_SIZE+1, "offset":(page-1)*PAGE_SIZE}).all()
        return {"items":[_result(row,user,*_access(row,user)) for row in rows[:PAGE_SIZE]],
                "has_more":len(rows)>PAGE_SIZE}

    @api.get("/reports/{case_id}")
    def details(case_id: UUID, user=Depends(enabled), db=Depends(connection)):
        row = _row(db, case_id)
        staff, reporter = _access(row, user)
        history = db.execute(text("""
            SELECT phase,outcome,reason,created_at FROM zrd_extensions.report_actions
            WHERE case_id=:id AND (phase<>'appeal' OR :staff OR actor_id=:uid)
            ORDER BY created_at,id
        """), {"id":case_id, "uid":user.id, "staff":staff}).mappings().all()
        result = {**_result(row,user,staff,reporter), "history":history}
        if staff and row.target_kind=="comment" and len(row.target)==36:
            from . import moments
            if moments.installed(db):
                record = db.execute(text("""
                    SELECT state='hidden' AS hidden,coalesce(body,emoji) AS body,position_ms
                    FROM zrd_extensions.moments WHERE id=:id AND author=:subject AND state<>'deleted'
                """),{"id":row.target,"subject":row.artist}).mappings().first()
                if record:
                    result["moment"] = record
        return result

    @api.post("/reports/{case_id}/decision")
    def decide(case_id: UUID, body: Decision, request: Request, user=Depends(enabled), db=Depends(connection)):
        return _write(db, request, user, case_id, "decision", body.outcome, body.reason)

    @api.post("/reports/{case_id}/appeal")
    def appeal(case_id: UUID, body: Explanation, request: Request, user=Depends(enabled), db=Depends(connection)):
        return _write(db, request, user, case_id, "appeal", None, body.reason)

    @api.post("/reports/{case_id}/review")
    def review(case_id: UUID, body: Review, request: Request, user=Depends(enabled), db=Depends(connection)):
        return _write(db, request, user, case_id, "review", body.outcome, body.reason)
