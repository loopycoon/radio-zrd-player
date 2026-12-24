"""Store affirmative declarations, never infer evidence for a historical recording."""
import hashlib
import json
import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import text

REVISION = "2026-12-15.1"
HEADER = "X-ZRD-Material-Rights"
MANDATORY = {"composition","recording","performance","placement","on_demand","first_airing","repeat_airing"}


def active(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.material_rights') IS NOT NULL")))


def fingerprint(document):
    packet = json.dumps(document, sort_keys=True, ensure_ascii=False, separators=(",",":"),
                        allow_nan=False, default=str)
    return hashlib.sha256(packet.encode()).hexdigest()


def record(db, uid, kind, object_id, version, digest, permissions):
    if not active(db):
        raise HTTPException(503,"rights_unavailable")
    if (not isinstance(permissions,(set,list,tuple)) or not 0<len(permissions)<=32
            or not all(isinstance(s,str) and re.fullmatch("[a-z][a-z0-9_]{0,47}",s) for s in permissions)
            or not re.fullmatch("[a-f0-9]{64}",digest)):
        raise HTTPException(422,"rights_required")
    args = dict(uid=uid,kind=kind,obj=str(object_id),ver=str(version),sha=digest,
                terms=REVISION,scope=sorted(set(permissions)))
    row = db.scalar(text("""
        INSERT INTO zrd_extensions.material_rights
            (actor_id,material,object_id,version,sha256,terms_revision,permissions)
        VALUES (:uid,:kind,:obj,:ver,:sha,:terms,:scope)
        ON CONFLICT DO NOTHING RETURNING id
    """),args)
    if not row and not db.scalar(text("""
        SELECT true FROM zrd_extensions.material_rights
        WHERE actor_id=:uid AND material=:kind AND object_id=:obj AND version=:ver
            AND sha256=:sha AND terms_revision=:terms AND permissions=:scope
    """),args):
        raise HTTPException(409,"request_conflict")


def parse(db, request, card):
    if not active(db):
        if db.scalar(text("SELECT to_regclass('zrd_extensions.track_ai')")):
            raise HTTPException(503,"rights_unavailable")
        return None
    headers = request.headers.getlist(HEADER)
    if len(headers)!=1 or len(headers[0])>700:
        raise HTTPException(422,"rights_required")
    revision, _, raw = headers[0].partition(";")
    if revision != REVISION:
        raise HTTPException(409,"rights_changed")
    claims = raw.split(",")
    scope = set(claims)
    if len(claims)!=len(scope):
        raise HTTPException(422,"rights_required")
    expected = MANDATORY.copy()
    if card.get("instrumental") is not True:
        expected.update({"vocals","lyrics"})
    if card.get("cover") and card["cover"]!="standard":
        if card.get("rights_cover") is not True:
            raise HTTPException(422,"rights_required")
        expected.update({"cover","images"})
    for name in ("samples","derivative"):
        expected.add(name if name in scope else "no_"+name)
    if not expected<=scope or scope-expected-{"vocals","lyrics","cover","images"}:
        raise HTTPException(422,"rights_required")
    # A resumed draft might have required the full checklist. Only record what applies.
    return expected


def attach_audio(db, user, upload, version, item, scope, cover):
    if scope is None:
        return
    record(db,user.id,"source_audio",upload,version,item.source_sha256,scope)
    record(db,user.id,"tagged_audio",upload,version,item.sha256,scope)
    if "cover" in scope:
        record(db,user.id,"cover",upload,version,cover.sha256,["cover","images","placement"])


def new_cover(db, user, version, revision, cover):
    if not active(db):
        return
    digest = db.scalar(text("""
        SELECT sha256 FROM zrd_extensions.artwork
        WHERE id=:id AND owner_id=:uid AND kind='cover' AND state='ready'
    """),{"id":UUID(cover),"uid":user.id})
    if not digest:
        raise HTTPException(422,"invalid_cover")
    record(db,user.id,"cover",cover,f"{version}:{revision}",digest,["cover","images","placement"])
