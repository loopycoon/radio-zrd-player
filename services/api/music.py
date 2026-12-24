"""Profile music uses the same owner and version keys as playout and feedback."""

import ipaddress
import json
import re
from datetime import date
from typing import Annotated, Literal
from urllib.parse import unquote, urlsplit
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator
from sqlalchemy import text

from services.worker.rules import track_score
from services.worker.tags import has_private_telegram_link

from .votes import rating_source
from .publication_read import published
from . import ai_labels, artist_order
from . import broadcast_rights, releases
from .feedback import Identifier
from .settings import current

Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=256,
                                         pattern=r"^[^\x00-\x1f\x7f]+$")]
Link = Annotated[str, StringConstraints(max_length=2048)]
PAGE = 24


def external(url):
    parts = urlsplit(url)
    decoded = unquote(unquote(url))
    if has_private_telegram_link(url) or re.search(
        r"(?i)(?:[?#&]|^)(?:token|access_token|initdata|signature|key|api_key|"
        r"x-amz-signature|x-goog-signature)=|(?:bot)?[0-9]{5,}:[\w-]{24,}", decoded
    ):
        raise ValueError("private_link")
    host = (parts.hostname or "").lower()
    if (parts.scheme != "https" or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", host)
            or host.endswith((".local", ".internal", ".localhost", ".invalid"))
            or parts.username is not None or parts.password is not None
            or parts.port not in (None, 443) or "\\" in url or any(c.isspace() for c in url)
            or any(ord(c) < 32 for c in url) or host in ("api.telegram.org", "localhost")):
        raise ValueError("invalid_link")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return url
    raise ValueError("invalid_link")


def public_label(value: str) -> str:
    if has_private_telegram_link(value):
        raise ValueError("private_link")
    return value


PublicLabel = Annotated[Label, AfterValidator(public_label)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Visibility(Input):
    visible: bool = Field(strict=True)


class BroadcastWithdrawal(Input):
    track_version_id: Identifier
    confirm: StrictBool


class Favorite(Input):
    favorite: bool = Field(strict=True)


class Artist(Input):
    name: PublicLabel


class ReleaseTrack(Input):
    title: PublicLabel
    track_version_id: Annotated[str, StringConstraints(pattern=r"^[a-zA-Z0-9-]{1,128}$")] | None = None


class Release(Visibility):
    kind: Literal["single", "ep", "lp", "album", "collection", "remix"]
    participants: list[PublicLabel] | None = Field(default=None, max_length=32)
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=3000,
        pattern=r"^[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*$"), AfterValidator(public_label)] | None = None
    genres: list[PublicLabel] | None = Field(default=None, max_length=12)
    title: PublicLabel
    release_date: date
    genre: PublicLabel
    style: PublicLabel
    cover_url: Link | None = None
    links: list[Link] = Field(default_factory=list)
    track_version_id: Label | None = None
    tracks: list[ReleaseTrack] | None = None
    label: PublicLabel | None = None
    cover: UUID | None = None
    rights_cover: StrictBool = False

    @field_validator("links")
    @classmethod
    def validate_links(cls, links):
        return list(dict.fromkeys(external(url) for url in links))

    @field_validator("cover_url")
    @classmethod
    def validate_cover(cls, url):
        return external(url) if url is not None else None


class Filters(Input):
    preview: bool = False
    category: Literal["releases", "demos"] = "releases"
    release_id: UUID | None = None
    genre: str = Field(default="", max_length=256, pattern=r"^[^\x00]*$")
    style: str = Field(default="", max_length=256, pattern=r"^[^\x00]*$")
    order: Literal["asc", "desc", "newest"] = "desc"
    format: Literal["all", "tracks", "albums", "demos", "single", "ep", "lp", "album", "collection", "remix"] = "all"
    favorites: bool = False
    cursor: UUID | None = None


