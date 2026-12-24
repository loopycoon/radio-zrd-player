"""Private edits attached to an approved musical version, independent of upload attempts."""
from datetime import date
from hashlib import sha256
import json
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator
from sqlalchemy import text

from . import publication, retag, studio
from .feedback import Identifier
from .settings import current, image_policy

TABLE = "zrd_extensions.track_edit_drafts"


class Credits(BaseModel):
    model_config = ConfigDict(extra="forbid")
    composers: list[studio.Contributor] = Field(default_factory=list, max_length=8)
    lyricists: list[studio.Contributor] = Field(default_factory=list, max_length=8)
    performers: list[studio.Contributor] = Field(default_factory=list, max_length=8)

    @model_validator(mode="after")
    def unique(self):
        for group in (self.composers,self.lyricists,self.performers):
            if len({c.name.casefold() for c in group}) != len(group):
                raise ValueError("duplicate_contributor")
        return self


class Changes(studio.Fields):
    """Missing keys mean keep. Old recordings need no invented values or agreements."""
    city: str | None = Field(default=None,max_length=128)
    genres: studio.Labels | None = None
    styles: studio.Labels | None = None
    tags: studio.Labels | None = None
    subgenres: studio.Labels | None = None
    vocalists: studio.Labels | None = None
    collective: str | None = Field(default=None,max_length=160)
    remix: str | None = Field(default=None,max_length=160)
    label: str | None = Field(default=None,max_length=160)
    version_label: str | None = Field(default=None,max_length=160)
    description: str | None = Field(default=None,max_length=1000)
    bpm: studio.Tempo | None = None
    bpm_state: Literal["known","unknown","not_applicable"] | None = None
    key: str | None = Field(default=None,max_length=80)
    key_mode: Literal["notation","camelot","manual","unknown","not_applicable"] | None = None
    instrumental: StrictBool | None = None
    released: StrictBool | None = None
    album: str | None = Field(default=None,max_length=160)
    release_date: date | None = None
    links: list[studio.Credit] | None = Field(default=None,max_length=8)
    composer: str | None = Field(default=None,max_length=256)
    lyricist: str | None = Field(default=None,max_length=256)
    credits: Credits | None = None
    cover: retag.Cover | None = None
    rights_cover: StrictBool | None = None

    @model_validator(mode="after")
    def public_urls(self):
        for link in self.links or ():
            studio.external(link)
        return self


class Edit(studio.Fields):
    expected_revision: int = Field(strict=True,ge=0,lt=2**53)
    artist: str | None = Field(default=None,min_length=1,max_length=160)
    title: str | None = Field(default=None,min_length=1,max_length=160)
    genre: str | None = Field(default=None,max_length=80)
    style: str | None = Field(default=None,max_length=80)
    details: Changes = Field(default_factory=Changes)


class Save(Edit):
    request_id: UUID
    restore_revision: int | None = Field(default=None,strict=True,ge=0,lt=2**53)


def _invalid():
    raise HTTPException(422,"invalid_metadata")


def _resolve_credits(data, patch):
    prior = dict(data.get("credits") or {})
    if "credits" in patch:
        for group, single in (("composers","composer"), ("lyricists","lyricist")):
            if group not in prior and data.get(single):
                prior[group] = [studio.Contributor(name=data[single]).model_dump(mode="json")]
        revised = patch["credits"]
        if revised is None:
            data.update(credits=None, composer=None, lyricist=None)
            return
        for group, entries in revised.items():
            prior[group] = [studio.Contributor.model_validate(entry).model_dump(mode="json") for entry in entries]
        for group, single in (("composers","composer"), ("lyricists","lyricist")):
            if group in revised:
                data[single] = prior[group][0]["name"] if prior[group] else None
        data["credits"] = prior
    for group, single in (("composers","composer"), ("lyricists","lyricist")):
        if single in patch:
            if group in prior and (prior[group][0]["name"] if prior[group] else None) != (patch[single] or None):
                _invalid()
            data[single] = patch[single] or None


