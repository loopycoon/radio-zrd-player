"""Versioned artist forms, using one account and the existing public music catalogue."""

import json
from datetime import date
from typing import Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import text

from .publication_read import published
from . import music, studio, profession
from .community import CommunityProfile

TABLE = "zrd_extensions.artist_pages"
# Only apply platform-specific labels to the destination they represent.
HOSTS = {
    "apple music": ("music.apple.com",), "bandcamp": ("bandcamp.com",), "beatport": ("beatport.com",),
    "youtube": ("youtube.com", "youtu.be"),
    "youtube music": ("music.youtube.com",),
    "яндекс музыка": ("music.yandex.ru", "music.yandex.com", "music.yandex.kz",
                      "music.yandex.by", "music.yandex.uz", "music.yandex.com.tr"),
    "vk музыка": ("vk.com", "vk.ru", "vk.music", "music.vk.com", "music.vk.ru"),
    "vk": ("vk.com", "vk.ru"), "telegram": ("t.me",),
    "spotify": ("spotify.com", "spotify.link"), "soundcloud": ("soundcloud.com",),
}


class Platform(studio.Fields):
    label: studio.Word
    url: str = Field(max_length=2048)
    visible: StrictBool = True

    @model_validator(mode="after")
    def link(self):
        host = urlsplit(music.external(self.url)).hostname
        hosts = HOSTS.get(" ".join(self.label.replace(".", " ").casefold().split()))
        if hosts and not any(host == domain or host.endswith("." + domain) for domain in hosts):
            raise ValueError("platform host")
        return self


class SpecialtyCard(studio.Fields):
    specialty: studio.Word
    since: int | None = Field(None, ge=1, strict=True)
    focus: str = Field("", max_length=320)
    tools: str = Field("", max_length=320)
    about: str = Field("", max_length=1000)
    links: list[Platform] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def clean(self):
        profession.role_label(self.specialty)
        if self.since and self.since > date.today().year:
            raise ValueError("future year")
        if len({p.url for p in self.links}) != len(self.links):
            raise ValueError("duplicate")
        studio.Fields.clean(self.model_copy(update={"links": []}))
        return self


class Form(studio.Profile):
    name: str = Field("", max_length=256)
    tagline: str = Field("", max_length=160)
    project_type: str = Field("", max_length=160)
    label: str = Field("", max_length=160)
    influences: str = Field("", max_length=500)
    instruments: str = Field("", max_length=500)
    software: str = Field("", max_length=500)
    equipment: str = Field("", max_length=500)
    languages: str = Field("", max_length=500)
    seeking: str = Field("", max_length=500)
    offering: str = Field("", max_length=500)
    specialties: studio.Labels = []
    specialty_cards: list[SpecialtyCard] = Field(default_factory=list, max_length=12)
    subgenres: studio.Labels = []
    skills: studio.Labels = []
    formats: list[Literal["remote","local","either"]] = Field(default_factory=list, max_length=3)
    availability: Literal["","open","paid","exchange","joint","busy","closed"]=""
    collaboration: StrictBool = False
    discoverable: StrictBool = True
    started_year: int | None = Field(None, ge=1, strict=True)
    founded_year: int | None = Field(None, ge=1, strict=True)
    country: str = Field("",max_length=80)
    collective: str = Field("",max_length=160)
    team: str = Field("",max_length=500)
    achievements: str = Field("",max_length=500)
    experience: str = Field("",max_length=500)
    about: str = Field("",max_length=500)
    conditions: studio.Labels = []
    budget_min: int | None = Field(None, ge=0, le=10**9, strict=True)
    budget_max: int | None = Field(None, ge=0, le=10**9, strict=True)
    links: list[Platform] = Field(default_factory=list, max_length=16)

    @model_validator(mode="after")
    def clean(self):
        if not all(map(profession.is_specialty,self.specialties)):
            raise ValueError("invalid_profession")
        for label in [*self.skills, self.project_type]:
            profession.role_label(label)
        assigned = [card.specialty for card in self.specialty_cards]
        if len(set(assigned)) != len(assigned) or not set(assigned).issubset(self.specialties):
            raise ValueError("invalid_specialty_card")
        if self.availability:
            self.collaboration = self.availability not in ("busy","closed")
        if self.budget_max is not None and (self.budget_min or 0)>self.budget_max:
            raise ValueError("invalid_budget")
        for year in (self.started_year, self.founded_year):
            if year and year > date.today().year:
                raise ValueError("future year")
        if len({p.url for p in self.links}) != len(self.links):
            raise ValueError("duplicate")
        # Use the existing validation for scalar text and lists of labels.
        studio.Fields.clean(self.model_copy(update={"links":[], "specialty_cards":[]}))
        return self


