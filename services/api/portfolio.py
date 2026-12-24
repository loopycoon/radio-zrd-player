"""Consent for recording references and named professional credits. No audio is copied."""
import json
from datetime import date
from typing import Literal
from uuid import UUID, uuid4, uuid5

from fastapi import Depends, HTTPException, Request, Response
from pydantic import Field, StrictBool, model_validator
from sqlalchemy import text

from . import community, listeners, material_rights, music, profession, studio
from .library import Version
from .publication_read import published


class Credit(studio.Fields):
    artist: UUID
    role: str = Field(min_length=1,max_length=80)

    @model_validator(mode="after")
    def check(self):
        if profession.RETIRED.search(self.role):
            raise ValueError("role")
        return self


class Cue(studio.Fields):
    position_ms: int = Field(ge=0,lt=480000,strict=True)
    label: str = Field(min_length=1,max_length=80)


class Work(studio.Fields):
    request_id: UUID | None = None
    format: Literal["other","mix","vocal","part","lyrics","composer","beat","visual","video","promo"] = "other"
    title: str = Field(min_length=1,max_length=160)
    role: str = Field(min_length=1,max_length=80)
    year: int | None = Field(None,ge=1,le=9999,strict=True)
    description: str = Field(min_length=1,max_length=1800)
    outcome: str = Field("",max_length=1000)
    credits: tuple[Credit,...] = Field(default_factory=tuple,max_length=32)
    lyrics: str = Field("",max_length=8000)
    links: list[str] = Field(default_factory=list,max_length=5)
    version: Version | None = None
    comparison: Version | None = None
    marker_ms: int | None = Field(None,ge=0,le=480000,strict=True)
    cues: tuple[Cue,...] = Field(default_factory=tuple,max_length=16)
    image_id: UUID | None = None
    gallery: tuple[UUID,...] = Field(default_factory=tuple,max_length=8)
    public_work_url: str | None = Field(None,min_length=1,max_length=1024)
    external_rights: StrictBool=False
    placement: StrictBool
    rights: StrictBool
    image_rights: StrictBool=False
    text_rights: StrictBool=False

    @model_validator(mode="after")
    def check(self):
        if (not self.rights or not self.placement or (self.lyrics and not self.text_rights)
                or ((self.image_id or self.gallery) and not self.image_rights)
                or (self.public_work_url and not self.external_rights)):
            raise ValueError("rights_required")
        if self.year and self.year>date.today().year:
            raise ValueError("year")
        if profession.RETIRED.search(self.role) or (not self.version and (
                self.comparison or self.marker_ms is not None or self.cues)):
            raise ValueError("role")
        if self.comparison and self.version==self.comparison:
            raise ValueError("comparison")
        if (len({c.artist for c in self.credits})!=len(self.credits)
                or len({c.position_ms for c in self.cues})!=len(self.cues)
                or self.marker_ms in {c.position_ms for c in self.cues}
                or self.image_id in self.gallery or len(set(self.gallery))!=len(self.gallery)
                or self.public_work_url in self.links):
            raise ValueError("duplicate")
        for url in [*self.links,*([self.public_work_url] if self.public_work_url else [])]:
            if len(url)>1024:
                raise ValueError("url")
            music.external(url)
        return self


class Review(studio.Fields):
    decision: Literal["accepted","declined","revoked"]
    public_credit: StrictBool=False


