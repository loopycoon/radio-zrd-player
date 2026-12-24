"""Review already public material using native visibility, with recoverable staff decisions."""
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request, Response, Query
from pydantic import Field
from sqlalchemy import text

from . import access, studio, portfolio
from .feedback import _valid_session

LOG="zrd_extensions.material_decisions"
Kind=Literal["post","comment","moment","playlist","work","artist"]
Action=Literal["taken","approved","clarify","returned","rejected","hidden","trashed",
               "restored","appeal","upheld","resubmit"]
CAP={"post":"projects","comment":"comments","moment":"comments","playlist":"stations",
     "work":"stations","artist":"stations"}
HIDE={"hidden","rejected","trashed"}
PAGE=24


class Decision(studio.Fields):
    action:Action
    note:str=Field("",max_length=1200)
    revision:int=Field(ge=0,le=2**63-1,strict=True)
    fingerprint:str=Field(pattern=r"^[a-f0-9]{64}$")


def installed(db):
    return bool(db.scalar(text("SELECT to_regclass('zrd_extensions.material_decisions')")))


def guard(db,kind,key):
    if installed(db) and db.scalar(text(f"""
        SELECT blocked FROM {LOG} WHERE kind=:kind AND object_id=:id ORDER BY revision DESC LIMIT 1
    """),{"kind":kind,"id":key}):
        raise HTTPException(409,"moderated_material")


def public_images(kind):
    """Return references only. The existing image readers recheck visibility on each request."""
    if kind=="post":
        # The public post reader authorizes its post ID, never the author's private image ID.
        return """CASE WHEN coalesce(x.project_art_id,x.image_id) IS NOT NULL
            THEN jsonb_build_array(jsonb_build_object('kind','project','id',x.id)) END"""
    if kind=="playlist":
        return """(SELECT jsonb_build_array(jsonb_build_object('kind','cover','id',a.id))
            FROM zrd_extensions.artwork a JOIN zrd_extensions.playlist_art_rights pr
                ON pr.artwork_id=a.id AND pr.owner_id=a.owner_id AND pr.sha256=a.sha256
            WHERE pr.playlist_id=x.id AND a.id=x.cover AND a.owner_id=x.owner_id
                AND a.state='ready' AND a.kind='cover' AND v.is_public)"""
    if kind=="work":
        return """(SELECT jsonb_agg(jsonb_build_object('kind','cover','id',a.id)
                                   ORDER BY (a.id=x.image_id) DESC,a.id)
            FROM zrd_extensions.artwork a
            WHERE a.owner_id=x.owner_id AND a.kind='cover' AND a.state='ready'
                AND (a.id=x.image_id OR jsonb_exists(x.details->'gallery',a.id::text)))"""
    if kind=="artist":
        return """(SELECT jsonb_agg(jsonb_build_object('kind',ref.kind,'id',ref.image))
            FROM zrd_extensions.artist_details p
            CROSS JOIN LATERAL (VALUES
                ('avatar',p.avatar),
                ('profile',CASE WHEN p.public_cover THEN p.profile_cover END)
            ) ref(kind,image)
            WHERE p.user_id=x.user_id AND ref.image IS NOT NULL)"""
    return "NULL::jsonb"


def source(db,kind,preview=False):
    # Only public projections may enter the staff queue. A hidden item is readable
    # only if this queue hid it and the public projection is unchanged.
    extra=""
    if kind=="post":
        table,key,owner,label,body,state="community_posts","id","author_id","x.title","x.body","x.state"
        extra=" AND x.visibility='members' AND x.kind<>'boost'"
    elif kind=="comment":
        table,key,owner,label,body,state="community_comments","id","author_id","'Комментарий'","x.body","x.hidden::text"
        extra=""" AND EXISTS(SELECT FROM zrd_extensions.community_posts p WHERE p.id=x.post_id
                            AND p.visibility='members' AND p.kind<>'boost' AND p.state<>'hidden')"""
    elif kind=="moment":
        table,key,owner,label,body,state="moments","id","author","'Обсуждение трека'","coalesce(x.body,x.emoji)","x.state"
        extra=""" AND x.state<>'deleted' AND EXISTS(SELECT FROM tracks t JOIN track_versions v ON t.id=v.track_id
            WHERE x.track_id=t.id AND v.track_version_id=x.version AND t.visible
                AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL)
            AND (x.root_id IS NULL OR EXISTS(SELECT FROM zrd_extensions.moments a WHERE a.id=x.root_id AND a.state='visible'))"""
    elif kind=="playlist":
        table,key,owner,label,body,state="playlists","id","owner_id","x.name","v.description","v.is_public::text"
    elif kind=="work":
        table,key,owner,label,body,state="portfolio_works","id","owner_id","x.title","x.details->>'description'","x.hidden::text"
        extra=" AND ("+portfolio.visible(db,"x")+" OR x.hidden)"
    else:
        table,key,owner,label,body,state="artist_pages","user_id","user_id","x.published->>'name'","x.published->>'bio'","x.hidden::text"
        extra=" AND x.published IS NOT NULL"
    hidden={"post":"hidden","moment":"hidden","playlist":"false"}.get(kind,"true")
    join=" JOIN zrd_extensions.playlist_visibility v ON v.playlist_id=x.id" if kind=="playlist" else ""
    lock="x,v" if join else "x"
    digest={
        "artist":"x.published::text","playlist":"concat(x.revision,'/',x.name,'/',v.description)",
        "post":"(to_jsonb(x)-'state')::text","moment":"(to_jsonb(x)-'state')::text"
    }.get(kind,"(to_jsonb(x)-'hidden')::text")
    return f"""
        SELECT x.{key} AS id,x.{owner} AS owner_id,{state} AS native,
            {label} AS title,coalesce({body},'') AS body,sha256(convert_to({digest},'UTF8')) AS digest,
            {public_images(kind) if preview else "NULL::jsonb"} AS images,
            ({state})='{hidden}' AS hidden
        FROM zrd_extensions.{table} x {join}
        WHERE true {extra}
    """,f"x.{key}",lock


