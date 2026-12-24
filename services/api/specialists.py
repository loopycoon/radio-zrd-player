"""Consent-scoped portfolio rankings. Award ledger is read-only in this module."""
import hashlib
import json
import secrets
from typing import Literal

from fastapi import Depends, HTTPException, Request, Response
from pydantic import Field
from sqlalchemy import text

from . import listeners, projects, studio


class Proposal(studio.Fields):
    action: Literal["preview", "approve"]
    revision: int = Field(strict=True, ge=0, le=2**63-1)
    work_weight: int = Field(strict=True, ge=0, le=1000)
    partner_weight: int = Field(strict=True, ge=0, le=1000)
    preview: str | None = Field(None, pattern="^[0-9a-f]{64}$")


def current(db):
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.specialist_formulas')")):
        return None
    row = db.execute(text("""
        SELECT revision,work_weight,partner_weight FROM zrd_extensions.specialist_formulas
        ORDER BY revision DESC LIMIT 1
    """)).mappings().first()
    return dict(row) if row else {"revision":0,"work_weight":0,"partner_weight":0}


def projection(db):
    # public_history_rows enforces visibility of all associated objects, mutual
    # consent and a completed project. A reopened dispute removes that row.
    return f"""
        SELECT p.id,p.kind,p.name,p.city,p.mine,
          count(DISTINCT j.id) AS completed,
          count(DISTINCT r.source_id) AS works,
          count(DISTINCT r.actor_id) AS partners
        FROM visible p JOIN ({projects.public_history_rows(db)}) h ON h.handle=p.id
        JOIN zrd_extensions.collaboration_projects j ON j.id=h.id
        LEFT JOIN zrd_extensions.effective_reputation r ON r.beneficiary_id=p.author_id
          AND r.kind='confirmed_collaboration' AND r.actor_id<>p.author_id
          AND r.source_id=CASE WHEN j.from_response AND j.partner=p.author_id THEN j.post_id::text ELSE j.id::text END
          AND r.created_at<=:as_of
        WHERE h.finished_at<=:as_of AND (CAST(:since AS timestamptz) IS NULL OR h.finished_at>=:since)
          AND (:city='' OR {listeners.lower_ru("p.city")}={listeners.lower_ru(":city")})
          AND (:genre='' OR EXISTS(SELECT FROM jsonb_array_elements_text(p.genres) g WHERE {listeners.lower_ru("g")}={listeners.lower_ru(":genre")}))
          AND (:style='' OR EXISTS(SELECT FROM jsonb_array_elements_text(p.styles) s WHERE {listeners.lower_ru("s")}={listeners.lower_ru(":style")}))
        GROUP BY p.id,p.name,p.city,p.kind,p.mine
    """


def source(db,params):
    return db.execute(text(f"""
        WITH visible AS ({listeners._visible(db,for_authors=True)})
        {projection(db)} ORDER BY p.id
    """), params).mappings().all()


def points(row,weights):
    return row.works*weights["work_weight"]+row.partners*weights["partner_weight"]


def ranking(rows,weights,*,specialists):
    result=[]
    for row in rows:
        if specialists and (row.kind!="artist" or not row.works):
            continue
        score=points(row,weights) if specialists else row.completed
        if score:
            result.append({**row,"score":score})
    result.sort(key=lambda item:(-item["score"],item["id"]))
    return [{**item,"rank":i} for i,item in enumerate(result,1)]


def compare(rows,before,after):
    old={item["id"]:item for item in ranking(rows,before,specialists=True)}
    new={item["id"]:item for item in ranking(rows,after,specialists=True)}
    changes=[]
    evidence=[]
    for handle in sorted(old.keys()|new.keys()):
        a,b=old.get(handle,{}),new.get(handle,{})
        item=b or a
        change={"name":item["name"],"before":a.get("score",0),"after":b.get("score",0),
                "old_rank":a.get("rank"),"new_rank":b.get("rank")}
        evidence.append([handle,item["works"],item["partners"],change])
        if change["before"]!=change["after"] or change["old_rank"]!=change["new_rank"]:
            changes.append(change)
    digest=hashlib.sha256(json.dumps([before,after,evidence],sort_keys=True).encode()).hexdigest()
    return {"preview":digest,"affected":len(changes),"examples":changes[:10],
            "previous_count":len(old),"new_count":len(new)}


def attach(api,connection,participant):
    def owner(response:Response,user=Depends(participant)):
        response.headers["Cache-Control"]="private, no-store"
        if user.role!="owner":
            raise HTTPException(403,"forbidden")
        return user

    @api.get("/charts/coefficients")
    def weights(user=Depends(owner),db=Depends(connection)):
        result=current(db)
        if result is None:
            raise HTTPException(503,"rankings_unavailable")
        return result

    @api.post("/charts/coefficients")
    def proposal(body:Proposal,request:Request,user=Depends(owner),db=Depends(connection)):
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext('zrd.specialist.formula'))"))
        before=weights(user,db)
        if before["revision"]!=body.revision:
            raise HTTPException(409,"stale_revision")
        after={"work_weight":body.work_weight,"partner_weight":body.partner_weight}
        stamp=db.scalar(text("SELECT statement_timestamp()"))
        rows=source(db,dict(uid=user.id,since=None,as_of=stamp,genre="",style="",city=""))
        impact=compare(rows,before,after)
        if body.action=="preview":
            return impact
        if not body.preview or not secrets.compare_digest(body.preview,impact["preview"]):
            raise HTTPException(409,"stale_preview")
        if all(before[k]==v for k,v in after.items()):
            raise HTTPException(409,"unchanged")
        result={**after,"revision":body.revision+1}
        db.execute(text("""
            INSERT INTO zrd_extensions.specialist_formulas(revision,actor,work_weight,partner_weight,preview)
            VALUES(:revision,:actor,:work_weight,:partner_weight,:preview)
        """),{**result,"actor":user.id,"preview":body.preview})
        studio.audit(db,request,user,"specialist.formula",user.id,
                     {"before":before,"after":result,"affected":impact["affected"]})
        return result
