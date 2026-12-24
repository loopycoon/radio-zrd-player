"""People, collaborative classifieds and community publications."""

import json
from base64 import b64encode
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from pydantic import Field, StrictBool, ValidationError, field_validator, model_validator
from sqlalchemy import text

from services.bot.storage import MediaRef

from . import feed_media, listeners, profession
from .access import allowed
from .music import external
from .settings import community_limit, current
from .studio import Fields, Labels, Word, audit, image_policy, require_art
from . import follows as subscriptions

Kind = Literal["collaboration", "release", "event", "experience"]
WorkMode = Literal["local", "remote", "either"]
Compensation = Literal["creative", "barter", "paid", "arranged"]
FollowKind = Literal["artist", "listener", "genre", "style", "city"]
PAGE = 30

PEOPLE = """
    FROM artist_profiles a JOIN users u ON a.user_id=u.id
    LEFT JOIN cities c ON c.id=u.city_id AND c.active
    LEFT JOIN zrd_extensions.artist_details a_details ON a_details.user_id=u.id
    LEFT JOIN zrd_extensions.community_profiles p ON p.user_id=u.id
"""
PUBLIC_CITY = "CASE WHEN a_details.info->>'public_city'='true' THEN c.canonical_name END"
POSTS = "zrd_extensions.community_posts"
COMMENTS = "zrd_extensions.community_comments"
RESPONSES = "zrd_extensions.community_responses"
SUPPORT = "zrd_extensions.community_help"
FOLLOWS = "zrd_extensions.community_follows"
SAVED = "zrd_extensions.community_saved"
VISIBLE = "p.kind <> 'boost' AND p.state <> 'hidden' AND (p.visibility='members' OR p.author_id=:uid)"
AUTHORS = "LEFT JOIN artist_profiles a ON a.user_id=p.author_id"
POST_FOLLOW_MATCH = f"""
    (f.kind='artist' AND f.subject=CAST(p.author_id AS text)
        AND NOT EXISTS(SELECT FROM zrd_extensions.community_profiles cp
                       WHERE cp.user_id=p.author_id AND NOT cp.discoverable))
    OR (f.kind='project' AND f.subject=CAST(p.id AS text))
    OR (f.kind='city' AND d.info->>'public_city'='true' AND f.subject={listeners.lower_ru('c.canonical_name')})
    OR (f.kind='genre' AND EXISTS (SELECT FROM jsonb_array_elements_text(d.info->'genres') entry(label)
        WHERE {listeners.lower_ru('entry.label')}=f.subject))
    OR (f.kind='style' AND EXISTS (SELECT FROM jsonb_array_elements_text(d.info->'styles') entry(label)
        WHERE {listeners.lower_ru('entry.label')}=f.subject))
"""
PROJECT_IMAGES = "zrd_extensions.project_artwork"
PROJECT_KINDS = frozenset({"collaboration", "event"})
MEDIA_COLUMNS = "kind,bot_id,chat_id,message_id,file_id,file_unique_id,size_bytes,sha256"
MEDIA_SELECT = ",".join("a." + name for name in MEDIA_COLUMNS.split(","))
LIVE_SESSION = """EXISTS(SELECT FROM sessions s WHERE s.user_id=:uid AND s.digest=:token
                    AND s.expires_at>clock_timestamp() AND s.membership_verified)"""


class DirectoryFilters(Fields):
    kind: Literal["all","artist","listener","specialist"] = "all"
    profession: str = Field("",max_length=480)
    country: str = Field("",max_length=80)
    instrument: str = Field("",max_length=80)
    daw: str = Field("",max_length=80)
    service: str = Field("",max_length=80)
    terms: str = Field("",max_length=80)
    years: int = Field(0,ge=0,le=125)
    specialist_score: int = Field(0,ge=0,le=2**31-1)
    completed: int = Field(0,ge=0,le=2**31-1)
    low: int | None = Field(None,ge=0,le=10**9)
    high: int | None = Field(None,ge=0,le=10**9)
    collaboration: bool | None = None
    q: str = Field("", max_length=80)
    city: str = Field("", max_length=80)
    city_id: UUID | None = None
    genre: str = Field("", max_length=80)
    style: str = Field("", max_length=80)
    skill: str = Field("", max_length=80)
    work_mode: WorkMode | None = None
    offset: int = Field(0, ge=0, lt=2**31)


class CommunityProfile(Fields):
    discoverable: StrictBool
    skills: Labels = []
    formats: list[WorkMode] = Field(default_factory=list, max_length=3)

    @field_validator("skills")
    @classmethod
    def valid_skills(cls, values):
        return [profession.role_label(value) for value in values]


Topic = Literal["official","community","artist","premiere","release","event","experience","discussion","listen","project"]
Terms = Literal["","Бесплатно","Взаимопомощь","Бартер","Совместное творчество","Для портфолио","Платно","По договорённости"]
NEWS_KINDS = {"release":"release","premiere":"release","event":"event"}
AD_TERMS = {"Бартер":"barter","Совместное творчество":"creative","Платно":"paid"}