def rows(db,user,kind,scope="public",key=None,offset=0,focus=None):
    sql,col,lock=source(db,kind,preview=scope=="public")
    if key:
        sql+=f" AND {col}=:id FOR UPDATE OF {lock}"
    elif focus:
        sql+=f" AND {col}=:id"
    # Avoid revealing a changed private playlist after its public copy was hidden.
    return db.execute(text(f"""
        WITH objects AS ({sql})
        SELECT x.*,coalesce(d.revision,0) AS revision,d.action,d.note,d.actor,d.previous,d.stamp,
            u.role AS author_role,coalesce(d.blocked,false) AS blocked
        FROM objects x JOIN users u ON u.id=x.owner_id
        LEFT JOIN LATERAL (SELECT * FROM {LOG} a WHERE a.kind=:kind AND a.object_id=x.id
             AND a.owner_id=x.owner_id ORDER BY a.revision DESC LIMIT 1) d ON true
        WHERE (NOT x.hidden OR (d.blocked AND x.digest=d.fingerprint))
          AND ((:scope='mine' AND x.owner_id=:uid AND d.id IS NOT NULL)
            OR (:scope='public' AND NOT x.hidden)
            OR (:scope='bin' AND x.hidden)
            OR (:scope='all'))
        ORDER BY d.stamp DESC NULLS LAST,x.id LIMIT :take OFFSET :offset
    """),dict(id=key or focus,scope=scope,kind=kind,uid=user.id,take=PAGE+1,offset=offset)).mappings().all()


def choices(user,kind,row):
    if user.id==row.owner_id:
        if row.action in ("returned","clarify"):
            return ["resubmit"]
        if row.action in HIDE:
            return ["appeal"]
        return []
    if not access.allowed(user.role,CAP[kind]):
        return []
    if row.author_role=="owner" or (row.author_role=="admin" and user.role!="owner"):
        return []
    if row.action=="appeal":
        return ["upheld","restored"] if user.role in ("admin","owner") else []
    if row.hidden:
        return ["restored"] + ([] if row.action in ("trashed","upheld") else ["trashed"])
    if row.action=="taken" and row.actor!=user.id and user.role=="moderator":
        return []
    return ([] if row.action=="taken" else ["taken"])+["approved","clarify","returned","rejected","hidden","trashed"]


def visibility(db,kind,key,restore,previous):
    values={"id":key,"hide":not restore}
    if kind=="post":
        db.execute(text("UPDATE zrd_extensions.community_posts SET state=:state WHERE id=:id"),
                   dict(id=key,state=previous if restore else "hidden"))
    if kind in ("comment","work"):
        table="community_comments" if kind=="comment" else "portfolio_works"
        db.execute(text(f"UPDATE zrd_extensions.{table} SET hidden=:hide WHERE id=:id"),values)
    if kind=="playlist":
        db.execute(text("UPDATE zrd_extensions.playlist_visibility SET is_public=NOT :hide,changed_at=now() WHERE playlist_id=:id"),values)
        db.execute(text("UPDATE zrd_extensions.playlists SET revision=revision+1 WHERE id=:id"),values)
    if kind=="moment":
        from . import moments, votes
        if not restore and votes.linked(db,key):
            db.execute(text("UPDATE zrd_extensions.version_votes SET active=false WHERE active AND source_moment=:id"),values)
        version=db.scalar(text("""UPDATE zrd_extensions.moments SET state=:state WHERE id=:id RETURNING version"""),
                          dict(id=key,state="visible" if restore else "hidden"))
        moments.bump(db,version)
    if kind=="artist":
        from . import artist_pages
        row=artist_pages._row(db,key,own=True)
        form=artist_pages.Form.model_validate(artist_pages.compatible(row.published))
        artist_pages._sync(db,key,form,not restore)
        artist_pages._write(db,key,draft=row.draft,published=row.published,hidden=not restore,pinned=row.pinned)