def page(db, source, params, filters, *, releases=False):
    if artist_order.installed(db):
        return artist_order.page(db, source, params, filters, PAGE, releases=releases)
    # Resolve the cursor inside the same visibility scope. Never use an unfiltered row.
    op, direction = (">", "ASC") if filters.order == "asc" else ("<", "DESC")
    rows = db.execute(published(db, f"""
        WITH visible_items AS ({source}), filtered AS (
            SELECT * FROM visible_items
            WHERE (:genre='' OR lower(genre)=lower(:genre))
              AND (:style='' OR lower(style)=lower(:style))
        )
        SELECT * FROM filtered WHERE CAST(:cursor AS uuid) IS NULL OR
        (stamp, item_id) {op} (SELECT stamp, item_id FROM filtered WHERE item_id=:cursor)
        ORDER BY stamp {direction}, item_id {direction} LIMIT :limit
    """), {**params, "genre": filters.genre.strip(), "style": filters.style.strip(),
           "cursor": filters.cursor, "limit": PAGE+1}).mappings().all()
    return rows[:PAGE], rows[PAGE-1].item_id if len(rows) > PAGE else None


DEMO = """
    SELECT t.id AS track_id, t.id AS item_id, t.visible, t.owner_id AS artist_id,
           coalesce(a.name,'') AS artist_name, v.track_version_id, v.title, v.genre,
           v.style, v.cover_url, v.bpm, v.key, v.version_no, v.status, v.approved_at AS stamp,
           CASE WHEN v.preview_allowed AND v.telegram_file_id IS NOT NULL
                THEN '/api/v1/music/audio/' || v.track_version_id END AS audio_url
    FROM tracks t JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
    LEFT JOIN artist_profiles a ON a.user_id=t.owner_id
    WHERE (t.visible OR t.owner_id=:uid)
      AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
"""
RELEASES = """
    SELECT r.id, r.id AS item_id, r.owner_id AS artist_id, coalesce(a.name,'') AS artist_name,
           r.title,r.genre,r.style,r.kind,r.cover_url,r.links,r.visible,r.release_date,
           r.release_date AS stamp, (f.user_id IS NOT NULL) AS favorite,
           v.track_version_id, v.track_id,
           CASE WHEN v.preview_allowed AND v.telegram_file_id IS NOT NULL
                THEN '/api/v1/music/audio/' || v.track_version_id END AS audio_url
    FROM releases r LEFT JOIN artist_profiles a ON a.user_id=r.owner_id
    LEFT JOIN release_favorites f ON f.release_id=r.id AND f.user_id=:uid
    LEFT JOIN track_versions v ON v.track_version_id=r.track_version_id
        AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
        AND EXISTS(SELECT 1 FROM tracks t WHERE t.id=v.track_id AND (t.visible OR t.owner_id=:uid))
    WHERE (r.visible OR r.owner_id=:uid)
      AND (NOT :starred OR f.user_id IS NOT NULL)
"""


# The three fixed-width columns form the comment primary key. Never expose the
# listener, playback ID or raw comment digest to clients as a pagination key.
COMMENT_KEY = """encode(sha256(uuid_send(c.voter_id) || uuid_send(c.playback_session_id)
                               || c.comment_hash), 'hex')"""
COMMENT_SOURCE = """FROM feedback_comments c JOIN playback_sessions p USING(playback_session_id)"""


def comment_rows(*, continuation=False):
    # Resolve the opaque cursor once, only among comments for the requested
    # version. A missing anchor makes the comparison unknown and returns no rows.
    boundary = f"""
        AND (c.created_at, c.playback_session_id, c.voter_id, c.comment_hash) < (
            SELECT c.created_at, c.playback_session_id, c.voter_id, c.comment_hash
            {COMMENT_SOURCE}
            WHERE p.track_version_id=:version AND {COMMENT_KEY}=:cursor
        )
    """ if continuation else ""
    return f"""
        ARRAY(
            SELECT ARRAY[c.comment, {COMMENT_KEY}]
            {COMMENT_SOURCE}
            WHERE p.track_version_id=v.track_version_id {boundary}
            ORDER BY c.created_at DESC, c.playback_session_id DESC, c.voter_id DESC,
                     c.comment_hash DESC
            LIMIT :comment_limit
        )
    """