def active(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.portfolio_works') IS NOT NULL")))


def extended(db):
    return bool(db.scalar(text("""
        SELECT count(*)=2 FROM pg_attribute WHERE attrelid=to_regclass('zrd_extensions.work_reviews')
            AND attname IN ('contributor_role','public_credit') AND NOT attisdropped
    """)))


def _public_artist(uid):
    return f"""EXISTS(SELECT FROM artist_profiles author
            LEFT JOIN zrd_extensions.artist_pages artist_page ON artist_page.user_id=author.user_id
            LEFT JOIN zrd_extensions.community_profiles cp ON cp.user_id=author.user_id
            WHERE author.user_id={uid} AND author.name<>'' AND NOT coalesce(artist_page.hidden,false)
              AND coalesce(cp.discoverable,true))"""


def available(alias="w"):
    return f"""
        NOT EXISTS (
            SELECT FROM unnest(ARRAY[{alias}.track_version_id,{alias}.second_version]) key(version)
            WHERE key.version IS NOT NULL AND NOT EXISTS (
                SELECT FROM tracks t JOIN track_versions v ON t.id=v.track_id AND t.owner_id=v.owner_id
                WHERE v.track_version_id=key.version AND t.visible AND v.approved_at IS NOT NULL
                  AND v.withdrawn_at IS NULL
            )
        )
    """


def visible(db, alias="w"):
    if not active(db):
        return "false"
    protected = f"""OR (approval.contributor_role IS NOT NULL AND
        (NOT approval.public_credit OR NOT {_public_artist('approval.partner_id')}))""" if extended(db) else ""
    return f"""(NOT {alias}.hidden AND {available(alias)}
        AND {listeners.current_label(alias+".details->>'role'")}
        AND NOT EXISTS(SELECT FROM zrd_extensions.work_reviews approval
            WHERE approval.work_id={alias}.id AND (approval.decision IS DISTINCT FROM 'accepted' {protected}))
        AND {_public_artist(alias+'.owner_id')})"""


def cover_predicate(db):
    if not active(db):
        return "false"
    return f"""EXISTS(SELECT FROM zrd_extensions.portfolio_works w
        WHERE (w.image_id=a.id OR jsonb_exists(w.details->'gallery',a.id::text))
        AND w.owner_id=a.owner_id AND ({visible(db)} OR
           (NOT w.hidden AND {available()} AND EXISTS(SELECT FROM zrd_extensions.work_reviews approval
               WHERE approval.work_id=w.id AND approval.partner_id=:uid
                 AND (approval.decision IS NULL OR approval.decision='accepted')))))"""


def _credit_rows():
    # Invited reviewers see their own role. Other participants are named only
    # after giving explicit permission and while their profile is public.
    return f"""r.contributor_role AS my_role,
        (SELECT coalesce(jsonb_agg(jsonb_build_object(
               'id',person.user_id,'name',person.name,'role',c.contributor_role)
               ORDER BY person.name,person.user_id),'[]'::jsonb)
         FROM zrd_extensions.work_reviews c JOIN artist_profiles person ON c.partner_id=person.user_id
         WHERE c.work_id=w.id AND c.decision='accepted' AND c.public_credit
           AND {_public_artist("c.partner_id")}) AS credits,"""


def _owns_or_credited(bind, use_credits):
    if not use_credits:
        return f"w.owner_id={bind}"
    return f"""(w.owner_id={bind} OR EXISTS(SELECT FROM zrd_extensions.work_reviews c
        WHERE c.work_id=w.id AND c.partner_id={bind} AND c.public_credit AND c.decision='accepted'))"""


class Picture(studio.Fields):
    work: UUID
    image: UUID


class Selection(studio.Fields):
    music: tuple[UUID, ...] = Field(max_length=10)
    photos: tuple[Picture, ...] = Field(max_length=10)

    @model_validator(mode="after")
    def unique(self):
        if len(set(self.music)) != len(self.music) or len({p.image for p in self.photos}) != len(self.photos):
            raise ValueError("duplicate")
        return self


class Showcase(Selection):
    revision: int = Field(ge=0, lt=2**31-1, strict=True)


def _showcase_enabled(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.profile_showcase') IS NOT NULL")))


def _resolve(db, owner, selection, *, validate=False):
    # Never expose raw saved identifiers. All references must still be public, consensual
    # and attached to the same portfolio work at the time of each profile view.
    ids = set(selection.music) | {p.work for p in selection.photos}
    if not ids:
        return {"music": [], "photos": []}
    data = db.execute(published(db, f"""
        SELECT w.id,w.title,w.owner_id,w.image_id,w.track_version_id AS version,
               v.track_id,(v.preview_allowed AND v.telegram_file_id IS NOT NULL) AS playable,
               w.details->>'format' AS format,w.details->'marker_ms' AS marker_ms,
               coalesce(c.contributor_role,w.details->>'role') AS role,
               CASE WHEN 'external_reference'=ANY(consent.permissions)
                   THEN w.details->>'public_work_url' END AS external,
               ARRAY(SELECT a.id FROM zrd_extensions.artwork a
                     WHERE 'images'=ANY(consent.permissions) AND a.owner_id=w.owner_id
                       AND a.kind='cover' AND a.state='ready'
                       AND (a.id=w.image_id OR jsonb_exists(w.details->'gallery',a.id::text))) AS images
        FROM zrd_extensions.portfolio_works w
        JOIN zrd_extensions.material_rights consent ON consent.actor_id=w.owner_id
          AND consent.material='portfolio' AND consent.version='1' AND consent.object_id=w.id::text
          AND 'placement'=ANY(consent.permissions) AND 'portfolio'=ANY(consent.permissions)
        LEFT JOIN zrd_extensions.work_reviews c ON c.work_id=w.id AND c.partner_id=:owner
        LEFT JOIN track_versions v ON v.track_version_id=w.track_version_id
        WHERE w.id=ANY(CAST(:ids AS uuid[])) AND {visible(db)}
          AND {_owns_or_credited(':owner', True)}
    """), {"owner": owner, "ids": list(ids)}).mappings()
    public = {r.id:r for r in data}
    tracks, photos = [], []
    for key in selection.music:
        item = public.get(key)
        if not item:
            continue
        if not item.version and (not item.external or item.format not in ("mix","vocal","part","lyrics","composer","beat")):
            continue
        tracks.append(dict(id=item.id,title=item.title,role=item.role,version=item.version,
                           track_id=item.track_id,playable=bool(item.playable),marker_ms=item.marker_ms,
                           image_id=item.image_id if item.image_id in item.images else None,
                           external=item.external))
    for ref in selection.photos:
        item = public.get(ref.work)
        # Permission to credit a co-author is not permission to curate the author's photos.
        if item and item.owner_id==owner and ref.image in item.images:
            photos.append(dict(work=ref.work,image=ref.image,title=item.title))
    if validate and (len(tracks)!=len(selection.music) or len(photos)!=len(selection.photos)):
        raise HTTPException(409, "showcase_unavailable")
    return {"music":tracks,"photos":photos}


def _showcase(db, owner, personal):
    record = db.execute(text("""
        SELECT revision,selection FROM zrd_extensions.profile_showcase WHERE owner_id=:owner
    """), {"owner":owner}).first()
    result = _resolve(db, owner, Selection.model_validate(record.selection)) if record else {"music":[], "photos":[]}
    if personal:
        result["revision"] = record.revision if record else 0
    return result


def attach(api,connection,participant):
    def member(response:Response,user=Depends(participant),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not active(db):
            raise HTTPException(503,"studio_unavailable")
        return user

    @api.get("/music/works")
    def works(owner:UUID|None=None,version:Version|None=None,inbox:bool=False,offset:int=0,work_id:UUID|None=None,
              user=Depends(member),db=Depends(connection)):
        if not 0<=offset<2**31 or sum([owner is not None,version is not None,inbox])>1:
            raise HTTPException(422,"invalid_body")
        modern=extended(db)
        scope=f"w.owner_id=:uid OR (r.public_credit AND {visible(db)})" if modern else "w.owner_id=:uid"
        if inbox:
            scope=f"r.partner_id=:uid AND {available()} AND (r.decision IS NULL OR r.decision='accepted')"
        if owner:
            scope=f"{_owns_or_credited(':owner',modern)} AND {visible(db)}"
        if version:
            scope=f"""w.track_version_id=:version AND {visible(db)}
                AND EXISTS(SELECT FROM zrd_extensions.work_reviews proof
                   WHERE proof.work_id=w.id AND proof.decision='accepted')"""
        rows=db.execute(published(db,f"""
            SELECT w.id,w.title,w.owner_id,w.details,w.image_id,w.created_at,w.owner_id=:uid AS mine,
               {_credit_rows() if modern else ""}
               a.name, r.decision AS my_decision, v.track_id,v.track_version_id AS version,
               CASE WHEN {_public_artist('v.owner_id')} THEN v.owner_id END AS recording_artist,
               v.title AS recording_title, u.title AS comparison_title,
               v.preview_allowed AND v.telegram_file_id IS NOT NULL AND {available()} AS playable,
               u.track_id AS comparison_track,w.second_version AS comparison,
               u.preview_allowed AND u.telegram_file_id IS NOT NULL AND {available()} AS compare_audio,
               CASE WHEN NOT EXISTS(SELECT FROM zrd_extensions.work_reviews x WHERE x.work_id=w.id)
                     THEN 'declared'
                    WHEN EXISTS(SELECT FROM zrd_extensions.work_reviews x
                        WHERE x.work_id=w.id AND x.decision IN ('declined','revoked')) THEN 'declined'
                    WHEN EXISTS(SELECT FROM zrd_extensions.work_reviews x
                        WHERE x.work_id=w.id AND x.decision IS NULL) THEN 'pending'
                    ELSE 'confirmed' END AS status
            FROM zrd_extensions.portfolio_works w
            JOIN artist_profiles a ON a.user_id=w.owner_id
            LEFT JOIN zrd_extensions.work_reviews r ON r.work_id=w.id AND r.partner_id=:uid
            LEFT JOIN track_versions v ON v.track_version_id=w.track_version_id
            LEFT JOIN track_versions u ON u.track_version_id=w.second_version
            WHERE NOT w.hidden AND ({scope}) AND (CAST(:work AS uuid) IS NULL OR w.id=:work)
            ORDER BY w.created_at DESC,w.id LIMIT 25 OFFSET :offset
        """),{"uid":user.id,"owner":owner,"version":version,"offset":offset,"work":work_id}).mappings().all()
        result = {"items":rows[:24],"next":offset+24 if len(rows)>24 else None}
        if not offset and not (version or work_id or inbox) and _showcase_enabled(db):
            result["showcase"] = _showcase(db,owner or user.id,owner is None)
        return result

    @api.put("/music/works/showcase")
    def update_showcase(body:Showcase,request:Request,user=Depends(member),db=Depends(connection)):
        if not _showcase_enabled(db):
            raise HTTPException(503,"studio_unavailable")
        community.acquire_writer(db,user.id)
        profession.require_profile(db,user.id)
        result = _resolve(db,user.id,body,validate=True)
        args = {"owner":user.id, "revision":body.revision, "data":body.model_dump_json(exclude={"revision"})}
        if body.revision:
            revision = db.scalar(text("""
                UPDATE zrd_extensions.profile_showcase SET selection=CAST(:data AS jsonb),revision=revision+1
                WHERE owner_id=:owner AND revision=:revision RETURNING revision
            """),args)
        else:
            revision = db.scalar(text("""
                INSERT INTO zrd_extensions.profile_showcase(owner_id,revision,selection)
                VALUES(:owner,1,CAST(:data AS jsonb)) ON CONFLICT DO NOTHING RETURNING revision
            """),args)
        if not revision:
            raise HTTPException(409,"stale_revision")
        studio.audit(db,request,user,"portfolio.showcase",user.id,
                     {"revision":revision,"music":len(result["music"]),"photos":len(result["photos"])})
        return {**result,"revision":revision}


    @api.post("/music/works")
    def submit(body:Work,request:Request,user=Depends(member),db=Depends(connection)):
        community.acquire_writer(db,user.id)
        profession.require_profile(db,user.id)
        if not extended(db):
            raise HTTPException(503,"studio_unavailable")
        key=uuid5(user.id,"portfolio:"+str(body.request_id)) if body.request_id else uuid4()
        data=body.model_dump(mode="json")
        digest=material_rights.fingerprint(data)
        if body.request_id:
            saved=db.execute(text("""
                SELECT w.hidden,e.sha256,EXISTS(SELECT FROM zrd_extensions.work_reviews r
                    WHERE r.work_id=w.id) AS invited
                FROM zrd_extensions.portfolio_works w JOIN zrd_extensions.material_rights e
                  ON e.actor_id=w.owner_id AND e.object_id=w.id::text AND e.material='portfolio' AND e.version='1'
                WHERE w.id=:id AND w.owner_id=:uid
            """),{"id":key,"uid":user.id}).first()
            if saved:
                if saved.hidden or saved.sha256!=digest:
                    raise HTTPException(409,"request_conflict")
                return {"id":key,"status":"pending" if saved.invited else "declared"}
        community.quota(db,"zrd_extensions.portfolio_works","owner_id",user.id,"daily_posts")
        for image in (body.image_id,*body.gallery):
            studio.require_art(db,user.id,image,"cover")
        contributors={c.artist:c.role for c in body.credits}
        if contributors:
            count=db.scalar(text(f"""
                SELECT count(*) FROM users artist
                WHERE artist.id=ANY(CAST(:people AS uuid[])) AND artist.id<>:uid
                    AND artist.city_id IS NOT NULL AND {_public_artist('artist.id')}
            """),{"people":list(contributors),"uid":user.id})
            if count!=len(contributors):
                raise HTTPException(404,"not_found")
        owners=set()
        for version in filter(None,(body.version,body.comparison)):
            item=db.execute(text("""
                SELECT v.owner_id,u.duration_seconds FROM tracks t
                JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
                LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id AND u.owner_id=v.owner_id
                WHERE t.visible AND v.track_version_id=:v AND v.approved_at IS NOT NULL
                  AND v.withdrawn_at IS NULL
            """),{"v":version}).first()
            if not item:
                raise HTTPException(404,"track_missing")
            if version==body.version:
                for pos in (body.marker_ms,*(cue.position_ms for cue in body.cues)):
                    if pos is not None and (not item.duration_seconds or pos>=item.duration_seconds*1000):
                        raise HTTPException(422,"invalid_position")
            owners.add(item.owner_id)
        owners.discard(user.id)
        owners.update(contributors)
        db.execute(text("""
            INSERT INTO zrd_extensions.portfolio_works
                (id,owner_id,title,details,track_version_id,second_version,image_id)
            VALUES(:id,:uid,:title,CAST(:details AS jsonb),:v,:b,:image)
        """),{"id":key,"uid":user.id,"title":body.title,"v":body.version,"b":body.comparison,
              "image":body.image_id,"details":json.dumps({k:data[k] for k in
                  ("role","year","description","lyrics","links","marker_ms","format","outcome",
                   "cues","gallery","public_work_url")})})
        for target in owners:
            db.execute(text("""INSERT INTO zrd_extensions.work_reviews(work_id,partner_id,contributor_role)
                                VALUES(:id,:target,:role)"""),
                       {"id":key,"target":target,"role":contributors.get(target)})
        rights=["portfolio","placement"]
        if body.image_id or body.gallery:
            rights.append("images")
        if body.lyrics:
            rights.append("lyrics_publication")
        if body.public_work_url:
            rights.append("external_reference")
        if contributors:
            rights.append("participant_invitation")
        material_rights.record(db,user.id,"portfolio",key,1,digest,rights)
        studio.audit(db,request,user,"portfolio.submitted",key,{"approvals":len(owners)})
        return {"id":key,"status":"pending" if owners else "declared"}

    @api.put("/music/works/{work}/decision")
    def confirm(work:UUID,body:Review,request:Request,user=Depends(member),db=Depends(connection)):
        if not extended(db):
            raise HTTPException(503,"studio_unavailable")
        if body.public_credit and body.decision!="accepted":
            raise HTTPException(422,"invalid_body")
        result=db.execute(text(f"""
            UPDATE zrd_extensions.work_reviews r
            SET decision=:decision,decided_at=clock_timestamp(),public_credit=:credit
            FROM zrd_extensions.portfolio_works w
            WHERE w.id=r.work_id AND w.id=:id AND r.partner_id=:uid AND w.owner_id<>:uid
            AND NOT w.hidden AND (
                (:decision='revoked' AND r.decision='accepted') OR
                (:decision IN ('accepted','declined') AND r.decision IS NULL AND {available()}
                  AND (:decision='declined' OR ((r.contributor_role IS NOT NULL)=:credit))))
            RETURNING w.id,r.contributor_role,w.details,w.track_version_id,w.second_version,w.title,w.image_id
        """),{"decision":body.decision,"uid":user.id,"id":work,"credit":body.public_credit}).mappings().first()
        if not result:
            raise HTTPException(404,"not_found")
        if body.public_credit:
            profession.require_profile(db,user.id)
            material_rights.record(db,user.id,"portfolio_credit",work,1,
                                   material_rights.fingerprint(dict(result)),["credit","placement"])
        studio.audit(db,request,user,"portfolio."+body.decision,work,{})
        return {"decision":body.decision}

    @api.delete("/music/works/{work}")
    def hide(work:UUID,request:Request,user=Depends(member),db=Depends(connection)):
        result=db.scalar(text("""
            UPDATE zrd_extensions.portfolio_works SET hidden=true
            WHERE id=:id AND owner_id=:uid AND NOT hidden RETURNING id
        """),{"id":work,"uid":user.id})
        if not result:
            raise HTTPException(404,"not_found")
        studio.audit(db,request,user,"portfolio.hidden",work,{})
        return {"hidden":True}