class Ad(Fields):
    direction: Literal["seek","offer"]="seek"
    role: str = Field("",max_length=160)
    category: str = Field("",max_length=160)
    tags: str = Field("",max_length=160)
    examples: str = Field("",max_length=160)
    deadline: str = Field("",max_length=160)
    budget: str = Field("",max_length=160)
    genres: str = Field("",max_length=160)
    styles: str = Field("",max_length=160)
    terms: Terms = ""


class EditPost(Fields):
    attrs: Ad | None = None
    attachments: feed_media.Attachments | None = None
    topic: Topic | None = None
    kind: Kind | None = None
    links: list[str] | None = Field(None,max_length=4)
    place: str | None = Field(None,min_length=1,max_length=128)
    work_mode: WorkMode | None = None
    compensation: Compensation | None = None
    visibility: Literal["members","private"] | None = None
    image_id: UUID | None = None
    rights_image: StrictBool = False
    edition: int = Field(ge=0,strict=True)
    title: str = Field(min_length=1,max_length=160)
    body: str = Field(min_length=1,max_length=2000)


def validate_ad(*values):
    if any(profession.RETIRED.search(value) for value in values):
        raise HTTPException(422,"invalid_profession")


def revision(db,post,uid,n,payload):
    db.execute(text("""
        INSERT INTO zrd_extensions.post_editions(post_id,editor_id,edition,snapshot)
        VALUES(:post,:uid,:n,CAST(:payload AS jsonb))
    """),{"post":post,"uid":uid,"n":n,"payload":json.dumps(payload,default=str)})


class Publication(Fields):
    attrs: Ad = Field(default_factory=Ad)
    attachments: feed_media.Attachments = Field(default_factory=feed_media.Attachments)
    topic: Topic | None = None
    request_id: UUID
    kind: Kind
    title: str = Field(min_length=1, max_length=160)
    body: str = Field(min_length=1, max_length=2000)
    links: list[str] = Field(default_factory=list, max_length=4)
    image_id: UUID | None = None
    rights_image: StrictBool = False
    place: str | None = Field(None, min_length=1, max_length=128)
    work_mode: WorkMode | None = None
    compensation: Compensation | None = None
    visibility: Literal["members", "private"] = "members"

    @model_validator(mode="after")
    def conditions(self):
        if self.kind == "collaboration":
            if self.topic or not self.work_mode or not self.compensation or (self.work_mode == "local" and not self.place):
                raise ValueError("collaboration_details")
            if self.attrs.terms:
                self.compensation = AD_TERMS.get(self.attrs.terms,"arranged")
        elif self.topic and NEWS_KINDS.get(self.topic, "experience") != self.kind:
            raise ValueError("news_topic")
        elif self.place or self.work_mode or self.compensation:
            raise ValueError("collaboration_details")
        if self.image_id and not self.rights_image:
            raise ValueError("image_rights")
        for url in self.links:
            if len(url) > 512:
                raise ValueError("invalid_link")
            external(url)
        return self


def snapshot(body):
    data = body.model_dump(exclude={"rights_image","request_id","attachments"})
    data["attachments"] = body.attachments.selected()
    if body.kind!="collaboration":
        data["attrs"] = {}
    return data


def current_snapshot(post, last):
    previous = last.snapshot if last else {}
    return {**{k:post[k] for k in ("kind","title","body","links","place","work_mode","compensation","visibility")},
            "image_id":post.project_art_id or post.image_id,
            "topic":previous.get("topic"), "attrs":previous.get("attrs",{}),
            "attachments":previous.get("attachments",{})}


def authorize_post(db, user, body):
    if body.kind == "collaboration":
        validate_ad(body.title,body.body,*body.attrs.model_dump().values())
    else:
        profession.require_profile(db,user.id)
    if body.topic=="official" and user.role not in ("admin","owner"):
        raise HTTPException(403,"forbidden")
    feed_media.require_public(db,user.id,body.attachments.selected())


def last_edition(db, post):
    return db.execute(text("""
        SELECT edition,snapshot FROM zrd_extensions.post_editions
        WHERE post_id=:id ORDER BY edition DESC LIMIT 1
    """),{"id":post.id}).first()


def advance_edition(db, post, last, uid, changes):
    previous=current_snapshot(post,last)
    if not last:
        revision(db,post.id,uid,1,previous)
    n=(last.edition if last else 1)+1
    revision(db,post.id,uid,n,{**previous,**changes})
    return n


class ChangePublication(Fields):
    state: Literal["open", "closed", "hidden"] | None = None
    visibility: Literal["members", "private"] | None = None


class PublicationImage(Fields):
    image_id: UUID | None
    rights_image: StrictBool = False


class Message(Fields):
    body: str = Field(min_length=1, max_length=1000)


class Comment(Message):
    request_id: UUID


class ResponseChange(Fields):
    state: Literal["accepted", "declined", "withdrawn", "completed"]


class Toggle(Fields):
    enabled: StrictBool


class Follow(Toggle):
    kind: FollowKind
    subject: Word


def distinct_label(column, parameter):
    return f"""(:{parameter}='' OR EXISTS (
        SELECT FROM jsonb_array_elements_text(coalesce({column},'[]'::jsonb)) entry(label)
        WHERE lower(entry.label)=lower(:{parameter})
    ))"""