def split_comments(rows):
    return [row[0] for row in rows[:PAGE]], rows[PAGE-1][1] if len(rows) > PAGE else None


def decorate(db, rows, settings):
    from .studio import metadata_for
    if not rows:
        return []
    stats = db.execute(text(f"""
        SELECT v.track_version_id,
          (SELECT count(*) FROM playback_sessions p WHERE p.track_version_id=v.track_version_id)
              AS plays,
          (SELECT count(*) FROM {rating_source(db)} e WHERE e.track_version_id=v.track_version_id
             AND active AND value=1) AS likes,
          (SELECT count(*) FROM {rating_source(db)} e WHERE e.track_version_id=v.track_version_id
             AND active AND value=-1) AS dislikes,
          {comment_rows()} AS comments
        FROM track_versions v WHERE v.track_version_id=ANY(:ids)
    """), {"ids": [row.track_version_id for row in rows], "comment_limit": PAGE+1}).mappings()
    lookup = {s.track_version_id: s for s in stats}
    result = []
    for row in rows:
        s = lookup[row.track_version_id]
        score = track_score(settings, likes=s.likes, dislikes=s.dislikes)
        comments, cursor = split_comments(s.comments)
        result.append({**clean(row), **s, "rating": score.chart_score,
                       "comments": comments, "comments_next_cursor": cursor})
    return ai_labels.decorate(db, metadata_for(db, result))


def clean(row):
    item = {k: v for k, v in row.items() if k not in ("item_id", "stamp")}
    if item["cover_url"]:
        try:
            external(item["cover_url"])
        except ValueError:
            item["cover_url"] = None
    if "links" in item:
        public_links = []
        for url in item["links"]:
            try:
                public_links.append(external(url))
            except ValueError:
                continue
        item["links"] = public_links
    if item["audio_url"] and not re.fullmatch(r"[a-zA-Z0-9-]{1,128}", item["track_version_id"]):
        item["audio_url"] = None
    return item


def artist_activity(db, artist, viewer):
    """Only public recordings contribute, even on the artist's own page."""
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.effective_reputation') IS NOT NULL")):
        return None
    community = db.execute(text("""
        SELECT coalesce(p.skills,'[]'::jsonb) AS skills,coalesce(p.formats,'[]'::jsonb) AS formats,
            coalesce(p.discoverable,true) AS discoverable,
            EXISTS(SELECT FROM zrd_extensions.community_follows f WHERE f.user_id=:viewer
                AND f.kind='artist' AND f.subject=CAST(a.user_id AS text)) AS following,
            CASE WHEN a.user_id=:viewer THEN (SELECT coalesce(sum(points),0)
                FROM zrd_extensions.effective_reputation WHERE beneficiary_id=a.user_id) END AS points
        FROM artist_profiles a LEFT JOIN zrd_extensions.community_profiles p ON a.user_id=p.user_id
        WHERE a.user_id=:artist AND a.name<>'' AND (a.user_id=:viewer OR coalesce(p.discoverable,true))
    """), {"artist": artist, "viewer": viewer}).mappings().first()
    if not community:
        return None
    music = db.execute(text(f"""
        WITH published AS (
            SELECT v.track_version_id FROM tracks t JOIN track_versions v ON v.track_id=t.id
            WHERE t.visible AND t.owner_id=:artist AND v.owner_id=:artist
              AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
        ), heard AS (
            SELECT playback_session_id FROM playback_sessions p JOIN published USING(track_version_id)
            WHERE p.created_at<=now()
        )
        SELECT (SELECT count(*) FROM heard) AS airings,
            (SELECT count(*) FROM feedback_comments c JOIN heard USING(playback_session_id)) AS reviews,
            count(*) FILTER(WHERE e.value=1) AS likes, count(*) FILTER(WHERE e.value=-1) AS dislikes
        FROM {rating_source(db)} e JOIN published USING(track_version_id) WHERE e.active
    """), {"artist": artist}).mappings().one()
    from .profession import active_labels
    return {**community, **music, "skills":active_labels(community.skills)}


