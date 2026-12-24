"""Reputation from a real comment or an explicitly confirmed contribution."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints
from sqlalchemy import text

from services.worker.rules import ReputationEvent, reputation_change

from .votes import rating_source
from .access import allowed
from .feedback import Identifier, _valid_session
from .music import COMMENT_KEY
from .settings import current
from .studio import Fields, audit

ReviewKey = Annotated[str, StringConstraints(pattern=r"^[a-f0-9]{64}$")]
Scope = Literal["author", "moderator"]
Page = Annotated[int, Query(ge=1, le=500)]
PAGE_SIZE = 25
REVIEW_KINDS = ("useful_review_by_author", "useful_review_by_moderator")
FEEDBACK = """
    FROM feedback_comments c
    JOIN playback_sessions p USING(playback_session_id)
    JOIN feedback_versions f USING(track_version_id)
    LEFT JOIN track_versions v USING(track_version_id)
"""


class Mark(Fields):
    scope: Scope
    airing_id: UUID


class Confirm(Fields):
    evidence: Literal["completed", "work", "materials", "consultation"]


def _review_scope(user, scope):
    if scope == "moderator" and not allowed(user.role, "comments"):
        raise HTTPException(403, "forbidden")
    return "useful_review_by_" + scope


def _page(rows):
    return {"items": rows[:PAGE_SIZE], "has_more": len(rows) > PAGE_SIZE}


def _bounds(page):
    return {"limit": PAGE_SIZE + 1, "offset": (page - 1) * PAGE_SIZE}


class Correction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ids: list[UUID] = Field(min_length=1, max_length=2)
    total: int = Field(strict=True, gt=0)
    reason: Literal["mistake", "unconfirmed", "duplicate"]
    confirm: StrictBool


def lock_contribution(db, user, source, beneficiary):
    # One lock covers all confirmations of the same review, including a concurrent author/moderator pair.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,732411))"),
               {"key": source + ":" + str(beneficiary)})
    _valid_session(db, user)


def _award(db, *, kind, source, beneficiary, user, evidence=None):
    lock_contribution(db, user, source, beneficiary)
    if db.scalar(text("""
        SELECT EXISTS(SELECT FROM zrd_extensions.reputation_corrections
            WHERE source_id=:source AND beneficiary_id=:beneficiary)
    """), {"source":source, "beneficiary":beneficiary}):
        raise HTTPException(409, "reputation_corrected")
    args = {"source": source, "beneficiary": beneficiary, "kind": kind, "actor": user.id,
            "evidence": evidence}
    existing = db.execute(text("""
        SELECT kind,points FROM zrd_extensions.reputation_events
        WHERE source_id=:source AND beneficiary_id=:beneficiary
    """), args).all()
    ledger = [ReputationEvent(row.kind, source, str(beneficiary), row.points, False) for row in existing]
    revision = current(db)
    outcome, event = reputation_change(revision.settings, ledger, kind=kind, source_id=source,
                                       beneficiary_id=str(beneficiary), confirmed=True)
    if outcome == "duplicate":
        return None
    # Award a review once at the highest confirmed tier, retaining the actual historical credit.
    previous = sum(row.points for row in existing if row.kind in REVIEW_KINDS) if kind in REVIEW_KINDS else 0
    points = max(0, event.points - previous)
    return db.execute(text("""
        INSERT INTO zrd_extensions.reputation_events
             (kind,source_id,beneficiary_id,actor_id,points,config_revision,evidence)
        VALUES(:kind,:source,:beneficiary,:actor,:points,:revision,:evidence)
        ON CONFLICT(kind,source_id,beneficiary_id) DO NOTHING RETURNING id,points
    """), {**args, "points": points, "revision": revision.revision}).one_or_none()


def _specialties(db, uid, page):
    """Confirmed roles and reviews only. The effective award ledger owns the points."""
    from . import listeners, projects

    if not projects.installed(db):
        return {"specialties": [], **_page([])}
    team = projects.teams(db)
    directed = f"""LEFT JOIN {projects.R} r ON r.project_id=j.id
        AND r.author=colleague.user_id AND r.recipient=:uid""" if team else ""
    personal = "r.body," if team else ""
    # Old two-person projects keep the review on its writer. Team reviews are
    # addressed to a single participant. Never project a peer's note to a third party.
    query = f"""
        WITH completed AS (
            SELECT j.id,j.title,j.finished_at,own.contribution,
              CASE WHEN {listeners.current_label("own.role")} THEN btrim(own.role)
                   ELSE 'Участник проекта' END AS role,
              coalesce(credit.points,0) AS points,
              coalesce((
                SELECT jsonb_agg(jsonb_build_object('role',notes.role,'body',notes.body)
                                 ORDER BY notes.role,notes.body)
                FROM (
                    SELECT CASE WHEN {listeners.current_label("colleague.role")} THEN colleague.role
                                ELSE 'Участник проекта' END AS role,
                           coalesce({personal} NULLIF(CASE
                               WHEN :uid=j.initiator AND colleague.user_id=j.partner THEN colleague.review
                               WHEN :uid=j.partner AND colleague.user_id=j.initiator THEN colleague.review
                           END,'')) AS body
                    FROM {projects.M} colleague {directed}
                    WHERE colleague.project_id=j.id AND colleague.user_id<>:uid
                      AND colleague.approved_at IS NOT NULL
                      {"AND colleague.participation='joined'" if team else ""}
                ) notes WHERE notes.body IS NOT NULL
              ),'[]'::jsonb) AS reviews
            FROM {projects.J} j JOIN {projects.M} own ON own.project_id=j.id AND own.user_id=:uid
            LEFT JOIN zrd_extensions.effective_reputation credit
              ON credit.beneficiary_id=:uid AND credit.actor_id=j.initiator
              AND credit.actor_id<>:uid AND credit.kind='confirmed_collaboration'
              AND credit.source_id=CASE WHEN j.from_response AND j.partner=:uid
                                       THEN j.post_id::text ELSE j.id::text END
            WHERE j.state='completed' AND j.finished_at IS NOT NULL
              AND own.approved_at IS NOT NULL AND btrim(own.contribution)<>''
              {"AND own.participation='joined'" if team else ""}
              AND (SELECT count(*)>=2 AND bool_and(member.approved_at IS NOT NULL AND
                     btrim(member.role)<>'' AND btrim(member.contribution)<>'')
                   FROM {projects.M} member WHERE member.project_id=j.id
                   {"AND member.participation='joined'" if team else ""})
        ), summary AS (
            SELECT min(role) AS role,count(*) AS works,sum(points) AS points,
                   sum(jsonb_array_length(reviews)) AS reviews
            FROM completed GROUP BY {listeners.lower_ru("role")}
        ), recent AS (
            SELECT * FROM completed ORDER BY finished_at DESC,id LIMIT :limit OFFSET :offset
        )
        SELECT coalesce((SELECT jsonb_agg(summary ORDER BY points DESC,works DESC,role)
                         FROM summary),'[]'::jsonb) AS specialties,
               coalesce((SELECT jsonb_agg(recent ORDER BY finished_at DESC,id)
                         FROM recent),'[]'::jsonb) AS history
    """
    result = db.execute(text(query), {"uid": uid, **_bounds(page)}).one()
    return {"specialties": result.specialties, **_page(result.history)}


def attach(api, connection, session):
    def enabled(user=Depends(session), db=Depends(connection)):
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.effective_reputation') IS NOT NULL")):
            raise HTTPException(503, "reputation_unavailable")
        return user

    def corrections_owner(user=Depends(enabled), db=Depends(connection)):
        if not allowed(user.role, "audit"):
            raise HTTPException(403, "forbidden")
        if not current(db).settings["feature_flags"].get("reputation_corrections", False):
            raise HTTPException(409, "corrections_disabled")
        return user

    @api.get("/reputation/awards")
    def awards(page: Page = 1, user=Depends(corrections_owner), db=Depends(connection)):
        # Group all tiers of one review before displaying the adjustment.
        rows = db.execute(text("""
            WITH credits AS (
                SELECT source_id,beneficiary_id,array_agg(id ORDER BY id) AS ids,
                    (array_agg(kind ORDER BY points DESC,created_at,id))[1] AS kind,
                    max(created_at) AS created_at,sum(points) AS total
                FROM zrd_extensions.effective_reputation GROUP BY source_id,beneficiary_id
            )
            SELECT ids,c.kind,c.created_at,total,NULLIF(a.name,'') AS name,
                CASE WHEN c.kind IN ('confirmed_project_support','confirmed_collaboration')
                     THEN p.title END AS title
            FROM credits c LEFT JOIN artist_profiles a ON a.user_id=c.beneficiary_id
            LEFT JOIN zrd_extensions.community_posts p
                ON c.source_id=p.id::text AND p.state<>'hidden' AND p.visibility='members'
            WHERE total>0 ORDER BY c.created_at DESC,ids LIMIT :limit OFFSET :offset
        """), _bounds(page)).mappings().all()
        return _page(rows)

    @api.post("/reputation/corrections")
    def compensate(body: Correction, request: Request, user=Depends(corrections_owner), db=Depends(connection)):
        if not body.confirm or len(set(body.ids)) != len(body.ids):
            raise HTTPException(422, "confirmation_required")
        key = db.execute(text("""
            SELECT source_id AS source,beneficiary_id AS beneficiary
            FROM zrd_extensions.reputation_events WHERE id=:event
        """), {"event": body.ids[0]}).mappings().first()
        if not key:
            raise HTTPException(404, "not_found")
        lock_contribution(db, user, **key)
        revision = current(db)
        if not revision.settings["feature_flags"].get("reputation_corrections", False):
            raise HTTPException(409, "corrections_disabled")
        rows = db.execute(text("""
            SELECT id,kind,points FROM zrd_extensions.reputation_events
            WHERE source_id=:source AND beneficiary_id=:beneficiary ORDER BY points DESC,created_at,id
        """), key).all()
        points = sum(r.points for r in rows)
        if set(body.ids) != {r.id for r in rows} or body.total != points:
            raise HTTPException(409, "stale_revision")
        previous = db.execute(text("""
            SELECT id,points,reason FROM zrd_extensions.reputation_corrections
            WHERE source_id=:source AND beneficiary_id=:beneficiary
        """), key).mappings().first()
        if previous:
            if previous.reason != body.reason:
                raise HTTPException(409, "stale_revision")
            return previous
        result = db.execute(text("""
            INSERT INTO zrd_extensions.reputation_corrections
                (source_id,beneficiary_id,kind,points,actor_id,reason,config_revision)
            VALUES (:source,:beneficiary,:kind,:points,:actor,:reason,:revision) RETURNING id,points,reason
        """), {**key, "kind":rows[0].kind, "points":-points, "actor":user.id, "reason":body.reason,
               "revision":revision.revision}).mappings().one()
        audit(db, request, user, "reputation.corrected", result.id, {
            "points": -points, "reason": body.reason, "events": sorted(str(key) for key in body.ids),
        })
        return result

    @api.get("/reputation")
    def balance(page: Page = 1, user=Depends(enabled), db=Depends(connection)):
        args = {"uid": user.id, **_bounds(page)}
        total = db.scalar(text("""
            SELECT COALESCE(sum(points),0) FROM zrd_extensions.effective_reputation WHERE beneficiary_id=:uid
        """), args)
        rows = db.execute(text("""
            SELECT id,kind,points,created_at,NULL::text AS correction
            FROM zrd_extensions.reputation_events WHERE beneficiary_id=:uid
            UNION ALL
            SELECT id,kind,points,created_at,reason FROM zrd_extensions.reputation_corrections
            WHERE beneficiary_id=:uid
            ORDER BY created_at DESC,id LIMIT :limit OFFSET :offset
        """), args).mappings().all()
        result = {**_page(rows), "total": total}
        if allowed(user.role, "audit"):
            result["can_correct"] = current(db).settings["feature_flags"].get("reputation_corrections", False)
        return result

    @api.get("/reputation/specialties")
    def specialties(response: Response, page: Page = 1, user=Depends(enabled), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        return _specialties(db, user.id, page)

    @api.get("/reputation/reviews")
    def reviews(scope: Scope = "author", page: Page = 1, track: UUID | None = None,
                version: Identifier | None = None, airing: UUID | None = None,
                period: Literal["all", "day", "week", "month"] = "all",
                dislike: bool = False, useful: bool | None = None,
                user=Depends(enabled), db=Depends(connection)):
        kind = _review_scope(user, scope)
        rows = db.execute(text(f"""
            SELECT q.id,q.comment,q.created_at,q.track_id,q.version_id,q.title,q.airing_id,
                   q.dislike, COALESCE(r.points,0) AS points, r.id IS NOT NULL AS marked, x.id IS NOT NULL AS corrected
            FROM (
                SELECT {COMMENT_KEY} AS id,c.comment,c.created_at,c.voter_id,v.title,v.track_id,
                       p.track_version_id AS version_id,p.playback_session_id AS airing_id,
                       EXISTS(SELECT FROM {rating_source(db)} e
                              WHERE e.voter_id=c.voter_id AND e.playback_session_id=c.playback_session_id
                                AND e.comment_hash=c.comment_hash AND e.value=-1 AND e.active) AS dislike
                {FEEDBACK}
                WHERE (:staff OR f.owner_id=:uid) AND c.voter_id<>:uid
                  AND (CAST(:track AS uuid) IS NULL OR v.track_id=:track)
                  AND (CAST(:version AS text) IS NULL OR p.track_version_id=:version)
                  AND (CAST(:airing AS uuid) IS NULL OR p.playback_session_id=:airing)
                  AND (:days=0 OR c.created_at>=now()-make_interval(days=>:days))
            ) q
            LEFT JOIN zrd_extensions.reputation_corrections x ON x.source_id=q.id AND x.beneficiary_id=q.voter_id
            LEFT JOIN zrd_extensions.effective_reputation r ON r.source_id=q.id AND r.kind=:kind
               AND r.beneficiary_id=q.voter_id
            WHERE (NOT :dislike OR q.dislike)
              AND (CAST(:useful AS boolean) IS NULL OR :useful = (r.id IS NOT NULL))
            ORDER BY q.created_at DESC,q.id LIMIT :limit OFFSET :offset
        """), {"uid": user.id, "staff": scope == "moderator", "kind": kind, "track": track,
               "version": version, "airing": airing, "days": {"all":0, "day":1, "week":7, "month":30}[period],
               "dislike": dislike, "useful": useful, **_bounds(page)}).mappings().all()
        return _page(rows)

    @api.put("/reputation/reviews/{review}/useful")
    def mark(review: ReviewKey, body: Mark, request: Request, user=Depends(enabled), db=Depends(connection)):
        kind = _review_scope(user, body.scope)
        beneficiary = db.scalar(text(f"""
            SELECT c.voter_id {FEEDBACK}
            WHERE c.playback_session_id=:airing AND {COMMENT_KEY}=:review
              AND (:staff OR f.owner_id=:uid) AND c.voter_id<>:uid
        """), {"review": review, "airing": body.airing_id, "uid": user.id, "staff": body.scope == "moderator"})
        if beneficiary is None:
            raise HTTPException(404, "not_found")
        event = _award(db, kind=kind, source=review, beneficiary=beneficiary, user=user)
        if event is not None:
            audit(db, request, user, "reputation.confirmed", event.id, {"kind":kind, "points":event.points})
        return {"marked": True}

    @api.get("/reputation/contributions")
    def contributions(page: Page = 1, user=Depends(enabled), db=Depends(connection)):
        rows = db.execute(text("""
            SELECT a.post_id,a.participant_id,a.kind,a.title,a.body,ar.name,
                   r.id IS NOT NULL AS marked, x.id IS NOT NULL AS corrected
            FROM (
                SELECT p.id AS post_id,s.applicant_id AS participant_id,'confirmed_collaboration' AS kind,p.title,s.body,s.created_at
                FROM zrd_extensions.community_responses s JOIN zrd_extensions.community_posts p ON p.id=s.post_id
                WHERE p.author_id=:uid AND s.state='completed' AND p.state<>'hidden' AND s.applicant_id<>:uid
            ) a
            LEFT JOIN artist_profiles ar ON ar.user_id=a.participant_id
            LEFT JOIN zrd_extensions.reputation_corrections x ON x.source_id=a.post_id::text
               AND x.beneficiary_id=a.participant_id
            LEFT JOIN zrd_extensions.effective_reputation r ON r.source_id=a.post_id::text AND r.kind=a.kind
               AND r.beneficiary_id=a.participant_id
            ORDER BY a.created_at DESC,a.post_id,a.participant_id LIMIT :limit OFFSET :offset
        """), {"uid": user.id, **_bounds(page)}).mappings().all()
        return _page(rows)

    @api.put("/reputation/contributions/{post}/{participant}")
    def confirm(post: UUID, participant: UUID, body: Confirm, request: Request,
                user=Depends(enabled), db=Depends(connection)):
        target = db.scalar(text("""
            SELECT kind FROM zrd_extensions.community_posts
            WHERE id=:post AND author_id=:uid AND state<>'hidden' AND :participant<>:uid
        """), {"post": post, "uid": user.id, "participant": participant})
        args = {"post": post, "participant": participant}
        if target == "collaboration" and body.evidence == "completed":
            from . import projects
            if projects.installed(db):
                row=db.execute(text(f"""SELECT * FROM {projects.J} WHERE post_id=:post
                    AND partner=:participant AND from_response FOR UPDATE"""),args).first()
                if row:
                    projects.credit(db,row,user,request)
                    return {"marked":True}
            eligible = db.scalar(text("""
                SELECT true FROM zrd_extensions.community_responses
                WHERE post_id=:post AND applicant_id=:participant AND state='completed'
            """), args)
            kind = "confirmed_collaboration"
        else:
            raise HTTPException(404, "not_found")
        if not eligible:
            raise HTTPException(409, "reputation_unconfirmed")
        event = _award(db, kind=kind, source=str(post), beneficiary=participant,
                       user=user, evidence=body.evidence)
        if event is not None:
            audit(db, request, user, "reputation.confirmed", event.id,
                  {"kind":kind, "points":event.points, "evidence":body.evidence})
        return {"marked": True}