def acquire_writer(db, uid):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(CAST(:uid AS text),731915))"), {"uid": uid})


def quota(db, table, column, uid, daily):
    count = db.scalar(text(
        f"SELECT count(*) FROM {table} WHERE {column}=:uid AND created_at>now()-interval '24 hours'"
    ), {"uid": uid})
    if table == POSTS:
        count += db.scalar(text("""
            SELECT count(*) FROM zrd_extensions.post_reopens
            WHERE author_id=:uid AND published_at > now()-interval '24 hours'
        """),{"uid":uid})
    if count >= community_limit(current(db).settings, daily):
        raise HTTPException(429, "slow_down")


def publication(db, post_id, user, *, lock=False):
    row = db.execute(text(f"""
        SELECT p.* FROM {POSTS} p WHERE p.id=:id AND {VISIBLE} {"FOR UPDATE" if lock else ""}
    """), {"id": post_id, "uid": user.id}).mappings().first()
    if row is None:
        raise HTTPException(404, "not_found")
    return row


def open_publication(db, post_id, user, *kinds):
    post = publication(db, post_id, user, lock=True)
    if kinds and post.kind not in kinds:
        raise HTTPException(404, "not_found")
    if post.state != "open":
        raise HTTPException(409, "post_closed")
    return post


def image_link(db, owner, kind, image):
    if image is None:
        return None, None
    if kind in PROJECT_KINDS and db.scalar(text(f"""
        SELECT true FROM {PROJECT_IMAGES} WHERE id=:id AND owner_id=:uid AND state='ready'
    """), {"id":image, "uid":owner}):
        return None, image
    require_art(db, owner, image, "cover")
    return image, None


def response_rows(db, post, user, table, identity, status):
    rows = db.execute(text(f"""
        SELECT r.{identity} AS person_id, coalesce(a.name,'Участник RADIO ZRD') AS name,
            r.body,r.created_at,{status}
        FROM {table} r LEFT JOIN artist_profiles a ON a.user_id=r.{identity}
        WHERE r.post_id=:id AND (:owner OR r.{identity}=:uid)
        ORDER BY r.created_at DESC LIMIT 100
    """), {"id": post.id, "uid": user.id, "owner": post.author_id == user.id}).mappings()
    return {"items": list(rows)}