def attach_music(api, connection, session):
    def participant(user=Depends(session), db=Depends(connection)):
        if user.city_id is None:
            raise HTTPException(403, "city_required")
        if not current(db).settings["feature_flags"].get("artist_music", True):
            raise HTTPException(403, "music_disabled")
        return user

    from . import artist_pages
    from . import library, editorial, portfolio, own_tracks
    own_tracks.attach(api,connection,participant)
    portfolio.attach(api,connection,participant)
    editorial.attach(api, connection, participant)
    library.attach(api, connection, participant)
    artist_order.attach(api, connection, participant)
    artist_pages.attach(api, connection, participant)

    def catalogue(db, uid, artist, filters, favorites=False):
        if filters.preview:
            if favorites or uid!=artist:
                raise HTTPException(403,"forbidden")
            uid = UUID(int=0)
        artist_name = ""
        if not favorites:
            person = db.execute(text("""
                SELECT coalesce(a.name,'') AS name FROM users u
                LEFT JOIN artist_profiles a ON a.user_id=u.id WHERE u.id=:artist
            """), {"artist": artist}).first()
            if person is None:
                raise HTTPException(404, "artist_missing")
            artist_name = person.name
        result = {"artist_id": artist, "name": artist_name, "mine": not favorites and artist == uid,
                  "releases": [], "demos": []}
        params = dict(uid=uid, artist=artist, starred=favorites or filters.favorites)
        if favorites or filters.category == "releases":
            source = RELEASES + ("" if favorites else " AND r.owner_id=:artist")
            if filters.release_id:
                source += " AND r.id=:release_id"
                params["release_id"] = filters.release_id
            rows, cursor = page(db, source, params, filters, releases=True)
            result["releases"] = ai_labels.decorate(db, [clean(r) for r in rows])
            releases.decorate(db, result)
            artist_order.decorate(db, result["releases"])
        else:
            query = """
                SELECT DISTINCT ON (t.id) """ + DEMO.split("SELECT", 1)[1] + """
                AND t.owner_id=:artist ORDER BY t.id, v.version_no DESC
            """
            if filters.format=="demos":
                query = "SELECT * FROM ("+query+") recent WHERE status='demo'"
            rows, cursor = page(db, query, params, filters)
            result["demos"] = decorate(db, rows, current(db).settings)
        if not favorites:
            from .studio import artist_details
            info = artist_details(db, artist, artist == uid)
            if info:
                result["profile"] = info
                if activity := artist_activity(db, artist, uid):
                    result["activity"] = activity
                if artist_pages.installed(db):
                    artist_pages.decorate_page(db, result, uid, artist, filters.preview)
        return {**result, "next_cursor": cursor, "manual_order": artist_order.installed(db)}

    @api.get("/music/edition")
    def edition(user=Depends(participant), db=Depends(connection)):
        from hashlib import sha256
        from .publication_read import installed
        if not installed(db):
            return {"edition":"0"}
        latest = db.scalar(text("""
            SELECT p.published_at FROM zrd_extensions.track_publications p
            JOIN tracks t ON t.id=p.track_id AND t.owner_id=p.owner_id
            JOIN track_versions v ON v.track_id=t.id AND v.track_version_id=p.track_version_id
            WHERE (t.visible OR t.owner_id=:uid) AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
            ORDER BY p.published_at DESC LIMIT 1
        """), {"uid":user.id})
        return {"edition":sha256(latest.isoformat().encode()).hexdigest() if latest else "0"}

    @api.get("/music/me")
    def mine(filters: Annotated[Filters, Query()], user=Depends(participant), db=Depends(connection)):
        return catalogue(db, user.id, user.id, filters)

    @api.get("/music/artists/{artist_id}")
    def artist(artist_id: UUID, filters: Annotated[Filters, Query()],
               user=Depends(participant), db=Depends(connection)):
        return catalogue(db, user.id, artist_id, filters)

    @api.get("/music/favorites")
    def favorites(filters: Annotated[Filters, Query()], user=Depends(participant),
                  db=Depends(connection)):
        return catalogue(db, user.id, user.id, filters, True)

    @api.put("/music/me/name")
    def rename(body: Artist, user=Depends(participant), db=Depends(connection)):
        artist_pages.check_legacy_write(db,user.id)
        db.execute(text("""
            INSERT INTO artist_profiles(user_id,name) VALUES (:user,:name)
            ON CONFLICT(user_id) DO UPDATE SET name=excluded.name
        """), {"user": user.id, "name": body.name})
        return body

    @api.get("/music/tracks/{track_id}")
    def detail(track_id: UUID, user=Depends(participant), db=Depends(connection)):
        rows = db.execute(published(db, DEMO + " AND t.id=:id ORDER BY v.version_no DESC"),
                          {"uid": user.id, "id": track_id}).mappings().all()
        if not rows:
            raise HTTPException(404, "track_missing")
        from .studio import active, artist_details, versions_enabled
        mine = rows[0].artist_id == user.id
        controls = broadcast_rights.controls(db, user.id, track_id) if mine and broadcast_rights.AUTHOR_RELEASE else {}
        versions = decorate(db, rows, current(db).settings)
        pending = set(db.scalars(text("""
            SELECT track_version_id FROM zrd_extensions.ai_reviews WHERE owner_id=:uid
              AND status IN ('pending','draining')
        """), {"uid":user.id})) if mine and ai_labels.active(db) else set()
        for item in versions:
            if mine and item["track_version_id"] in pending:
                item["ai_pending"] = True
            if item["track_version_id"] in controls:
                item["broadcast_control"] = controls[item["track_version_id"]]
        return {"artist_id": rows[0].artist_id, "name": rows[0].artist_name,
                "profile": artist_details(db, rows[0].artist_id, mine),
                "mine": mine, "versions": versions,
                **({"can_upload_version": True} if mine and active(db) and versions_enabled(db) else {})}

    @api.post("/music/tracks/{track_id}/withdraw-broadcast")
    def withdraw_broadcast(track_id: UUID, body: BroadcastWithdrawal, request: Request,
                           user=Depends(session), db=Depends(connection)):
        if not broadcast_rights.AUTHOR_RELEASE:
            raise HTTPException(409, "withdrawal_unavailable")
        if not body.confirm:
            raise HTTPException(422, "confirmation_required")
        return broadcast_rights.withdraw(db, request, user, track_id, body.track_version_id)

    @api.get("/music/tracks/{track_id}/comments")
    def comments(track_id: UUID, track_version_id: Identifier,
                 cursor: Annotated[str | None, Query(pattern=r"^[a-f0-9]{64}$")] = None,
                 user=Depends(participant), db=Depends(connection)):
        # Visibility and comments share one database snapshot on every page.
        rows = db.scalar(text(f"""
            WITH visible AS ({DEMO} AND t.id=:track AND v.track_version_id=:version)
            SELECT {comment_rows(continuation=cursor is not None)} FROM visible v
        """), {"track": track_id, "version": track_version_id, "uid": user.id,
               "cursor": cursor, "comment_limit": PAGE+1})
        if rows is None:
            raise HTTPException(404, "track_missing")
        texts, next_cursor = split_comments(rows)
        return {"comments": texts, "next_cursor": next_cursor}

    @api.put("/music/tracks/{track_id}/visibility")
    def visibility(track_id: UUID, body: Visibility, user=Depends(participant),
                   db=Depends(connection)):
        from .uploads import _author_lock
        _author_lock(db, user.id)
        changed = db.scalar(text("""
            UPDATE tracks SET visible=:visible WHERE id=:id AND owner_id=:uid RETURNING true
        """), {"uid": user.id, "id": track_id, "visible": body.visible})
        if not changed:
            raise HTTPException(404, "track_missing")
        if not body.visible and artist_pages.installed(db):
            db.execute(text("""
                UPDATE zrd_extensions.artist_pages SET pinned=NULL,revision=revision+1
                WHERE user_id=:uid AND pinned=:id
            """), {"uid":user.id,"id":track_id})
        return body

    @api.put("/music/releases/{release_id}/favorite")
    def star(release_id: UUID, body: Favorite, user=Depends(participant), db=Depends(connection)):
        args = {"uid": user.id, "id": release_id}
        if body.favorite:
            if not db.scalar(text("""
                SELECT true FROM releases WHERE id=:id AND (visible OR owner_id=:uid)
            """), args):
                raise HTTPException(404, "release_missing")
            db.execute(text("""
                INSERT INTO release_favorites VALUES (:uid,:id) ON CONFLICT DO NOTHING
            """), args)
        else:
            db.execute(text("""
                DELETE FROM release_favorites WHERE user_id=:uid AND release_id=:id
            """), args)
        return body

    @api.get("/music/releases/{release_id}/tracks")
    def release_tracks(release_id: UUID, preview: bool = False,
                       user=Depends(participant), db=Depends(connection)):
        return {"items": ai_labels.decorate(db, releases.items(db, UUID(int=0) if preview else user.id, release_id))}

    def save(db, uid, body, release_id=None):
        # Older API slots can still display remixes as singles and LPs as albums.
        args = {**body.model_dump(exclude={"tracks", "cover", "label", "rights_cover", "description",
                                           "genres", "participants"}),
                "kind": {"remix": "single", "lp": "album", "collection": "album"}.get(body.kind, body.kind),
                "uid": uid,
                "id": release_id, "links": json.dumps(body.links)}
        if body.tracks and body.kind not in ("ep", "lp", "album", "collection"):
            raise HTTPException(422, "invalid_tracklist")
        if body.track_version_id is not None and not db.scalar(text("""
            SELECT true FROM track_versions WHERE owner_id=:uid AND approved_at IS NOT NULL
              AND withdrawn_at IS NULL AND track_version_id=:track_version_id
        """), args):
            raise HTTPException(422, "invalid_version")
        previous = False
        if release_id:
            previous = db.scalar(text("""
                SELECT visible FROM releases WHERE id=:id AND owner_id=:uid FOR UPDATE
            """), args)
            key = db.scalar(text("""
                UPDATE releases SET title=:title,kind=:kind,release_date=:release_date,
                    genre=:genre,style=:style,cover_url=:cover_url,links=CAST(:links AS jsonb),
                    visible=:visible,track_version_id=:track_version_id
                WHERE id=:id AND owner_id=:uid RETURNING id
            """), args)
            if not key:
                raise HTTPException(404, "release_missing")
        else:
            key = db.scalar(text("""
                INSERT INTO releases(owner_id,title,kind,release_date,genre,style,cover_url,links,
                                     visible,track_version_id)
                VALUES (:uid,:title,:kind,:release_date,:genre,:style,:cover_url,
                        CAST(:links AS jsonb),:visible,:track_version_id) RETURNING id
            """), args)
        releases.save(db, uid, key, body)
        artist_order.save_meta(db, uid, key, body)
        if body.visible and not previous and db.scalar(text("SELECT to_regclass('zrd_extensions.release_announcements')")):
            db.execute(text("""
                INSERT INTO zrd_extensions.release_announcements(release_id,owner_id)
                VALUES(:id,:uid) ON CONFLICT DO NOTHING
            """), {"id":key,"uid":uid})
        return {"id": key}

    @api.post("/music/releases")
    def create(body: Release, user=Depends(participant), db=Depends(connection)):
        from .profession import require_profile
        require_profile(db, user.id)
        return save(db, user.id, body)

    @api.put("/music/releases/{release_id}")
    def update(release_id: UUID, body: Release, user=Depends(participant), db=Depends(connection)):
        return save(db, user.id, body, release_id)