def _validate(data):
    if data.get("instrumental") and (data.get("lyricist") or data.get("vocalists")):
        _invalid()
    if data.get("released") is False and data.get("release_date"):
        _invalid()
    if data.get("bpm_state") and (data.get("bpm") is not None) != (data["bpm_state"]=="known"):
        _invalid()
    key, mode = data.get("key"), data.get("key_mode")
    if mode and bool(key) != (mode not in ("unknown","not_applicable")):
        _invalid()
    if key and (mode == "notation" and not studio.NOTATION.fullmatch(key)
                or mode == "camelot" and not studio.CAMELOT.fullmatch(key)
                or mode is None and key not in studio.KEYS):
        _invalid()


def _merge(db, uid, previous, body):
    doc = dict(previous)
    changes = body.model_dump(mode="json",exclude_unset=True)
    data = dict(doc["details"])
    patch = changes.get("details",{})
    _resolve_credits(data,patch)
    for k in ("artist","title"):
        if k in changes:
            if changes[k] is None:
                _invalid()
            doc[k] = changes[k]
    for k, plural in (("genre","genres"),("style","styles")):
        if plural in patch:
            labels = patch[plural] or []
            if k in changes and (changes[k] or "") != (labels[0] if labels else ""):
                _invalid()
            doc[k] = labels[0] if labels else ""
            data[plural] = labels
        elif k in changes:
            doc[k] = changes[k] or ""
            data[plural] = ([doc[k]] + [v for v in (data.get(plural) or [])[1:]
                                         if v.casefold()!=doc[k].casefold()]) if doc[k] else []
    for key in ("tags","description","city","version_label","album","links","key","key_mode",
                "subgenres","vocalists","collective","remix","label",
                "bpm","bpm_state","released","release_date","instrumental"):
        if key in patch:
            data[key] = (patch[key] or None) if key=="key" else patch[key]
    if "cover" in patch:
        new = patch["cover"] or "standard"
        if new!="standard":
            studio.require_art(db,uid,UUID(new),"cover")
            if new!=data.get("cover") and not patch.get("rights_cover"):
                raise HTTPException(422,"rights_required")
        if new!=data.get("cover"):
            data["cover"] = new
            if new=="standard":
                data.pop("rights_cover",None)
            else:
                data["rights_cover"] = True
    elif "rights_cover" in patch:
        _invalid()
    _validate(data)
    doc["details"] = data
    return doc


def _base(source):
    details = dict(source.details)
    if source.original_cover:
        details["cover"] = source.original_cover
    return {"artist":source.artist,"title":source.title,"genre":source.genre,"style":source.style,
            "details":details}


def _get(db,user,version,revision=None):
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.track_edit_drafts') IS NOT NULL")):
        raise HTTPException(503,"retag_unavailable")
    source = retag._source(db,user,version)
    if revision == 0:
        return source, 0, _base(source)
    entry = db.execute(text(f"""
        SELECT revision,document,source_sha256 FROM {TABLE}
        WHERE track_version_id=:version AND track_id=:track AND owner_id=:uid
          AND (CAST(:revision AS bigint) IS NULL OR revision=:revision)
        ORDER BY revision DESC LIMIT 1
    """), {"uid":user.id,"track":source.track,"version":version,"revision":revision}).first()
    if entry is None and revision is not None:
        raise HTTPException(404,"preview_unavailable")
    if entry and entry.source_sha256!=source.ref.sha256:
        raise HTTPException(409,"retag_stale")
    return (source,entry.revision,entry.document) if entry else (source,0,_base(source))


def _response(db,version,source,revision,card):
    return {**card,"revision":revision,"max_image_bytes":image_policy(current(db).settings,"cover").input_bytes,
            **publication.state(db,version,source,revision,card)}


def _sound(card):
    m = card["details"]
    artist = card["artist"]
    values = {**m, "genres":m.get("genres") or ([card["genre"]] if card["genre"] else []),
              "styles":m.get("styles") or ([card["style"]] if card["style"] else [])}
    for key in ("description","city","composer","lyricist","album","release_date"):
        values[key] = values.get(key) or ""
    for key in ("instrumental","released","bpm","key"):
        values.setdefault(key,None)
    for key in ("links","tags"):
        values[key] = values.get(key) or []
    if m.get("credits"):
        values["credits"] = Credits.model_validate(m["credits"]).model_dump(mode="json")
    tags = studio.sound_tags(values,artist)
    for key in ("subgenres","vocalists"):
        tags[key] = ", ".join(m.get(key) or [])
    for key in ("collective","remix","label"):
        tags[key] = m.get(key)
    for field, role in (("composer","composers"),("lyricist","lyricists")):
        if not (m.get("credits") or {}).get(role):
            tags[field] = m.get(field)
    if m.get("released") is None:
        tags.pop("release_status",None)
    if m.get("instrumental") is None:
        tags.pop("instrumental",None)
    return {**tags,"title":card["title"],"artist":tags.get("artist",artist),
            "version_label":m.get("version_label")}


