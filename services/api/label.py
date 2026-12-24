"""Staff selection and addressable in-app requests for the label."""
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import Field, StringConstraints, model_validator
from sqlalchemy import text

from .publication_read import published
from .studio import Fields, audit

Status = Literal["interested", "review", "originals_requested", "received",
                 "negotiation", "agreed", "postponed", "rejected"]
Original = Literal["wav", "cover", "credits", "contact"]
Message = Annotated[str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")]
Page = Annotated[int, Query(ge=1, le=500)]
PAGE_SIZE = 25

CASE_DETAILS = """
    SELECT c.id,c.artist_id,c.version_id,c.status,c.revision,c.updated_at,
           a.name AS artist,v.title,v.version_no
    FROM zrd_extensions.label_cases c
    LEFT JOIN artist_profiles a ON a.user_id=c.artist_id
    LEFT JOIN track_versions v ON v.track_version_id=c.version_id
"""


class Selection(Fields):
    artist_id: UUID | None = None
    version_id: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def one_target(self):
        if (self.artist_id is None) == (self.version_id is None) or "\0" in (self.version_id or ""):
            raise ValueError("one target required")
        return self


class StatusChange(Fields):
    revision: int = Field(strict=True, gt=0, lt=2**63)
    status: Status


class Note(Fields):
    id: UUID
    message: Message = Field(min_length=1)


class MaterialRequest(Fields):
    id: UUID
    kind: Original
    message: Message = ""


def _lock_case(db, case_id):
    case = db.execute(text("""
        SELECT id,status,revision FROM zrd_extensions.label_cases WHERE id=:id FOR UPDATE
    """), {"id": case_id}).one_or_none()
    if not case:
        raise HTTPException(404, "not_found")
    return case


def _status(db, case_id, status):
    return db.execute(text("""
        UPDATE zrd_extensions.label_cases
        SET status=:status,revision=revision+1,updated_at=clock_timestamp()
        WHERE id=:id RETURNING status,revision
    """), {"id": case_id, "status": status}).mappings().one()


def _page(rows):
    return {"items": rows[:PAGE_SIZE], "has_more": len(rows) > PAGE_SIZE}


def attach(api, connection, session):
    def enabled(user=Depends(session), db=Depends(connection)):
        if not db.scalar(text("SELECT to_regclass('zrd_extensions.label_cases') IS NOT NULL")):
            raise HTTPException(503, "label_unavailable")
        return user

    def staff(user=Depends(enabled)):
        if user.role not in ("owner", "admin") or not user.city_id:
            raise HTTPException(403, "forbidden")
        return user

    @api.get("/label/candidates")
    def candidates(kind: Literal["artist", "track"], q: Annotated[str, Query(max_length=100)] = "",
                   user=Depends(staff), db=Depends(connection)):
        if "\0" in q:
            raise HTTPException(422, "invalid_body")
        if kind == "artist":
            query = """
                SELECT a.user_id AS artist_id,a.name AS artist FROM artist_profiles a
                WHERE position(lower(:q) in lower(a.name))>0 OR :q=''
                ORDER BY lower(a.name),a.user_id LIMIT 30
            """
        else:
            query = """
                SELECT v.track_version_id AS version_id,v.title,v.version_no,a.name AS artist
                FROM track_versions v JOIN artist_profiles a ON a.user_id=v.owner_id
                WHERE v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL AND
                  (position(lower(:q) in lower(v.title||' '||a.name))>0 OR :q='')
                ORDER BY v.approved_at DESC,v.track_version_id LIMIT 30
            """
        return {"items": db.execute(published(db, query), {"q": q.strip()}).mappings().all()}

    @api.get("/label/cases")
    def cases(page: Page = 1, user=Depends(staff), db=Depends(connection)):
        rows = db.execute(text(CASE_DETAILS+" ORDER BY c.updated_at DESC,c.id LIMIT :limit OFFSET :offset"),
                          {"limit": PAGE_SIZE+1, "offset": (page-1)*PAGE_SIZE}).mappings().all()
        return _page(rows)

    @api.post("/label/cases")
    def select(body: Selection, request: Request, user=Depends(staff), db=Depends(connection)):
        if body.artist_id:
            artist = db.scalar(text("SELECT user_id FROM artist_profiles WHERE user_id=:id"),
                               {"id": body.artist_id})
        else:
            artist = db.scalar(text("""
                SELECT owner_id FROM track_versions
                WHERE track_version_id=:id AND approved_at IS NOT NULL AND withdrawn_at IS NULL
            """), {"id": body.version_id})
        if artist is None:
            raise HTTPException(404, "not_found")
        values = {"artist": artist, "version": body.version_id, "actor": user.id}
        case_id = db.scalar(text("""
            INSERT INTO zrd_extensions.label_cases(artist_id,version_id,created_by)
            VALUES(:artist,:version,:actor) ON CONFLICT(artist_id,version_id) DO NOTHING RETURNING id
        """), values)
        if case_id:
            audit(db, request, user, "label.selected", case_id, {"created": True})
        else:
            case_id = db.scalar(text("""
                SELECT id FROM zrd_extensions.label_cases
                WHERE artist_id=:artist AND version_id IS NOT DISTINCT FROM :version
            """), values)
        return {"id": case_id}

    @api.get("/label/cases/{case_id}")
    def detail(case_id: UUID, user=Depends(staff), db=Depends(connection)):
        args = {"id": case_id}
        row = db.execute(text(CASE_DETAILS+" WHERE c.id=:id"), args).mappings().first()
        if not row:
            raise HTTPException(404, "not_found")
        notes = db.execute(text("""
            SELECT id,message,created_at FROM zrd_extensions.label_notes WHERE case_id=:id
            ORDER BY created_at DESC,id LIMIT 100
        """), args).mappings().all()
        requests = db.execute(text("""
            SELECT id,kind,message,created_at,received_at FROM zrd_extensions.label_requests WHERE case_id=:id
            ORDER BY created_at DESC,id LIMIT 100
        """), args).mappings().all()
        return {**row, "notes": notes, "requests": requests}

    @api.patch("/label/cases/{case_id}")
    def change(case_id: UUID, body: StatusChange, request: Request, user=Depends(staff),
               db=Depends(connection)):
        case = _lock_case(db, case_id)
        if case.revision != body.revision:
            raise HTTPException(409, "stale_revision")
        if case.status == body.status:
            return {"status": case.status, "revision": case.revision}
        value = _status(db, case_id, body.status)
        audit(db, request, user, "label.status", case_id, {"status": [case.status, body.status]})
        return value

    @api.post("/label/cases/{case_id}/notes")
    def note(case_id: UUID, body: Note, request: Request, user=Depends(staff), db=Depends(connection)):
        _lock_case(db, case_id)
        args = {"case": case_id, "actor": user.id, **body.model_dump()}
        note_id = db.scalar(text("""
            INSERT INTO zrd_extensions.label_notes(id,case_id,actor_id,message)
            VALUES(:id,:case,:actor,:message) ON CONFLICT(id) DO NOTHING RETURNING id
        """), args)
        if note_id:
            audit(db, request, user, "label.noted", case_id, {"note_added": True})
        elif not db.scalar(text("""
            SELECT true FROM zrd_extensions.label_notes
            WHERE id=:id AND case_id=:case AND actor_id=:actor AND message=:message
        """), args):
            raise HTTPException(409, "stale_revision")
        return {"id": body.id}

    @api.post("/label/cases/{case_id}/requests")
    def ask(case_id: UUID, body: MaterialRequest, request: Request, user=Depends(staff), db=Depends(connection)):
        case = _lock_case(db, case_id)
        args = {"case": case_id, "actor": user.id, **body.model_dump()}
        request_id = db.scalar(text("""
            INSERT INTO zrd_extensions.label_requests(id,case_id,actor_id,kind,message)
            VALUES(:id,:case,:actor,:kind,:message) ON CONFLICT DO NOTHING RETURNING id
        """), args)
        if request_id:
            audit(db, request, user, "label.requested", case_id, {"kind": body.kind})
            if body.kind in ("wav", "cover") and case.status in ("interested", "review"):
                _status(db, case_id, "originals_requested")
        elif not db.scalar(text("""
            SELECT true FROM zrd_extensions.label_requests
            WHERE id=:id AND case_id=:case AND actor_id=:actor AND kind=:kind AND message=:message
        """), args):
            raise HTTPException(409, "label_request_pending")
        return {"id": body.id}

    @api.patch("/label/cases/{case_id}/requests/{request_id}/received")
    def receive(case_id: UUID, request_id: UUID, request: Request, user=Depends(staff), db=Depends(connection)):
        case = _lock_case(db, case_id)
        args = {"case": case_id, "id": request_id, "actor": user.id}
        kind = db.scalar(text("""
            UPDATE zrd_extensions.label_requests SET received_at=clock_timestamp(),received_by=:actor
            WHERE id=:id AND case_id=:case AND received_at IS NULL RETURNING kind
        """), args)
        if kind:
            audit(db, request, user, "label.received", case_id, {"kind": kind})
            if kind in ("wav", "cover") and case.status == "originals_requested" and not db.scalar(text("""
                SELECT true FROM zrd_extensions.label_requests
                WHERE case_id=:case AND kind IN ('wav','cover') AND received_at IS NULL LIMIT 1
            """), args):
                _status(db, case_id, "received")
        elif not db.scalar(text("""
            SELECT true FROM zrd_extensions.label_requests WHERE id=:id AND case_id=:case
        """), args):
            raise HTTPException(404, "not_found")
        return {"id": request_id}

    @api.get("/label/requests")
    def mine(response: Response, page: Page = 1, request_id: UUID | None = None,
             user=Depends(enabled), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        rows = db.execute(published(db, """
            SELECT r.id,r.kind,r.message,r.created_at,r.received_at,v.title
            FROM zrd_extensions.label_requests r JOIN zrd_extensions.label_cases c ON c.id=r.case_id
            LEFT JOIN track_versions v ON v.track_version_id=c.version_id
            WHERE c.artist_id=:uid AND (CAST(:focus AS uuid) IS NULL OR r.id=:focus)
            ORDER BY r.created_at DESC,r.id LIMIT :limit OFFSET :offset
        """), {"uid": user.id, "limit": PAGE_SIZE+1, "offset": (page-1)*PAGE_SIZE,
               "focus": request_id}).mappings().all()
        return _page(rows)