def attach(api,connection,session):
    def caller(response:Response,user=Depends(session),db=Depends(connection)):
        response.headers["Cache-Control"]="private, no-store"
        if not installed(db):
            raise HTTPException(503,"studio_unavailable")
        if not user.city_id:
            raise HTTPException(403,"city_required")
        return user

    def check(user,kind,owned=False):
        if not owned and not access.allowed(user.role,CAP[kind]):
            raise HTTPException(403,"forbidden")

    @api.get("/materials/{kind}")
    def queue(kind:Kind,scope:Literal["mine","public","bin"]="mine",offset:int=Query(0,ge=0,le=100000),
              object_id:UUID|None=None,user=Depends(caller),db=Depends(connection)):
        check(user,kind,scope=="mine")
        data=rows(db,user,kind,scope,offset=offset,focus=object_id)
        items=[dict(id=r.id,title=r.title,body=r.body,action=r.action,note=r.note,stamp=r.stamp,images=r.images or [],
                    revision=r.revision,fingerprint=bytes(r.digest).hex(),choices=choices(user,kind,r))
               for r in data[:PAGE]]
        return {"items":items,"next":offset+PAGE if len(data)>PAGE else None}

    @api.get("/materials/{kind}/{key}")
    def history(kind:Kind,key:UUID,offset:int=Query(0,ge=0,le=100000),user=Depends(caller),db=Depends(connection)):
        data=db.execute(text(f"""
            SELECT action,stamp,revision,note,actor=:uid AS mine,actor=owner_id AS author
            FROM {LOG} WHERE kind=:kind AND object_id=:key AND (owner_id=:uid OR :staff)
            ORDER BY revision DESC LIMIT :take OFFSET :offset
        """),dict(kind=kind,key=key,uid=user.id,staff=access.allowed(user.role,CAP[kind]),take=PAGE+1,offset=offset)).mappings().all()
        if not data:
            raise HTTPException(404,"not_found")
        return {"items":data[:PAGE],"next":offset+PAGE if len(data)>PAGE else None}

    @api.post("/materials/{kind}/{key}")
    def decide(kind:Kind,key:UUID,body:Decision,request:Request,user=Depends(caller),db=Depends(connection)):
        action=body.action
        personal=action in ("appeal","resubmit")
        check(user,kind,personal)
        if action not in ("taken","approved") and len(body.note.strip())<3:
            raise HTTPException(422,"reason_required")
        if kind=="artist":
            from .uploads import _author_lock
            _author_lock(db,key)
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 125))"),{"key":str(key)})
        found=rows(db,user,kind,"all",key)
        if not found:
            raise HTTPException(404,"not_found")
        row=found[0]
        if personal and row.owner_id!=user.id:
            raise HTTPException(404,"not_found")
        if row.revision!=body.revision or bytes(row.digest).hex()!=body.fingerprint:
            raise HTTPException(409,"stale_revision")
        if action not in choices(user,kind,row):
            raise HTTPException(403,"forbidden")
        if row.action=="appeal" and db.scalar(text(f"""
            SELECT actor=:uid FROM {LOG} WHERE object_id=:id AND kind=:kind
            AND action IN ('hidden','rejected','trashed') ORDER BY revision DESC LIMIT 1
        """),dict(uid=user.id,id=key,kind=kind)):
            raise HTTPException(403,"forbidden")
        _valid_session(db,user)
        previous=row.previous if row.blocked else row.native
        blocked=action in HIDE or (row.blocked and action!="restored")
        fingerprint=row.digest
        if blocked!=row.hidden:
            visibility(db,kind,key,not blocked,previous)
            if kind=="playlist":
                fingerprint=db.scalar(text("""SELECT sha256(convert_to(concat(x.revision,'/',x.name,'/',v.description),'UTF8'))
                    FROM zrd_extensions.playlists x JOIN zrd_extensions.playlist_visibility v ON x.id=v.playlist_id
                    WHERE x.id=:id"""),{"id":key})
        db.execute(text(f"""
            INSERT INTO {LOG}(kind,object_id,owner_id,actor,action,note,revision,previous,blocked,fingerprint)
            VALUES(:kind,:key,:owner,:actor,:action,:note,:revision,:previous,:blocked,:fp)
        """),dict(kind=kind,key=key,owner=row.owner_id,actor=user.id,action=action,note=body.note,
                  revision=row.revision+1,previous=previous,blocked=blocked,fp=fingerprint))
        studio.audit(db,request,user,"material."+action,key,{"kind":kind,"revision":row.revision+1})
        return {"action":action,"revision":row.revision+1}
