"""One manually ordered top for the station. Only the catalogue can resolve playable media."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import text

from services.worker.rules import track_score

from .library import Body, MEDIA, Version, latest
from .publication_read import published
from .settings import current
from .studio import audit
from .votes import rating_source


class Add(Body):
    action: Literal["add"]
    version: Version
    replace: UUID | None = None
    revision: int | None = Field(default=None, ge=0, strict=True, le=2**63-1)


class Position(Body):
    action: Literal["move"]
    track: UUID
    position: int = Field(ge=1,le=10,strict=True)
    revision: int = Field(ge=1,strict=True,le=2**63-1)


class Remove(Body):
    action: Literal["remove"]
    track: UUID
    revision: int = Field(ge=1,strict=True,le=2**63-1)


def _current(db, uid):
    row = db.execute(text("""
        SELECT revision,tracks FROM zrd_extensions.editorial ORDER BY revision DESC LIMIT 1
    """)).first()
    if not row:
        return {"revision":0,"items":[]}
    # Resolve each composition against its current published version. Never leak
    # a hidden item even to its owner via the shared selection.
    statement = f"""
        WITH available AS ({latest(editorial=True)})
        {MEDIA} WHERE v.visible AND v.track_id=ANY(:ids)
        ORDER BY array_position(CAST(:ids AS uuid[]), v.track_id)
    """
    return {"revision":row.revision,"items":db.execute(published(db,statement),
            {"uid":uid,"ids":row.tracks}).mappings().all()}


def _with_scores(db, selection):
    """A read-only listening aid. Scores cannot affect the selection or order."""
    items = selection["items"]
    if not items:
        return selection
    settings = current(db).settings
    ratings = db.execute(text(f"""
        SELECT v.track_version_id,
            count(*) FILTER (WHERE e.value=1) AS likes,
            count(*) FILTER (WHERE e.value=-1) AS dislikes
        FROM track_versions v JOIN {rating_source(db)} e USING(track_version_id)
        WHERE v.track_version_id=ANY(CAST(:versions AS text[])) AND e.active
            AND e.voter_id<>v.owner_id AND e.created_at<=statement_timestamp()
        GROUP BY v.track_version_id
    """), {"versions": [s.track_version_id for s in items]})
    scores = {}
    for version, likes, dislikes in ratings:
        score = track_score(settings, likes=likes, dislikes=dislikes)
        if score.in_chart:
            scores[version] = score.chart_score
    return dict(selection, items=[dict(s, score=scores.get(s.track_version_id)) for s in items])


def _commit(db, request, user, change):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('radio.zrd.editorial'))"))
    state=_current(db,user.id)
    ids=[row.track_id for row in state["items"]]
    action=change.action
    if action=="add":
        target=db.scalar(text("""
            SELECT t.id FROM tracks t JOIN track_versions v ON v.track_id=t.id AND t.owner_id=v.owner_id
            WHERE v.track_version_id=:v AND t.visible AND v.approved_at IS NOT NULL
              AND v.withdrawn_at IS NULL
        """),{"v":change.version})
        if not target:
            raise HTTPException(404,"track_missing")
        if target in ids:
            return dict(state,result="present")
        if change.replace is not None:
            if change.revision!=state["revision"] or change.replace not in ids or len(ids)!=10:
                raise HTTPException(409,"stale_revision")
            ids[ids.index(change.replace)]=target
            action="replace"
        elif len(ids)==10:
            return dict(state,result="choose_replacement")
        else:
            ids.append(target)
    else:
        target=change.track
        if state["revision"]!=change.revision or target not in ids:
            raise HTTPException(409,"stale_revision")
        ids.remove(target)
        if action=="move":
            if change.position>len(ids)+1:
                raise HTTPException(409,"stale_revision")
            ids.insert(change.position-1,target)
    revision=state["revision"]+1
    db.execute(text("""
        INSERT INTO zrd_extensions.editorial(revision,actor,tracks,target,action)
        VALUES(:revision,:uid,CAST(:ids AS uuid[]),:target,:action)
    """),{"revision":revision,"uid":user.id,"ids":ids,"target":target,"action":action})
    audit(db,request,user,"editorial."+action,target,{"revision":revision,"order":list(map(str,ids))})
    return dict(_current(db,user.id),result=action)


def attach(api,connection,participant):
    def enabled(response:Response,user=Depends(participant),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.editorial') IS NOT NULL")):
            raise HTTPException(503,"editorial_unavailable")
        return user

    @api.get("/music/editorial")
    def top(user=Depends(enabled),db=Depends(connection)):
        return _with_scores(db, _current(db,user.id))

    @api.post("/music/editorial")
    def edit(change:Add|Position|Remove,request:Request,user=Depends(enabled),db=Depends(connection)):
        if user.role not in {"owner","admin"}:
            raise HTTPException(403,"forbidden")
        return _commit(db,request,user,change)