class Change(music.Input):
    expected_revision: int = Field(ge=0, strict=True)
    action: Literal["preview", "draft", "publish", "discard", "hide", "show"]
    form: Form | None = None


class Pin(music.Input):
    track_id: UUID | None


def installed(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.artist_pages') IS NOT NULL"))


def _row(db, uid, *, own):
    draft = "x.draft" if own else "NULL"
    return db.execute(text(f"""
        SELECT a.name,coalesce(x.hidden,false) AS hidden,coalesce(x.revision,0) AS revision,
            {draft} AS draft,x.published,x.pinned,coalesce(c.discoverable,true) AS discoverable,
            coalesce(c.skills,'[]'::jsonb) AS skills,coalesce(c.formats,'[]'::jsonb) AS formats
        FROM users u LEFT JOIN artist_profiles a ON a.user_id=u.id
        LEFT JOIN {TABLE} x ON x.user_id=u.id
        LEFT JOIN zrd_extensions.community_profiles c ON c.user_id=u.id
        WHERE u.id=:uid
    """), {"uid":uid}).mappings().one()


def compatible(data):
    # Keep the historical JSON intact, project only active specialties.
    values = dict(data)
    values.pop("dj_year",None)
    values["skills"] = profession.active_labels(values.get("skills",[]))
    values["specialties"] = [label for label in values.get("specialties",[]) if profession.is_specialty(label)]
    if profession.RETIRED.search(values.get("project_type") or ""):
        values["project_type"] = ""
    if "specialty_cards" in values:
        values["specialty_cards"] = [card for card in values["specialty_cards"]
                                     if card["specialty"] in values["specialties"]]
    return values


def _current(row, details):
    data = {**(row.published or {}), **details, "name":row.name or "",
            "discoverable":row.discoverable, "skills":row.skills, "formats":row.formats}
    if row.hidden and row.published:
        data.update(row.published)
    return compatible(data)


def _public(value):
    data = {k:v for k,v in value.items() if k not in ("public_city","discoverable")}
    if not value.get("public_cover"):
        data["profile_cover"] = None
    if not value.get("public_city"):
        data["city"] = None
    data["links"] = [entry for entry in value.get("links",[]) if entry["visible"]]
    if "specialty_cards" in value:
        data["specialty_cards"] = [
            {**card, "links": [entry for entry in card.get("links", []) if entry.get("visible") is True]}
            for card in value["specialty_cards"]
        ]
    return data


def _state(db, uid):
    row = _row(db, uid, own=True)
    details = studio.artist_details(db, uid, True)
    data = compatible(row.draft) if row.draft else _current(row,details)
    # City always comes from the account's manual city selection.
    form = {**Form().model_dump(mode="json"),**data,"city":details.get("city")}
    return {"revision":row.revision, "hidden":row.hidden, "has_draft":row.draft is not None,
            "published":bool(row.name) and not row.hidden, "form":form}


def _write(db, uid, *, draft, published, hidden, pinned):
    db.execute(text(f"""
        INSERT INTO {TABLE} AS x(user_id,revision,draft,published,hidden,pinned)
        VALUES(:uid,1,CAST(:draft AS jsonb),CAST(:pub AS jsonb),:hidden,:pin)
        ON CONFLICT(user_id) DO UPDATE SET revision=x.revision+1,
          draft=excluded.draft,published=excluded.published,hidden=excluded.hidden,pinned=excluded.pinned
    """), {"uid":uid, "draft":json.dumps(draft) if draft else None,
           "pub":json.dumps(published) if published else None, "hidden":hidden,"pin":pinned})


def _sync(db, uid, form, hidden):
    # The compatibility projection contains no draft, hidden links or inactive imagery.
    profile = studio.Profile.model_validate({k:getattr(form,k) for k in studio.Profile.model_fields if k!="name"}
                                           | {"name":form.name[:160]})
    if hidden:
        profile = studio.Profile(name=profile.name)
    studio.persist_profile(db, uid, profile, stage_name=form.name)
    community = CommunityProfile(discoverable=form.discoverable and not hidden,
                                 skills=[] if hidden else form.skills,formats=[] if hidden else form.formats)
    db.execute(text("""
        INSERT INTO zrd_extensions.community_profiles(user_id,discoverable,skills,formats)
        VALUES(:uid,:discoverable,CAST(:skills AS jsonb),CAST(:formats AS jsonb))
        ON CONFLICT(user_id) DO UPDATE SET discoverable=excluded.discoverable,
            skills=excluded.skills,formats=excluded.formats
    """), {"uid":uid,"discoverable":community.discoverable,
           "skills":json.dumps(community.skills),"formats":json.dumps(community.formats)})


def check_legacy_write(db, uid):
    if installed(db):
        from .uploads import _author_lock
        _author_lock(db,uid)
        if db.scalar(text(f"SELECT 1 FROM {TABLE} WHERE user_id=:uid AND (hidden OR draft IS NOT NULL OR published IS NOT NULL)"), {"uid":uid}):
            raise HTTPException(409,"stale_revision")


def _eligible(db, uid, track):
    return db.scalar(text("""
        SELECT true FROM tracks t JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
        WHERE t.owner_id=:uid AND t.id=:id AND t.visible AND v.approved_at IS NOT NULL
        AND v.withdrawn_at IS NULL
        AND NOT EXISTS (SELECT FROM zrd_extensions.broadcast_withdrawals w WHERE w.track_id=t.id
            AND w.track_version_id=v.track_version_id)
    """), {"id":track,"uid":uid})


def attach(api,connection,participant):
    def caller(response: Response, user=Depends(participant),db=Depends(connection)):
        if not installed(db):
            raise HTTPException(503,"studio_unavailable")
        response.headers["Cache-Control"]="private, no-store"
        return user

    @api.get("/music/me/page")
    def page(user=Depends(caller),db=Depends(connection)):
        return _state(db,user.id)

    @api.put("/music/me/page")
    def change(body: Change,request: Request,user=Depends(caller),db=Depends(connection)):
        from .uploads import _author_lock
        _author_lock(db,user.id)
        row = _row(db,user.id,own=True)
        if row.revision!=body.expected_revision:
            raise HTTPException(409,"stale_revision")
        draft, published, hidden = row.draft, row.published, row.hidden
        action = body.action
        if action in ("publish","show"):
            from .materials import guard
            guard(db,"artist",user.id)
        if action in ("preview","draft","publish"):
            form = body.form
            if not form:
                raise HTTPException(422,"invalid_body")
            original = _state(db,user.id)["form"]
            original.pop("city",None)
            if "specialties" in form.model_fields_set and "specialty_cards" not in form.model_fields_set:
                original["specialty_cards"] = [c for c in original["specialty_cards"]
                                               if c["specialty"] in form.specialties]
            changes = form.model_dump(mode="json", exclude_unset=True)
            # An older editor may send a complete card without the links field.
            # Only an explicit empty list clears saved links for that specialty.
            previous = {c["specialty"]: c for c in original["specialty_cards"]}
            for card in changes.get("specialty_cards", []):
                card.setdefault("links", previous.get(card["specialty"], {}).get("links", []))
            form = Form.model_validate({**original, **changes})
            studio.require_art(db,user.id,form.avatar,"avatar")
            studio.require_art(db,user.id,form.profile_cover,"profile")
            form.public_cover = bool(form.profile_cover and form.public_cover)
            data = form.model_dump(mode="json")
            if action=="preview":
                return {"form":_public({**data,"city":studio.artist_details(db,user.id,True)["city"]})}
            if action=="draft":
                draft = data
            else:
                if not form.name or (not form.genres and not form.specialties):
                    raise HTTPException(422,"invalid_body")
                _sync(db,user.id,form,False)
                draft, published, hidden = None,data,False
        elif action=="discard":
            draft = None
        else:
            if not row.name or row.hidden==(action=="hide"):
                raise HTTPException(409,"stale_revision")
            saved = _current(row,studio.artist_details(db,user.id,True))
            saved.pop("city",None)
            form = Form.model_validate(saved)
            hidden = action=="hide"
            _sync(db,user.id,form,hidden)
            published = form.model_dump(mode="json")
        _write(db,user.id,draft=draft,published=published,hidden=hidden,pinned=row.pinned)
        studio.audit(db,request,user,"artist."+action,user.id,{"revision":[row.revision,row.revision+1]})
        return _state(db,user.id)

    @api.put("/music/me/pin")
    def pin(body: Pin,request: Request,user=Depends(caller),db=Depends(connection)):
        from .uploads import _author_lock
        _author_lock(db,user.id)
        row = _row(db,user.id,own=True)
        if not row.name or (body.track_id and not _eligible(db,user.id,body.track_id)):
            raise HTTPException(404,"track_missing")
        _write(db,user.id,draft=row.draft,published=row.published,hidden=row.hidden,pinned=body.track_id)
        studio.audit(db,request,user,"artist.pin",user.id,{"pinned":bool(body.track_id)})
        return {"track_id":body.track_id,"revision":row.revision+1}


def decorate_page(db, result, viewer, artist, preview=False):
    mine = result["mine"]
    row = _row(db, artist, own=mine)
    if row.hidden and not mine and not preview:
        raise HTTPException(404,"artist_missing")
    data = _current(row,result["profile"])
    if row.name:
        # Hidden destinations only belong in the private form.
        result["profile"] = _public(data)
        if mine:
            # Preserve the existing owner-only manual city and editor state.
            result["profile"].update({k:data.get(k) for k in ("city","public_city","profile_cover")})
    summary = db.execute(text("""
        WITH latest AS (
            SELECT DISTINCT ON (t.id) v.status FROM tracks t JOIN track_versions v
                ON v.track_id=t.id AND v.owner_id=t.owner_id
            WHERE t.owner_id=:id AND (t.visible OR :mine)
              AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
            ORDER BY t.id,v.version_no DESC
        )
        SELECT (SELECT count(*) FROM releases WHERE owner_id=:id AND (visible OR :mine)) AS release_count,
               count(*) AS demo_count,count(*) FILTER(WHERE status='demo') AS only_demos
        FROM latest
    """), {"id":artist,"mine":mine}).mappings().one()
    page = {**summary,"published":bool(row.name) and not row.hidden}
    if mine:
        page.update(revision=row.revision,has_draft=row.draft is not None,hidden=row.hidden)
    if summary.demo_count:
        candidates = db.execute(published(db, f"""
            WITH latest AS (
                SELECT DISTINCT ON (t.id) {music.DEMO.split("SELECT",1)[1]}
                AND t.visible AND t.owner_id=:artist
                AND NOT EXISTS (SELECT FROM zrd_extensions.broadcast_withdrawals w WHERE w.track_id=t.id
                    AND w.track_version_id=v.track_version_id)
                ORDER BY t.id,v.version_no DESC
            )
            SELECT * FROM latest WHERE track_id=:pin OR track_id=(
                SELECT track_id FROM latest WHERE audio_url IS NOT NULL
                ORDER BY (track_id=:pin) DESC,stamp DESC,track_id LIMIT 1)
        """), {"uid":viewer,"artist":artist,"pin":row.pinned}).mappings().all()
        for item in music.decorate(db,candidates,studio.current(db).settings):
            if item["track_id"] == row.pinned:
                page["pinned"] = item
            if item["audio_url"]:
                page["playable"] = item
    result["page"] = page