def attach(api,connection,session,service):
    def private(response: Response, user=Depends(session)):
        response.headers["Cache-Control"]="private, no-store"
        return user

    publication.attach(api,connection,private,service)

    @api.get("/studio/edits/{version}")
    def read(version: Identifier, user=Depends(private),db=Depends(connection)):
        source,revision,card = _get(db,user,version)
        return _response(db,version,source,revision,card)

    @api.get("/studio/edits/{version}/history")
    def history(version: Identifier,user=Depends(private),db=Depends(connection)):
        source,_,_ = _get(db,user,version)
        items = db.execute(text(f"""
            SELECT revision,created_at,document->>'title' AS title FROM {TABLE}
            WHERE owner_id=:uid AND track_id=:track AND track_version_id=:version
            ORDER BY revision DESC
        """),{"uid":user.id,"track":source.track,"version":version}).mappings().all()
        return {"items":items}

    @api.put("/studio/edits/{version}")
    def save(version: Identifier,body: Save,request: Request,user=Depends(private),db=Depends(connection)):
        from .uploads import _author_lock
        _author_lock(db,user.id)
        source,revision,card = _get(db,user,version)
        fingerprint = sha256(json.dumps(body.model_dump(mode="json",exclude_unset=True),
                                        sort_keys=True).encode()).digest()
        previous = db.execute(text(f"""
            SELECT body_hash,revision,track_version_id FROM {TABLE} WHERE owner_id=:uid AND request_id=:rid
        """),{"uid":user.id,"rid":body.request_id}).first()
        if previous:
            if previous.track_version_id!=version or previous.body_hash!=fingerprint:
                raise HTTPException(409,"request_conflict")
            if previous.revision!=revision:
                raise HTTPException(409,"retag_stale")
            return _response(db,version,source,revision,card)
        if body.expected_revision!=revision:
            raise HTTPException(409,"retag_stale")
        if body.restore_revision is not None:
            if body.model_fields_set-{"request_id","expected_revision","restore_revision"}:
                _invalid()
            _,_,changed = _get(db,user,version,body.restore_revision)
            cover = changed["details"].get("cover")
            if cover and cover!="standard":
                studio.require_art(db,user.id,UUID(cover),"cover")
        else:
            changed = _merge(db,user.id,card,body)
        if changed==card:
            raise HTTPException(409,"no_changes")
        cover = changed["details"].get("cover")
        if body.restore_revision is None and cover not in (None,"standard",card["details"].get("cover")):
            from . import material_rights
            material_rights.new_cover(db,user,version,revision+1,cover)
        publication.supersede(db,version,revision,user)
        db.execute(text(f"""
            INSERT INTO {TABLE}(track_version_id,track_id,owner_id,revision,request_id,
                                body_hash,source_sha256,document)
            VALUES(:version,:track,:uid,:revision,:rid,:hash,:source,CAST(:document AS jsonb))
        """),{"version":version,"track":source.track,"uid":user.id,"revision":revision+1,
              "rid":body.request_id,"hash":fingerprint,"source":source.ref.sha256,"document":json.dumps(changed)})
        studio.audit(db,request,user,"tracks.draft_saved",source.track,{"revision":[revision,revision+1]})
        return _response(db,version,source,revision+1,changed)

    @api.post("/studio/edits/{version}/preview")
    def preview(version: Identifier,body: Edit,user=Depends(private),db=Depends(connection)):
        base,revision,card = _get(db,user,version)
        if revision!=body.expected_revision:
            raise HTTPException(409,"retag_stale")
        candidate = _merge(db,user.id,card,body)
        cover = candidate["details"].get("cover") or "standard"
        edit = retag.Edit(expected_sha256=base.ref.sha256,cover=cover)

        def verify(connection):
            src,now,_ = _get(connection,user,version)
            if revision != now or src != base:
                raise HTTPException(409,"retag_stale")

        return service.prepare(db,user,version,edit,card_tags=_sound(candidate),verify_card=verify)