def attach(api, connection, session):
    def participant(user=Depends(session), db=Depends(connection)):
        if not user.city_id or not allowed(user.role, "participate"):
            raise HTTPException(403, "city_required")
        if db.scalar(text("SELECT to_regclass('zrd_extensions.community_posts')")) is None:
            raise HTTPException(503, "community_unavailable")
        return user

    def artist_catalog(user=Depends(participant), db=Depends(connection)):
        if not current(db).settings["feature_flags"].get("artist_music", True):
            raise HTTPException(403, "music_disabled")
        return user

    profession.attach(api, connection, participant)
    listeners.attach(api, connection, artist_catalog)
    subscriptions.attach(api, connection, artist_catalog)

    @api.get("/community/people")
    def people(filters: Annotated[DirectoryFilters, Query()], user=Depends(artist_catalog), db=Depends(connection)):
        params = filters.model_dump()
        if listeners.installed(db):
            return listeners.people(db, user.id, params, PAGE)
        if filters.kind in ("listener","specialist") or filters.collaboration or filters.completed or filters.specialist_score:
            return {"items": [], "next": None, "total": 0}
        rows = db.execute(text(f"""
            SELECT a.user_id AS id,a.name,a_details.avatar,a.user_id=:uid AS mine,
                {PUBLIC_CITY} AS city,
                coalesce(a_details.info->'genres','[]'::jsonb) AS genres,
                coalesce(a_details.info->'styles','[]'::jsonb) AS styles,
                {listeners.active_labels('p.skills')} AS skills,coalesce(p.formats,'[]'::jsonb) AS formats,
                EXISTS(SELECT FROM {FOLLOWS} f WHERE f.user_id=:uid AND f.kind='artist'
                    AND f.subject=CAST(a.user_id AS text)) AS following
            {PEOPLE}
            WHERE a.name<>'' AND coalesce(p.discoverable,true)
              AND (:q='' OR strpos(lower(a.name),lower(:q))>0)
              AND (:city='' OR lower({PUBLIC_CITY})=lower(:city))
              AND (CAST(:city_id AS uuid) IS NULL OR ({PUBLIC_CITY} IS NOT NULL AND c.id=:city_id))
              AND {distinct_label("a_details.info->'genres'", "genre")}
              AND {distinct_label("a_details.info->'styles'", "style")}
              AND {distinct_label(listeners.active_labels("p.skills"), "skill")}
              AND (CAST(:work_mode AS text) IS NULL OR jsonb_exists(p.formats,:work_mode))
            ORDER BY lower(a.name),a.user_id LIMIT :limit OFFSET :offset
        """), {**params, "uid": user.id, "limit": PAGE + 1}).mappings().all()
        return {"items": rows[:PAGE], "next": filters.offset + PAGE if len(rows) > PAGE else None}

    @api.get("/community/profile")
    def own_profile(user=Depends(artist_catalog), db=Depends(connection)):
        row = db.execute(text("""
            SELECT discoverable,skills,formats FROM zrd_extensions.community_profiles WHERE user_id=:uid
        """), {"uid": user.id}).mappings().first()
        return ({**row,"skills":profession.active_labels(row.skills)} if row
                else {"discoverable": True, "skills": [], "formats": []})

    @api.put("/community/profile")
    def set_profile(data: CommunityProfile, user=Depends(artist_catalog), db=Depends(connection)):
        if not db.scalar(text("SELECT true FROM artist_profiles WHERE user_id=:uid AND name<>''"), {"uid": user.id}):
            raise HTTPException(409, "artist_missing")
        db.execute(text("""
            INSERT INTO zrd_extensions.community_profiles(user_id,discoverable,skills,formats)
            VALUES(:uid,:discoverable,CAST(:skills AS jsonb),CAST(:formats AS jsonb))
            ON CONFLICT(user_id) DO UPDATE SET discoverable=excluded.discoverable,skills=excluded.skills,
                 formats=excluded.formats
        """), {"uid": user.id, "discoverable": data.discoverable, "skills": json.dumps(data.skills),
               "formats": json.dumps(data.formats)})
        return data

    @api.get("/community/follows")
    def follows(user=Depends(participant), db=Depends(connection)):
        rows = db.execute(text(f"""
            SELECT f.kind,f.subject,coalesce(a.name,p.title,f.subject) AS label
            FROM {FOLLOWS} f
            LEFT JOIN artist_profiles a ON f.kind='artist' AND f.subject=CAST(a.user_id AS text)
                AND {listeners.active_artist(db,'a.user_id')}
                AND NOT EXISTS(SELECT FROM zrd_extensions.community_profiles cp
                    WHERE cp.user_id=a.user_id AND NOT cp.discoverable)
            LEFT JOIN {POSTS} p ON f.kind='project' AND f.subject=CAST(p.id AS text) AND {VISIBLE}
            WHERE f.user_id=:uid AND (f.kind NOT IN ('artist','project') OR a.user_id IS NOT NULL OR p.id IS NOT NULL)
            ORDER BY f.kind,label,f.subject LIMIT 250
        """), {"uid": user.id}).mappings()
        return {"items": list(rows)}

    @api.put("/community/follows")
    def follow(body: Follow, user=Depends(participant), db=Depends(connection)):
        subject = body.subject.lower()
        audience = {"uid": user.id, "kind": body.kind, "subject": subject}
        if body.kind == "artist":
            try:
                target = UUID(subject)
            except ValueError:
                raise HTTPException(422, "invalid_body") from None
            audience["subject"] = str(target)
            if body.enabled:
                if (target == user.id or not db.scalar(text(f"""
                    SELECT true {PEOPLE} WHERE a.user_id=:id AND a.name<>'' AND coalesce(p.discoverable,true)
                        AND {listeners.active_artist(db,'a.user_id')}
                """), {"id": target})):
                    raise HTTPException(404, "not_found")
        elif body.kind == "listener":
            target = subscriptions.listener_target(db, user.id, subject, body.enabled)
            if target is None:
                return {"enabled": False}
            audience.update(kind="artist", subject=target)
        if body.enabled:
            acquire_writer(db, user.id)
            limit = community_limit(current(db).settings, "max_follows")
            if db.scalar(text(f"SELECT count(*) FROM {FOLLOWS} WHERE user_id=:uid AND kind<>'project'"), audience) >= limit:
                existing = db.scalar(text(
                    f"SELECT true FROM {FOLLOWS} WHERE user_id=:uid AND kind=:kind AND subject=:subject"
                ), audience)
                if not existing:
                    raise HTTPException(429, "slow_down")
            db.execute(text(f"""
                INSERT INTO {FOLLOWS}(user_id,kind,subject) VALUES(:uid,:kind,:subject)
                ON CONFLICT DO NOTHING
            """), audience)
        else:
            db.execute(text(f"DELETE FROM {FOLLOWS} WHERE user_id=:uid AND kind=:kind AND subject=:subject"), audience)
        return {"enabled": body.enabled}

    @api.get("/community/media")
    def find_media(kind: feed_media.Kind, q: Annotated[str,Query(max_length=120)] = "",
                   offset: Annotated[int,Query(ge=0,le=2**31-1)] = 0,
                   user=Depends(artist_catalog), db=Depends(connection)):
        rows=feed_media.cards(db,user.id,kind,query=q,offset=offset)
        return {"items":rows[:feed_media.PAGE],
                "next":offset+feed_media.PAGE if len(rows)>feed_media.PAGE else None}

    @api.get("/community/posts")
    def list_posts(kind: Kind | None = None, feed: Literal["all", "following", "saved", "mine"] = "all",
                   direction: Literal["seek","offer"] | None = None,
                   section: Literal["news", "official"] | None = None, topic: Topic | None = None,
                   q: Annotated[str,Query(max_length=120)] = "",
                   city: Annotated[str,Query(max_length=128)] = "",
                   role: Annotated[str,Query(max_length=160)] = "",
                   genre: Annotated[str,Query(max_length=160)] = "",
                   style: Annotated[str,Query(max_length=160)] = "",
                   category: Annotated[str,Query(max_length=160)] = "",
                   mode: WorkMode | None = None, terms: Terms = "",
                   state: Literal["open","closed"] | None = None,
                   post_id: UUID | None = None,
                   before: UUID | None = None, artist: UUID | None = None,
                   user=Depends(participant), db=Depends(connection)):
        params={"uid": user.id, "kind":kind, "section":section, "direction":direction,
                "feed":feed, "state":state,"mode":mode,"terms":terms, "topic":topic,
                "before":before, "artist":artist, "post_id":post_id, "limit":PAGE+1}
        predicates=[]
        for name,value,column in (
            ("q",q,"concat_ws(' ',p.title,p.body,p.place,person.name,person.username,info.attrs::text)"),
            ("city",city,"p.place"), ("role",role,"info.attrs->>'role'"),
            ("category",category,"info.attrs->>'category'"),
            ("genre",genre,"concat_ws(' ',info.attrs->>'genres',info.attrs->>'tags')"),
            ("style",style,"concat_ws(' ',info.attrs->>'styles',info.attrs->>'tags')"),
        ):
            if value.strip():
                predicates.append(f" AND strpos({listeners.lower_ru(column)},:{name})>0")
                params[name]=value.strip().lower()
        rows = db.execute(text(f"""
            WITH people AS ({listeners._visible(db,for_authors=True)})
            SELECT p.id,person.id AS author_id,person.kind AS author_kind,p.kind,p.title,p.body,p.links,
                COALESCE(p.project_art_id,p.image_id) AS image_id,p.place,p.work_mode,
                p.compensation,p.state,p.visibility,p.created_at,coalesce(person.name,'Участник RADIO ZRD') AS name,
                p.author_id=:uid AS mine, s.user_id IS NOT NULL AS saved,
                coalesce(last.edition,0) AS edition,info.attrs,info.topic,info.terms,
                coalesce(last.snapshot->'attachments','{{}}'::jsonb) AS attachments,
                coalesce(reopen.published_at,p.created_at) AS published_at,
                person.username,person.avatar,person.photo_url,
                CASE WHEN person.id IS NOT NULL THEN (
                    SELECT sum(points) FROM zrd_extensions.effective_reputation r
                    WHERE r.beneficiary_id=p.author_id) END AS reputation,
                (SELECT count(*) FROM zrd_extensions.community_responses r
                 WHERE r.post_id=p.id AND r.state<>'withdrawn') AS responses
            FROM {POSTS} p
            LEFT JOIN people person ON person.author_id=p.author_id
            LEFT JOIN LATERAL (
                SELECT e.edition,e.snapshot FROM zrd_extensions.post_editions e
                WHERE e.post_id=p.id ORDER BY e.edition DESC LIMIT 1
            ) last ON true
            LEFT JOIN LATERAL (
                SELECT max(published_at) AS published_at FROM zrd_extensions.post_reopens WHERE post_id=p.id
            ) reopen ON true
            LEFT JOIN zrd_extensions.artist_details d ON d.user_id=p.author_id
            LEFT JOIN users u ON u.id=p.author_id
            LEFT JOIN cities c ON c.id=u.city_id AND c.active
            LEFT JOIN {SAVED} s ON s.user_id=:uid AND s.post_id=p.id
            CROSS JOIN LATERAL (
                SELECT last.snapshot->'attrs' AS attrs,
                  CASE WHEN p.kind<>'collaboration' THEN coalesce(last.snapshot->>'topic',
                      CASE WHEN u.role IN ('owner','admin') THEN 'official' ELSE p.kind END) END AS topic,
                  coalesce(nullif(last.snapshot->'attrs'->>'terms',''),
                      CASE p.compensation WHEN 'barter' THEN 'Бартер' WHEN 'paid' THEN 'Платно'
                        WHEN 'creative' THEN 'Совместное творчество' WHEN 'arranged' THEN 'По договорённости' END) AS terms
            ) info
            WHERE {VISIBLE} AND (CAST(:direction AS text) IS NULL OR
                (p.kind='collaboration' AND coalesce(info.attrs->>'direction','seek')=:direction))
              AND (CAST(:section AS text) IS NULL OR (p.kind <> 'collaboration'
                  AND (:section <> 'official' OR info.topic='official')))
              AND (CAST(:topic AS text) IS NULL OR info.topic=:topic)
              AND (CAST(:post_id AS uuid) IS NULL OR p.id=:post_id)
              AND (CAST(:kind AS text) IS NULL OR p.kind=:kind)
              AND (CAST(:state AS text) IS NULL OR p.state=:state)
              AND (CAST(:mode AS text) IS NULL OR p.work_mode=:mode OR p.work_mode='either')
              AND (:terms='' OR info.terms=:terms) {"".join(predicates)}
              AND (CAST(:artist AS uuid) IS NULL OR (p.author_id=:artist AND
                   (p.author_id=:uid OR person.kind='artist')))
              AND CASE :feed
                WHEN 'mine' THEN p.author_id=:uid
                WHEN 'saved' THEN s.user_id IS NOT NULL
                WHEN 'following' THEN EXISTS (SELECT FROM {FOLLOWS} f WHERE f.user_id=:uid AND ({POST_FOLLOW_MATCH}))
                ELSE true END
              AND (CAST(:before AS uuid) IS NULL OR (coalesce(reopen.published_at,p.created_at),p.id) < (
                  SELECT coalesce((SELECT max(published_at) FROM zrd_extensions.post_reopens WHERE post_id=p.id),
                                  p.created_at),p.id FROM {POSTS} p WHERE p.id=:before AND {VISIBLE}))
            ORDER BY published_at DESC,p.id DESC LIMIT :limit
        """),params).mappings().all()
        return {"items":feed_media.decorate(db,user.id,rows[:PAGE]), "next":rows[PAGE-1].id if len(rows)>PAGE else None}

    @api.post("/community/posts")
    def submit_post(body: Publication, user=Depends(participant), db=Depends(connection)):
        acquire_writer(db, user.id)
        values = body.model_dump(exclude={"rights_image","attrs","attachments","topic"})
        edition = snapshot(body)
        values["author_id"] = user.id
        previous = db.execute(text(f"""
            SELECT * FROM {POSTS} WHERE author_id=:author_id AND request_id=:request_id
        """), values).mappings().first()
        if previous:
            initial=db.scalar(text("""
                SELECT snapshot FROM zrd_extensions.post_editions WHERE post_id=:id AND edition=1
            """),{"id":previous.id})
            if initial and any(initial.get(key)!=edition.get(key) for key in ("topic","attrs","attachments")):
                raise HTTPException(409,"request_conflict")
            stored = {**previous, "image_id": previous.project_art_id or previous.image_id}
            if any(stored[name] != value for name, value in values.items()):
                raise HTTPException(409, "request_conflict")
            return {"id": previous.id}
        authorize_post(db,user,body)
        quota(db, POSTS, "author_id", user.id, "daily_posts")
        values["image_id"], values["project_art_id"] = image_link(db, user.id, body.kind, body.image_id)
        values["rights_image"] = bool(body.image_id)
        values["links"] = json.dumps(body.links)
        post_id = db.scalar(text(f"""
            INSERT INTO {POSTS}(author_id,request_id,kind,title,body,links,image_id,project_art_id,image_rights_at,
                                place,work_mode,compensation,visibility)
            VALUES(:author_id,:request_id,:kind,:title,:body,CAST(:links AS jsonb),:image_id,:project_art_id,
                   CASE WHEN :rights_image THEN clock_timestamp() END,:place,:work_mode,:compensation,:visibility)
            RETURNING id
        """), values)
        revision(db,post_id,user.id,1,edition)
        return {"id": post_id}

    @api.put("/community/posts/{post_id}/edition")
    def modify(post_id:UUID,body:EditPost,request:Request,user=Depends(participant),db=Depends(connection)):
        acquire_writer(db,user.id)
        post=publication(db,post_id,user,lock=True)
        if post.author_id!=user.id:
            raise HTTPException(403,"forbidden")
        last=last_edition(db,post)
        if body.edition!=(last.edition if last else 0):
            raise HTTPException(409,"stale_revision")
        previous=current_snapshot(post,last)
        updates=body.model_dump(exclude={"edition","rights_image"},exclude_unset=True)
        # Legacy text-only editors preserve the existing image, links and consent.
        rights=body.rights_image or ("image_id" not in updates and bool(post.image_rights_at))
        try:
            next_post=Publication.model_validate({**previous,**updates,"request_id":post.request_id,
                                                  "rights_image":rights})
        except ValidationError:
            raise HTTPException(422,"invalid_body") from None
        if (post.kind=="collaboration") != (next_post.kind=="collaboration"):
            raise HTTPException(422,"invalid_body")
        authorize_post(db,user,next_post)
        data=snapshot(next_post)
        legacy,project=image_link(db,user.id,next_post.kind,data["image_id"])
        n=advance_edition(db,post,last,user.id,data)
        db.execute(text(f"""
            UPDATE {POSTS} SET kind=:kind,title=:title,body=:body,links=CAST(:links AS jsonb),place=:place,
                work_mode=:work_mode,compensation=:compensation,visibility=:visibility,
                image_id=:legacy,project_art_id=:project,
                image_rights_at=CASE WHEN :same THEN image_rights_at WHEN :rights THEN clock_timestamp() END
            WHERE id=:id
        """),{**data,"links":json.dumps(data["links"]),"id":post_id,"legacy":legacy,"project":project,
              "same":data["image_id"]==previous["image_id"],"rights":bool(data["image_id"])})
        audit(db,request,user,"community.edition",post_id,{"revision":n})
        return {"edition":n}

    @api.patch("/community/posts/{post_id}")
    def change_post(post_id: UUID, body: ChangePublication, user=Depends(participant), db=Depends(connection)):
        acquire_writer(db,user.id)
        post = publication(db, post_id, user, lock=True)
        if post.author_id != user.id and (
            body.state != "hidden" or body.visibility or not allowed(user.role, "projects")
        ):
            raise HTTPException(403, "forbidden")
        if post.kind!="collaboration" and (body.state=="open" or body.visibility=="members"):
            profession.require_profile(db,user.id)
        state = body.state or post.state
        visibility = body.visibility or post.visibility
        if post.state=="closed" and state=="open" and post.kind=="collaboration":
            quota(db,POSTS,"author_id",user.id,"daily_posts")
            db.execute(text("""
                INSERT INTO zrd_extensions.post_reopens(post_id,author_id) VALUES(:id,:uid)
            """),{"uid":user.id,"id":post.id})
        if visibility!=post.visibility:
            advance_edition(db,post,last_edition(db,post),user.id,{"visibility":visibility})
        db.execute(text(f"UPDATE {POSTS} SET state=:state,visibility=:visibility WHERE id=:id"),
                   {"state": state, "visibility": visibility, "id": post.id})
        return {"state": state, "visibility": visibility}

    @api.put("/community/posts/{post_id}/saved")
    def save_post(post_id: UUID, body: Toggle, user=Depends(participant), db=Depends(connection)):
        params = {"uid": user.id, "id": post_id}
        if body.enabled:
            publication(db, post_id, user)
            db.execute(text(f"INSERT INTO {SAVED} VALUES(:uid,:id) ON CONFLICT DO NOTHING"), params)
        else:
            db.execute(text(f"DELETE FROM {SAVED} WHERE user_id=:uid AND post_id=:id"), params)
        return body

    def image_reference(db, post_id, user):
        return db.execute(text(f"""
            SELECT {MEDIA_SELECT}
            FROM {POSTS} p JOIN LATERAL (
                SELECT {MEDIA_COLUMNS},state FROM {PROJECT_IMAGES} n
                    WHERE n.id=p.project_art_id AND n.owner_id=p.author_id
                UNION ALL
                SELECT {MEDIA_COLUMNS},state FROM zrd_extensions.artwork x
                    WHERE x.id=p.image_id AND x.owner_id=p.author_id AND x.kind='cover'
            ) a ON a.state='ready'
            WHERE p.id=:id AND {VISIBLE} AND {LIVE_SESSION}
        """), {"id": post_id, "uid": user.id, "token": user.digest}).first()

    def preview_reference(db, image_id, user):
        return db.execute(text(f"""
            SELECT {MEDIA_SELECT}
            FROM (
                SELECT {MEDIA_COLUMNS},state FROM {PROJECT_IMAGES} WHERE id=:id AND owner_id=:uid
                UNION ALL
                SELECT {MEDIA_COLUMNS},state FROM zrd_extensions.artwork WHERE id=:id AND owner_id=:uid AND kind='cover'
            ) a WHERE a.state='ready' AND {LIVE_SESSION}
        """), {"id":image_id, "uid":user.id, "token":user.digest}).first()

    def read_image(db, reference, target, request, user, large):
        row = reference(db, target, user)
        if row is None:
            raise HTTPException(404, "not_found")
        policy = image_policy(current(db).settings, row.kind)
        engine = db.engine
        db.commit()
        data = request.app.state.studio_artwork.read(MediaRef(*row[1:]), kind=row.kind, large=large, policy=policy)
        with engine.connect() as verify:
            if reference(verify, target, user) != row:
                raise HTTPException(404, "not_found")
        return {"webp": b64encode(data).decode("ascii")}

    @api.get("/community/posts/{post_id}/image")
    def post_image(post_id: UUID, request: Request, large: bool = False,
                   user=Depends(participant), db=Depends(connection)):
        return read_image(db, image_reference, post_id, request, user, large)

    @api.get("/community/images/{image_id}")
    def preview_image(image_id: UUID, request: Request, large: bool = False,
                      user=Depends(participant), db=Depends(connection)):
        return read_image(db, preview_reference, image_id, request, user, large)

    @api.put("/community/posts/{post_id}/image")
    def replace_image(post_id: UUID, body: PublicationImage, request: Request,
                      user=Depends(participant), db=Depends(connection)):
        post = publication(db, post_id, user, lock=True)
        if post.author_id != user.id:
            raise HTTPException(403, "forbidden")
        if body.image_id and not body.rights_image:
            raise HTTPException(422, "invalid_cover")
        if body.image_id != (post.project_art_id or post.image_id):
            if post.kind!="collaboration":
                profession.require_profile(db,user.id)
            legacy, project = image_link(db, user.id, post.kind, body.image_id)
            advance_edition(db,post,last_edition(db,post),user.id,{"image_id":body.image_id})
            db.execute(text(f"""
                UPDATE {POSTS} SET image_id=:legacy,project_art_id=:project,
                  image_rights_at=CASE WHEN :rights_image THEN clock_timestamp() END WHERE id=:id
            """), {"id":post_id, "legacy":legacy, "project":project, "rights_image":bool(body.image_id)})
            audit(db, request, user, "community.image", post_id, {"attached":bool(body.image_id)})
        return {"image_id": body.image_id}

    @api.get("/community/posts/{post_id}/comments")
    def comments(post_id: UUID, before: UUID | None = None, user=Depends(participant), db=Depends(connection)):
        post = publication(db, post_id, user)
        rows = db.execute(text(f"""
            WITH people AS ({listeners._visible(db,for_authors=True)})
            SELECT c.id,c.body,c.created_at,a.id AS author_id,a.kind AS author_kind,
                coalesce(a.name,'Участник RADIO ZRD') AS name,c.author_id=:uid AS mine
            FROM {COMMENTS} c LEFT JOIN people a ON a.author_id=c.author_id
            WHERE c.post_id=:id AND NOT c.hidden AND (CAST(:before AS uuid) IS NULL OR
              (c.created_at,c.id)<(SELECT created_at,id FROM {COMMENTS} WHERE post_id=:id AND id=:before AND NOT hidden))
            ORDER BY c.created_at DESC,c.id DESC LIMIT :limit
        """), {"id": post.id, "uid": user.id, "before": before, "limit": PAGE + 1}).mappings().all()
        return {"items": rows[:PAGE], "next": rows[PAGE - 1].id if len(rows) > PAGE else None}

    @api.post("/community/posts/{post_id}/comments")
    def comment(post_id: UUID, body: Comment, user=Depends(participant), db=Depends(connection)):
        acquire_writer(db, user.id)
        open_publication(db, post_id, user)
        params = {**body.model_dump(), "uid": user.id, "id": post_id}
        previous = db.execute(text(f"""
            SELECT id,body FROM {COMMENTS} WHERE post_id=:id AND author_id=:uid AND request_id=:request_id
        """), params).first()
        if previous:
            if previous.body != body.body:
                raise HTTPException(409, "request_conflict")
            return {"id": previous.id}
        quota(db, COMMENTS, "author_id", user.id, "daily_comments")
        comment_id = db.scalar(text(f"""
            INSERT INTO {COMMENTS}(post_id,author_id,request_id,body) VALUES(:id,:uid,:request_id,:body) RETURNING id
        """), params)
        return {"id": comment_id}

    @api.delete("/community/posts/{post_id}/comments/{comment_id}")
    def hide_comment(post_id: UUID, comment_id: UUID, user=Depends(participant), db=Depends(connection)):
        publication(db, post_id, user)
        if not db.scalar(text(f"""
            UPDATE {COMMENTS} SET hidden=true WHERE post_id=:id AND id=:comment
              AND (author_id=:uid OR :moderates) RETURNING true
        """), {"id": post_id, "comment": comment_id, "uid": user.id, "moderates": allowed(user.role, "comments")}):
            raise HTTPException(404, "not_found")
        return {"hidden": True}

    @api.get("/community/posts/{post_id}/responses")
    def responses(post_id: UUID, user=Depends(participant), db=Depends(connection)):
        post = publication(db, post_id, user)
        if post.kind != "collaboration":
            raise HTTPException(404, "not_found")
        return response_rows(db, post, user, RESPONSES, "applicant_id", "r.state")

    @api.post("/community/posts/{post_id}/responses")
    def respond(post_id: UUID, body: Message, user=Depends(participant), db=Depends(connection)):
        acquire_writer(db, user.id)
        post = open_publication(db, post_id, user, "collaboration")
        if post.author_id == user.id or post.visibility != "members":
            raise HTTPException(403, "forbidden")
        params = {"id": post_id, "uid": user.id, "body": body.body}
        previous = db.execute(text(f"SELECT body,state FROM {RESPONSES} WHERE post_id=:id AND applicant_id=:uid"),
                              params).first()
        if previous:
            if previous.body != body.body:
                raise HTTPException(409, "request_conflict")
            return {"state": previous.state}
        quota(db, RESPONSES, "applicant_id", user.id, "daily_responses")
        db.execute(text(f"INSERT INTO {RESPONSES}(post_id,applicant_id,body) VALUES(:id,:uid,:body)"), params)
        return {"state": "pending"}

    @api.patch("/community/posts/{post_id}/responses/{applicant}")
    def decide(post_id: UUID, applicant: UUID, body: ResponseChange, user=Depends(participant), db=Depends(connection)):
        post = publication(db, post_id, user, lock=True)
        if post.kind != "collaboration" or (user.id != post.author_id and user.id != applicant):
            raise HTTPException(404, "not_found")
        params = {"id": post_id, "applicant": applicant, "state": body.state}
        old = db.scalar(text(f"SELECT state FROM {RESPONSES} WHERE post_id=:id AND applicant_id=:applicant"), params)
        if old is None:
            raise HTTPException(404, "not_found")
        transitions = {"pending": {"accepted", "declined"}, "accepted": {"completed"}} if user.id == post.author_id else {
            "pending": {"withdrawn"}, "accepted": {"withdrawn"}
        }
        permitted = {"accepted", "declined", "completed"} if user.id == post.author_id else {"withdrawn"}
        if body.state not in permitted:
            raise HTTPException(403, "forbidden")
        from . import projects
        bilateral = projects.installed(db)
        if bilateral and old == "accepted" and body.state != old:
            raise HTTPException(409, "project_confirmation_required")
        if body.state != old:
            if body.state not in transitions.get(old, set()):
                raise HTTPException(409, "invalid_status")
            db.execute(text(f"UPDATE {RESPONSES} SET state=:state WHERE post_id=:id AND applicant_id=:applicant"), params)
        if bilateral and body.state == "accepted":
            projects.accepted(db, post, applicant)
        return {"state": body.state}
