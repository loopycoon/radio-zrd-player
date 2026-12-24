"""Public-safe profiles for people who have never created an artist page."""

import json
from typing import Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, StrictBool, field_validator
from sqlalchemy import text

from .auth import telegram_photo
from .music import external, public_label
from .studio import audit, require_art


class Link(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    label: str = Field(min_length=1, max_length=80, pattern=r"^[^\x00-\x1f\x7f]+$")
    url: str = Field(max_length=512)

    _label = field_validator("label")(public_label)
    _url = field_validator("url")(external)


class Interests(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    bio: str = Field("", max_length=900, pattern=r"^[^\x00-\x1f\x7f]*$")
    music: str = Field("",max_length=450, pattern=r"^[^\x00-\x1f\x7f]*$")
    genres: str = Field("",max_length=320, pattern=r"^[^\x00-\x1f\x7f]*$")
    styles: str = Field("",max_length=320, pattern=r"^[^\x00-\x1f\x7f]*$")
    visible: StrictBool = False

    _labels = field_validator("bio","music","genres","styles")(public_label)


class Preferences(BaseModel):
    interests: Interests = Field(default_factory=Interests)
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    display_name: str = Field("", max_length=160, pattern=r"^[^\x00-\x1f\x7f]*$")
    avatar: UUID | None = None
    discoverable: StrictBool = True
    public_name: StrictBool = False
    public_username: StrictBool = False
    public_photo: StrictBool = False
    public_city: StrictBool = False
    public_links: StrictBool = False
    availability: Literal["unset","open","paid","exchange","joint","busy","closed"] = "unset"
    links: list[Link] = Field(default_factory=list, max_length=12)

    _display_name = field_validator("display_name")(public_label)


def installed(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.listener_profiles') IS NOT NULL"))


def has_pages(db):
    return db.scalar(text("SELECT to_regclass('zrd_extensions.artist_pages') IS NOT NULL"))


def active_artist(db, key):
    # Old artists predate artist_pages. Do not resurrect the credit retained on a hidden track.
    if not has_pages(db):
        return "true"
    return f"NOT EXISTS(SELECT FROM zrd_extensions.artist_pages ap WHERE ap.user_id={key} AND ap.hidden)"


def avatar_predicate(db):
    """Used by the existing image endpoint, including requests for an old image by ID."""
    if not installed(db):
        return "false"
    return f"""EXISTS(
        SELECT FROM zrd_extensions.listener_profiles lp
        LEFT JOIN zrd_extensions.community_profiles cp ON cp.user_id=lp.user_id
        WHERE lp.user_id=a.owner_id AND lp.avatar=a.id AND a.kind='avatar'
            AND lp.public_photo AND coalesce(cp.discoverable,true)
            AND NOT EXISTS(SELECT FROM artist_profiles x
                WHERE x.user_id=lp.user_id AND x.name<>'' AND {active_artist(db,'x.user_id')})
    )"""


def public_identity(db, uid):
    """Only explicitly shared contacts may accompany the public performer name."""
    if not installed(db):
        return {"username": None, "photo_url": None}
    username = db.scalar(text("""
        SELECT d.username FROM zrd_extensions.listener_profiles l
        JOIN zrd_extensions.account_directory d ON d.user_id=l.user_id
        LEFT JOIN zrd_extensions.community_profiles p ON p.user_id=l.user_id
        WHERE l.user_id=:uid AND l.public_username AND coalesce(p.discoverable,true)
    """), {"uid": uid})
    return {"username": username, "photo_url": None}


def _own(db, uid):
    if not installed(db):
        raise HTTPException(503, "community_unavailable")
    row = db.execute(text("""
        SELECT d.first_name,d.last_name,d.username,
            CASE WHEN d.photo_captured_at=d.captured_at THEN d.photo_url END AS photo_url,
            c.canonical_name AS city,coalesce(p.discoverable,true) AS discoverable,
            l.display_name,l.avatar,l.public_name,l.public_username,l.public_photo,l.public_city,
            l.public_links,l.links,to_jsonb(l)->>'availability' AS availability,to_jsonb(l)->'interests' AS interests
        FROM users u LEFT JOIN cities c ON c.id=u.city_id AND c.active
        LEFT JOIN zrd_extensions.account_directory d ON d.user_id=u.id
        LEFT JOIN zrd_extensions.community_profiles p ON p.user_id=u.id
        LEFT JOIN zrd_extensions.listener_profiles l ON l.user_id=u.id
        WHERE u.id=:uid
    """), {"uid": uid}).mappings().one()
    choices = Preferences(**{k: row[k] for k in Preferences.model_fields if row[k] is not None})
    identity = {k: row[k] for k in ("first_name", "last_name", "username")}
    identity["photo_url"] = telegram_photo(row.photo_url)
    name = choices.display_name or " ".join(filter(None, (row.first_name, row.last_name)))
    return {**choices.model_dump(), "name": name or "Слушатель", "telegram": identity, "city": row.city}


def lower_ru(value):
    # PostgreSQL with the C locale only lowercases ASCII.
    return f"""lower(translate({value},
        'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ',
        'абвгдеёжзийклмнопрстуфхцчшщъыьэюя'))"""


def current_label(column):
    # The expressions come from static SQL in the API. Filter before counting/paging.
    from .profession import RETIRED
    return f"({lower_ru(column)} !~ '{RETIRED.pattern}')"


def active_labels(column):
    return f"""coalesce((
        SELECT jsonb_agg(label ORDER BY pos)
        FROM jsonb_array_elements_text({column}) WITH ORDINALITY AS item(label,pos)
        WHERE {current_label("item.label")}
    ),'[]'::jsonb)"""


def _match(column, key):
    return f"""(:{key}='' OR EXISTS(
        SELECT FROM jsonb_array_elements_text({column}) entry(label)
        WHERE {lower_ru('entry.label')}=:{key}))"""


def _visible(db, *, for_authors=False):
    """The projection is the sole source for public filters, totals, and result pages.

    Listener handles work on historical accounts without writing to the core schema.
    Published artists keep the existing music route and follow key.
    """
    pages = has_pages(db)
    join = "LEFT JOIN zrd_extensions.artist_pages ap ON ap.user_id=u.id" if pages else ""
    published = "ap.published" if pages else "'{}'::jsonb"
    availability = f"""CASE WHEN a.user_id IS NULL THEN coalesce(to_jsonb(l)->>'availability','unset')
        ELSE coalesce(nullif({published}->>'availability',''),
             CASE WHEN {published}->>'collaboration'='true' THEN 'open' ELSE 'unset' END) END"""
    active = "AND NOT coalesce(ap.hidden,false)" if pages else ""
    return f"""
        SELECT u.id=:uid AS mine,
            {'u.id AS author_id,' if for_authors else ''}
            CASE WHEN a.user_id IS NULL THEN 'listener' ELSE 'artist' END AS kind,
            coalesce(a.user_id::text,encode(sha256(uuid_send(u.id)),'hex')) AS id,
            coalesce(a.name,nullif(l.display_name,''),
                CASE WHEN l.public_name THEN nullif(concat_ws(' ',d.first_name,d.last_name),'') END,
                'Слушатель') AS name,
            CASE WHEN l.public_username THEN d.username END AS username,
            CASE WHEN a.user_id IS NOT NULL THEN ad.avatar WHEN l.public_photo THEN l.avatar END AS avatar,
            CASE WHEN a.user_id IS NULL AND l.public_photo AND l.avatar IS NULL
                AND d.photo_captured_at=d.captured_at THEN d.photo_url END AS photo_url,
            CASE WHEN (CASE WHEN a.user_id IS NULL THEN l.public_city
                            ELSE ad.info->>'public_city'='true' END) THEN c.canonical_name END AS city,
            CASE WHEN a.user_id IS NULL AND l.public_links THEN l.links ELSE '[]'::jsonb END AS links,
            CASE WHEN a.user_id IS NULL AND to_jsonb(l)->'interests'->>'visible'='true'
                 THEN to_jsonb(l)->'interests' END AS interests,
            coalesce(ad.info->'genres','[]'::jsonb) AS genres,
            coalesce(ad.info->'styles','[]'::jsonb) AS styles,
            CASE WHEN a.user_id IS NOT NULL THEN coalesce({published}->'subgenres','[]'::jsonb)
                ELSE '[]'::jsonb END AS subgenres,
            CASE WHEN a.user_id IS NOT NULL THEN {active_labels(published+"->'specialties'")}
                ELSE '[]'::jsonb END AS specialties,
            CASE WHEN a.user_id IS NOT NULL THEN {published} - 'links' - 'city' END AS details,
            CASE WHEN a.user_id IS NOT NULL THEN {active_labels("p.skills")}
                ELSE '[]'::jsonb END AS skills,
            CASE WHEN a.user_id IS NOT NULL THEN coalesce(p.formats,'[]'::jsonb)
                ELSE '[]'::jsonb END AS formats,
            {availability} AS availability,
            ({availability}) IN ('open','paid','exchange','joint') AS collaboration
        FROM users u
        {join}
        LEFT JOIN artist_profiles a ON a.user_id=u.id AND a.name<>'' {active}
        LEFT JOIN zrd_extensions.artist_details ad ON ad.user_id=a.user_id
        LEFT JOIN zrd_extensions.account_directory d ON d.user_id=u.id
        LEFT JOIN zrd_extensions.listener_profiles l ON l.user_id=u.id
        LEFT JOIN zrd_extensions.community_profiles p ON p.user_id=u.id
        LEFT JOIN cities c ON c.id=u.city_id AND c.active
        WHERE u.city_id IS NOT NULL AND coalesce(p.discoverable,true)
    """


def _artist_tracks(db, viewer, items):
    """Load one authorised music projection for the page, without streaming any MP3."""
    from . import artist_order, library
    from .publication_read import published

    artists = {p["id"]: p for p in items if p["kind"] == "artist"}
    if not artists or not artist_order.installed(db):
        return
    for person in artists.values():
        person.update(tracks=[], track_count=0)
    # Apply availability *after* selecting the last approved version. A revocation
    # must not silently restore an older preview. Order is the artist's first three
    # demos, then newest playable recordings if some of the picks have disappeared.
    source = library.latest(artists=True)
    rows = db.execute(published(db, f"""
        WITH available AS ({source}), catalogue AS (
            {library.media("v.approved_at,")}
        ), ranked AS (
            SELECT m.artist_id,m.track_id,m.track_version_id,m.title,m.cover,m.used_ai,
                count(*) OVER (PARTITION BY m.artist_id) AS total,
                row_number() OVER (PARTITION BY m.artist_id ORDER BY
                    array_position(s.items[1:3],m.track_id) NULLS LAST,
                    m.approved_at DESC,m.track_id DESC) AS position
            FROM catalogue m LEFT JOIN zrd_extensions.artist_sequences s
                ON s.artist_id=m.artist_id AND s.category='demos'
            WHERE m.visible AND m.audio_url IS NOT NULL
        )
        SELECT * FROM ranked WHERE position<=3 ORDER BY artist_id,position
    """), {"uid": viewer, "artists": list(artists)}).mappings()
    for row in rows:
        person = artists[str(row.artist_id)]
        person["track_count"] = row.total
        person["tracks"].append({key: row[key] for key in
                                 ("track_id", "track_version_id", "title", "cover", "used_ai")})


def _public_activity(db, viewer, handle):
    """Only aggregates of member-visible records. No login, listening or follow history."""
    return db.execute(text(f"""
        WITH visible AS ({_visible(db, for_authors=True)}),
        profile AS (SELECT author_id AS person FROM visible WHERE kind='listener' AND id=:handle),
        posts AS (
            SELECT id,author_id FROM zrd_extensions.community_posts
            WHERE visibility='members' AND state<>'hidden' AND kind<>'boost'
        )
        SELECT (SELECT coalesce(sum(points),0) FROM zrd_extensions.effective_reputation
                WHERE beneficiary_id=person) AS reputation,
            (SELECT count(*) FROM posts WHERE author_id=person) AS posts,
            (SELECT count(*) FROM zrd_extensions.community_comments c JOIN posts p ON p.id=c.post_id
                WHERE c.author_id=person AND NOT c.hidden) AS comments,
            (SELECT count(*) FROM zrd_extensions.community_follows f JOIN visible v ON v.author_id=f.user_id
                WHERE f.subject=person::text AND f.kind='artist') AS followers,
            (SELECT count(*) FROM zrd_extensions.community_follows f JOIN visible v ON v.author_id::text=f.subject
                WHERE f.user_id=person AND f.kind='artist') AS subscriptions
        FROM profile
    """), {"uid": viewer, "handle": handle}).mappings().first()


def people(db, viewer, params, limit, *, handle=None):
    args = {k: value.lower() if isinstance(value, str) else value for k, value in params.items()}
    from . import profession, projects
    completed = bool(params.get("completed"))
    rating = bool(params.get("specialist_score"))
    scope = ""
    if completed:
        if not projects.installed(db):
            return {"items": [], "next": None, "total": 0}
        scope = f"""AND id IN (SELECT handle FROM ({projects.public_history_rows(db)}) jobs
                               GROUP BY handle HAVING count(*) >= :completed)"""
    if rating:
        from . import specialists
        weights = specialists.current(db)
        if not weights or not (weights["work_weight"] or weights["partner_weight"]):
            return {"items": [], "next": None, "total": 0}
        args.update(weights,since=None,as_of=db.scalar(text("SELECT statement_timestamp()")))
        scope += f""" AND id IN (SELECT id FROM ({specialists.projection(db)}) scores
            WHERE kind='artist' AND works>0 AND works*:work_weight+partners*:partner_weight>=:specialist_score)"""
    terms = [v.strip() for v in params.get("profession","").split(",") if v.strip()]
    args.update(professions=profession.expand(db,terms),has_roles=bool(terms))
    args.update(uid=viewer, handle=handle, limit=limit, city_id=params.get("city_id"),
                username_only=params["q"].startswith("@"), q=args["q"].removeprefix("@"))
    rows = db.execute(text(f"""
        WITH visible AS ({_visible(db,for_authors=True)}), filtered AS (
            SELECT * FROM visible
            WHERE (:kind='all' OR kind=:kind OR
              (:kind='specialist' AND kind='artist' AND jsonb_array_length(specialties)>0))
              AND (NOT :has_roles OR EXISTS(
                SELECT FROM jsonb_array_elements_text(specialties) as specialty(v),
                     unnest(CAST(:professions AS text[])) as term(name)
                WHERE strpos(replace({lower_ru('specialty.v')},'ё','е'),term.name)>0))
              AND (:country='' OR {lower_ru("details->>'country'")}=:country)
              AND (:instrument='' OR strpos({lower_ru("details->>'instruments'")},:instrument)>0)
              AND (:daw='' OR strpos({lower_ru("details->>'software'")},:daw)>0)
              AND (:service='' OR strpos({lower_ru("details->>'offering'")},:service)>0)
              AND (:terms='' OR EXISTS (SELECT FROM jsonb_array_elements_text(details->'conditions') term(v)
                   WHERE {lower_ru("term.v")}=:terms))
              AND (:years=0 OR extract(year from current_date)-(details->>'started_year')::int>=:years)
              {scope}
              AND (CAST(:low AS int) IS NULL OR ((details->'conditions') ? 'Платно'
                     AND (details->>'budget_max')::int>=:low))
              AND (CAST(:high AS int) IS NULL OR ((details->'conditions') ? 'Платно'
                     AND (details->>'budget_min')::int<=:high))
              AND (CAST(:handle AS text) IS NULL OR id=:handle)
              AND CASE WHEN :username_only THEN :q<>'' AND strpos(lower(username),:q)>0
                       ELSE :q='' OR strpos({lower_ru('name')},:q)>0 OR strpos(lower(username),:q)>0 END
              AND (:city='' OR {lower_ru('city')}=:city)
              AND (CAST(:city_id AS uuid) IS NULL OR
                   (city IS NOT NULL AND author_id IN (SELECT id FROM users WHERE city_id=:city_id)))
              AND {_match('genres','genre')}
              AND {_match('styles || subgenres','style')}
              AND {_match('skills || specialties','skill')}
              AND (CAST(:work_mode AS text) IS NULL OR jsonb_exists(formats,:work_mode) OR jsonb_exists(formats,'either'))
              AND (CAST(:collaboration AS boolean) IS NULL OR collaboration=:collaboration)
        ), page AS (
            SELECT * FROM filtered ORDER BY {lower_ru('name')},id LIMIT :limit OFFSET :offset
        )
        SELECT page.id,kind,name,mine,username,avatar,photo_url,city,genres,styles,skills,formats,interests,
               subgenres,specialties,collaboration,availability,links,total,details->>'country' AS country,
               details->>'offering' AS offering, details->'conditions' AS conditions,
               EXISTS(SELECT FROM zrd_extensions.community_follows f
                  WHERE f.user_id=:uid AND f.kind='artist' AND f.subject=page.author_id::text) AS following
        FROM (SELECT count(*) AS total FROM filtered) tally LEFT JOIN page ON true
        ORDER BY {lower_ru('name')},page.id
    """), args).mappings().all()
    total = rows[0].total
    items = []
    for row in rows:
        if row.id is None:
            continue
        item = dict(row)
        item.pop("total")
        item["photo_url"] = telegram_photo(item["photo_url"])
        if handle is None or not item["interests"]:
            item.pop("interests")
        if handle is None:
            item.pop("links")
        items.append(item)
    if handle is None:
        _artist_tracks(db, viewer, items)
    index = params["offset"] + len(items)
    return {"items": items, "total": total, "next": index if index < total else None}


def attach(api, connection, participant):
    @api.get("/community/listener")
    def own(user=Depends(participant), db=Depends(connection)):
        return _own(db, user.id)

    @api.put("/community/listener")
    def update(body: Preferences, request: Request, user=Depends(participant), db=Depends(connection)):
        from .community import acquire_writer
        acquire_writer(db, user.id)
        previous = _own(db, user.id)
        params = {k: previous[k] for k in Preferences.model_fields}
        params.update(body.model_dump(exclude_unset=True))
        require_art(db, user.id, params["avatar"], "avatar")
        db.execute(text("""
            INSERT INTO zrd_extensions.listener_profiles AS l
                (user_id,display_name,avatar,public_name,public_username,public_photo,public_city,public_links,links)
            VALUES(:uid,:display_name,:avatar,:public_name,:public_username,:public_photo,:public_city,
                   :public_links,CAST(:links AS jsonb))
            ON CONFLICT(user_id) DO UPDATE SET display_name=excluded.display_name,avatar=excluded.avatar,
                public_name=excluded.public_name,public_username=excluded.public_username,
                public_photo=excluded.public_photo,public_city=excluded.public_city,
                public_links=excluded.public_links,links=excluded.links
        """), {**params, "links": json.dumps(params["links"]), "uid": user.id})
        if "interests" in body.model_fields_set:
            if not db.scalar(text("""SELECT EXISTS (SELECT FROM information_schema.columns
                WHERE table_schema='zrd_extensions' AND table_name='listener_profiles' AND column_name='interests')""")):
                raise HTTPException(503,"community_unavailable")
            db.execute(text("""UPDATE zrd_extensions.listener_profiles SET interests=CAST(:prefs AS jsonb)
                            WHERE user_id=:uid"""), {"uid":user.id,"prefs":body.interests.model_dump_json()})
        if "availability" in body.model_fields_set:
            from .projects import installed as project_support
            if project_support(db):
                db.execute(text("""UPDATE zrd_extensions.listener_profiles SET availability=:status
                    WHERE user_id=:uid"""), {"uid":user.id,"status":body.availability})
            elif body.availability!="unset":
                raise HTTPException(503,"community_unavailable")
        if "discoverable" in body.model_fields_set:
            db.execute(text("""
                INSERT INTO zrd_extensions.community_profiles(user_id,discoverable,skills,formats)
                VALUES(:uid,:visible,'[]','[]')
                ON CONFLICT(user_id) DO UPDATE SET discoverable=excluded.discoverable
            """), {"uid": user.id, "visible": params["discoverable"]})
        audit(db, request, user, "listener.updated", user.id, {"fields": sorted(body.model_fields_set)})
        return _own(db, user.id)

    @api.get("/community/listeners/{handle}")
    def profile(handle: str, user=Depends(participant), db=Depends(connection)):
        from .community import DirectoryFilters
        if len(handle) != 64 or not installed(db):
            raise HTTPException(404, "not_found")
        result = people(db, user.id, DirectoryFilters(kind="listener").model_dump(), 1, handle=handle)
        if not result["items"]:
            raise HTTPException(404, "not_found")
        activity = _public_activity(db, user.id, handle)
        if activity is None:
            raise HTTPException(404, "not_found")
        return {**result["items"][0], **activity}
