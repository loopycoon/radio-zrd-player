"""Published recording charts and role-scoped feedback history."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, HTTPException, Query
from pydantic import Field
from sqlalchemy import text

from services.worker.rules import track_score
from services.worker.tags import AudioError, _text

from .votes import rating_source
from .listeners import lower_ru
from .publication_read import published
from . import ai_labels, specialists, station_catalog
from .community import distinct_label
from .feedback import Identifier
from .music import COMMENT_KEY
from .settings import CHART_ZONE, current, rankings_schema_ready
from .studio import Fields

PAGE = 30
Period = Literal["day", "week", "month", "all"]
Category = Literal["tracks", "artists", "reviewers", "participants", "demos", "releases", "ai",
                   "discussed", "favorites", "debut", "specialists", "collaborations"]


class Filters(Fields):
    period: Period = "all"
    genre: str = Field("", max_length=80)
    style: str = Field("", max_length=80)
    city: str = Field("", max_length=128)


class ChartFilters(Filters):
    kind: Category = "tracks"
    leaders: Literal["3", "5", "10", "genre", "all"] | None = None
    offset: int = Field(0, ge=0, le=100_000)


class ReviewFilters(Filters):
    scope: Literal["public", "given", "received"] = "public"
    kind: Literal["all", "like", "dislike", "comment"] = "all"
    track: UUID | None = None
    version: Identifier | None = None
    before: str | None = Field(None, pattern=r"^[a-f0-9]{64}$")


def period_range(db, period, zone):
    unit = {"day": "day", "week": "week", "month": "month", "all": None}[period]
    return db.execute(text("""
        SELECT CASE WHEN CAST(:unit AS text) IS NOT NULL
            THEN date_trunc(:unit, statement_timestamp(), :zone) END AS since,
            statement_timestamp() AS as_of
    """), {"unit": unit, "zone": zone}).mappings().one()


def candidates(db, *, history=False, active_version=False, group=None):
    extended, artwork = db.execute(text("""
        SELECT to_regclass('zrd_extensions.artist_details') IS NOT NULL,
            EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('zrd_extensions.upload_details')
                   AND attname='cover' AND NOT attisdropped)
    """)).one()
    cover = "NULL::text"
    if extended:
        if artwork:
            cover = """CASE WHEN t.visible AND v.withdrawn_at IS NULL AND l.status='approved'
                    AND l.owner_id=t.owner_id AND l.track_id=t.id THEN
                    coalesce(u.cover::text, CASE WHEN u.details->>'cover'='standard' THEN 'standard' END) END"""
        city = "CASE WHEN d.info->>'public_city'='true' THEN c.canonical_name END"
        genre = "coalesce(u.details->'genres','[]'::jsonb)"
        style = "coalesce(u.details->'styles','[]'::jsonb)"
        profiles = """
            LEFT JOIN users people ON people.id=t.owner_id
            LEFT JOIN cities c ON c.id=people.city_id AND c.active
            LEFT JOIN zrd_extensions.artist_details d ON d.user_id=people.id
            LEFT JOIN zrd_extensions.upload_details u ON u.upload_id=l.upload_id
        """
    else:
        city, genre, style, profiles = "NULL::text", "'[]'::jsonb", "'[]'::jsonb", ""
    version = "" if history else "DISTINCT ON (t.id)"
    order = "" if history else "ORDER BY t.id,v.version_no DESC"
    public = "(t.visible AND v.withdrawn_at IS NULL)"
    visibility = f"({public} OR (:scope='received' AND t.owner_id=:uid))" if history else public
    active = """
              AND (l.status IS NULL OR l.status='approved')
              AND NOT EXISTS (
                SELECT FROM track_versions newer WHERE newer.track_id=v.track_id
                  AND newer.approved_at IS NOT NULL AND newer.approved_at<=:as_of
                  AND newer.version_no>v.version_no
              )
    """ if active_version else ""
    partition=""
    if group:
        if not ai_labels.active(db):
            raise HTTPException(503,"rankings_unavailable")
        partition="""AND EXISTS(SELECT FROM zrd_extensions.track_ai z
            WHERE z.track_version_id=v.track_version_id AND z.used_ai IS """+("TRUE)" if group=="ai" else "FALSE)")
        if group!="ai":
            partition+=(" AND NOT " if group=="main" else " AND ")+station_catalog.released(db).replace("u.upload_id","l.upload_id")
    return f"""
        candidates AS (
            SELECT {version} t.id AS track_id,v.track_version_id,v.version_no,v.owner_id AS artist_id,
              v.title,v.genre,v.style,{genre} AS genres,{style} AS styles,{city} AS city,
              (v.preview_allowed AND v.telegram_file_id IS NOT NULL AND v.owner_id=t.owner_id) AS playable,
              coalesce(nullif(a.name,''),nullif(l.artist,''),'Артист RADIO ZRD') AS artist_name,
              v.approved_at,{public} AS public,{cover} AS cover
            FROM tracks t JOIN track_versions v ON v.track_id=t.id
            LEFT JOIN artist_profiles a ON a.user_id=t.owner_id
            LEFT JOIN live_uploads l USING(track_version_id)
            {profiles}
            WHERE v.approved_at IS NOT NULL AND v.approved_at<=:as_of AND {visibility}
            {active} {partition} {order}
        ), filtered AS (
            SELECT * FROM candidates WHERE
              (:genre='' OR {lower_ru("genre")}={lower_ru(":genre")} OR EXISTS (
                  SELECT FROM jsonb_array_elements_text(genres) g(name) WHERE {lower_ru("g.name")}={lower_ru(":genre")}))
              AND (:style='' OR {lower_ru("style")}={lower_ru(":style")} OR EXISTS (
                  SELECT FROM jsonb_array_elements_text(styles) s(name) WHERE {lower_ru("s.name")}={lower_ru(":style")}))
              AND (:city='' OR {lower_ru("city")}={lower_ru(":city")})
        )
    """


def votes(db, scope, params):
    return db.execute(published(db, f"""
        WITH {scope}
        SELECT f.track_id,f.track_version_id,f.version_no,f.artist_id,f.artist_name,f.title,f.genre,f.style,f.city,
            f.cover,f.playable,f.genres,v.likes,v.dislikes
        FROM filtered f
        CROSS JOIN LATERAL (
            SELECT count(*) FILTER(WHERE e.value=1) AS likes,count(*) FILTER(WHERE e.value=-1) AS dislikes
            FROM {rating_source(db)} e
            WHERE e.track_version_id=f.track_version_id AND e.active AND e.voter_id<>f.artist_id
              AND e.created_at<=:as_of
              AND (CAST(:since AS timestamptz) IS NULL OR e.created_at>=:since)
        ) v
    """), params).mappings()


def ranked(rows, settings):
    chart = []
    for row in rows:
        score = track_score(settings, likes=row.likes, dislikes=row.dislikes)
        if score.in_chart:
            chart.append({**row, "votes": score.count, "approval_percent": score.approval_percent,
                          "score": score.chart_score})
    chart.sort(key=lambda row: (-row["score"], -row["votes"], row["title"].casefold(), row["track_id"]))
    for number, row in enumerate(chart, start=1):
        row["rank"] = number
    return chart


def track_genres(row):
    # Include secondary genres, exactly as a single-genre chart does.
    for genre in (row["genre"], *(row["genres"] or [])):
        if isinstance(genre, str) and genre.strip() and len(genre) <= 80:
            yield genre


def leaders_page(db, scope, params, settings, meta):
    # Collect the genre picker from visible candidates, including recordings
    # below threshold. Keep the same SQL filters and ranked() for every length.
    labels = {}
    rows = list(votes(db, scope, params))
    source = rows
    if params["genre"]:
        source = db.execute(published(db, f"""
            WITH {scope} SELECT DISTINCT genre,genres FROM filtered
        """), {**params, "genre": ""}).mappings()
    for row in source:
        for label in track_genres(row):
            labels.setdefault(label.casefold(), label)
    ranked_tracks = ranked(rows, settings)
    count = len(ranked_tracks)
    mode = params["leaders"]
    if mode == "genre":
        # Preserve the canonical tie-break. A multi-genre recording may win
        # several categories without counting any user's vote twice.
        winners = {}
        for row in ranked_tracks:
            for genre in track_genres(row):
                key = genre.casefold()
                if params["genre"] and key != params["genre"].casefold():
                    continue
                if key not in winners:
                    winners[key] = dict(row, rank=1, winning_genre=labels.get(key, genre))
        items = [winners[key] for key in sorted(winners)]
        own = items
    else:
        items = ranked_tracks if mode == "all" else ranked_tracks[:int(mode)]
        own = ranked_tracks
    mine = [item for item in own if item["artist_id"] == params["uid"]][:PAGE]
    page = chart_page({
        **meta, "leaders": mode, "qualified": count,
        "genres": [labels[key] for key in sorted(labels)],
        "minimum_votes": settings["ratings"]["chart_min_votes"],
        "wilson_z": settings["ratings"]["wilson_z"],
    }, items, mine, params["offset"], ranked=True)
    page["items"] = ai_labels.decorate(db, page["items"])
    page["mine"] = ai_labels.decorate(db, page["mine"])
    return page


def artist_facts(rows, settings, *, rank=False):
    artists = {}
    for row in rows:
        score = track_score(settings, likes=row.likes, dislikes=row.dislikes)
        item = artists.setdefault(row.artist_id, {
            "artist_id": row.artist_id, "artist_name": row.artist_name, "city": row.city,
            "tracks": 0, "charted_tracks": 0, "votes": 0, "scores": [],
        })
        item["tracks"] += 1
        item["charted_tracks"] += int(score.in_chart)
        if score.in_chart:
            item["scores"].append(score.chart_score)
        if not rank or score.in_chart:
            item["votes"] += score.count
    result = []
    for item in artists.values():
        scores = item.pop("scores")
        if rank:
            if not scores:
                continue
            item["score"] = sum(scores) / len(scores)
        result.append(item)
    result.sort(key=artist_sort_key if rank else artist_name_key)
    if rank:
        for index, row in enumerate(result, start=1):
            row["rank"] = index
    return result


def artist_name_key(row):
    return row["artist_name"].casefold(), row["artist_id"]


def artist_sort_key(row):
    return -row["score"], -row["votes"], *artist_name_key(row)


def chart_page(meta, items, mine, offset, *, ranked):
    return {
        **meta, "ranked": ranked, "items": items[offset:offset+PAGE],
        "next": offset + PAGE if len(items) > offset + PAGE else None, "mine": mine, "total": len(items),
    }


def people_credits(db, params, *, reviewers):
    # Participant filters describe the beneficiary's public profile. Reviewer
    # filters describe the published recordings receiving reviews.
    search = {} if reviewers else dict(genre="", style="", city="")
    shared = ""
    if not reviewers and db.scalar(text("SELECT to_regclass('zrd_extensions.collaboration_projects')")):
        shared = """
            UNION ALL
            SELECT r.beneficiary_id,r.source_id,r.points,NULL FROM credit r
            JOIN zrd_extensions.collaboration_projects j ON j.id::text=r.source_id
                AND j.partner=r.beneficiary_id AND j.initiator=r.actor_id
            WHERE r.kind='confirmed_collaboration' AND j.state='completed' AND NOT j.from_response
              AND (SELECT count(*) FROM zrd_extensions.collaboration_members m
                   LEFT JOIN zrd_extensions.community_profiles p ON p.user_id=m.user_id
                   WHERE m.project_id=j.id AND m.publish AND m.approved_at IS NOT NULL
                   AND coalesce(p.discoverable,true))=2
        """
    credits = db.execute(published(db, f"""
        WITH {candidates(db, history=True)}, credit AS (
            SELECT r.kind,r.source_id,r.beneficiary_id,r.actor_id,r.points
            FROM zrd_extensions.effective_reputation r
            JOIN users u ON u.id=r.beneficiary_id
            LEFT JOIN zrd_extensions.community_profiles cp ON cp.user_id=u.id
            WHERE (cp.discoverable OR u.id=:uid) AND r.points>0 AND r.created_at<=:as_of
              AND (CAST(:since AS timestamptz) IS NULL OR r.created_at>=:since)
        )
        SELECT r.beneficiary_id,r.source_id,r.points,c.comment
        FROM credit r
        JOIN feedback_comments c ON c.voter_id=r.beneficiary_id AND {COMMENT_KEY}=r.source_id
        JOIN playback_sessions p USING(playback_session_id)
        JOIN filtered f USING(track_version_id)
        WHERE r.kind IN ('useful_review_by_author','useful_review_by_moderator')
          AND (r.kind<>'useful_review_by_author' OR r.actor_id=f.artist_id)
          AND c.voter_id<>f.artist_id AND c.created_at<=:as_of
        UNION ALL
        SELECT r.beneficiary_id,r.source_id,r.points,NULL
        FROM credit r
        JOIN zrd_extensions.community_posts p ON p.author_id=r.actor_id AND p.id::text=r.source_id
        WHERE NOT :reviewers AND p.visibility='members' AND p.state<>'hidden' AND (
          (r.kind='confirmed_collaboration' AND p.kind='collaboration' AND EXISTS (
            SELECT FROM zrd_extensions.community_responses s WHERE s.post_id=p.id
              AND s.applicant_id=r.beneficiary_id AND s.state='completed'
          ))
          OR (r.kind='confirmed_project_support' AND p.kind='boost' AND EXISTS (
            SELECT FROM zrd_extensions.community_help h WHERE h.post_id=p.id
              AND h.helper_id=r.beneficiary_id AND h.confirmed_at<=:as_of
          ))
        )
        {shared}
    """), {**params, **search, "scope": "public", "reviewers": reviewers}).mappings()
    totals = {}
    for row in credits:
        if row.comment is not None and public_text(row.comment) is None:
            continue
        entry = totals.setdefault(row.beneficiary_id, {"points": 0, "sources": set()})
        entry["points"] += row.points
        entry["sources"].add(row.source_id)
    return totals


def people_rank(db, params, kind):
    reviewers = kind == "reviewers"
    totals = people_credits(db, params, reviewers=reviewers)
    if not totals:
        return [], []
    people = db.execute(text(f"""
        WITH profiles AS (
            SELECT u.id,a.name,d.info,COALESCE(cp.discoverable,false) AS discoverable,
                CASE WHEN d.info->>'public_city'='true' THEN c.canonical_name END AS city
            FROM users u
            LEFT JOIN artist_profiles a ON a.user_id=u.id
            LEFT JOIN zrd_extensions.community_profiles cp ON cp.user_id=u.id
            LEFT JOIN zrd_extensions.artist_details d ON d.user_id=u.id
            LEFT JOIN cities c ON c.id=u.city_id AND c.active
            WHERE u.id=ANY(:ids)
        )
        SELECT id,name,city,discoverable FROM profiles
        WHERE :reviewers OR (
            {distinct_label("info->'genres'", "genre")} AND {distinct_label("info->'styles'", "style")}
            AND (:city='' OR lower(city)=lower(:city))
        )
    """), {**params, "ids": list(totals), "reviewers": reviewers}).mappings()
    public = []
    private_self = None
    for person in people:
        total = totals[person.id]
        name = public_text(person.name) if person.name and person.name.strip() else None
        visible = person.discoverable and name is not None
        data = {"points": total["points"], "events": len(total["sources"]), "public": visible}
        key = -data["points"], -data["events"], person.id
        if visible:
            if not reviewers:
                data.update(name=name, city=person.city)
            public.append((key, data))
        elif person.id == params["uid"]:
            private_self = key, data
    public.sort(key=lambda result: result[0])
    mine = []
    items = []
    for index, (key, data) in enumerate(public, start=1):
        data["rank"] = index
        items.append(data)
        if key[-1] == params["uid"]:
            mine = [data]
    if private_self is not None:
        key, data = private_self
        mine = [{**data, "rank": 1 + sum(public_key < key for public_key, _ in public)}]
    return items, mine


def facts(db, scope, params, kind):
    summaries = """
        comments AS (
            SELECT c.voter_id,c.playback_session_id FROM filtered f
            JOIN playback_sessions s USING(track_version_id)
            JOIN feedback_comments c USING(playback_session_id)
            WHERE c.created_at<=:as_of AND (CAST(:since AS timestamptz) IS NULL OR c.created_at>=:since)
        )
    """
    if kind == "reviewers":
        return dict(db.execute(published(db, f"""
            WITH {scope}, {summaries}
            SELECT count(*) AS comments,count(DISTINCT voter_id) AS reviewers,
                count(*) FILTER (WHERE voter_id=:uid) AS my_comments
            FROM comments
        """), params).mappings().one())
    return dict(db.execute(published(db, f"""
        WITH {scope}, {summaries}, people AS (
            SELECT f.artist_id AS uid FROM filtered f
            WHERE CAST(:since AS timestamptz) IS NULL OR f.approved_at>=:since
            UNION
            SELECT e.voter_id AS uid FROM filtered f JOIN {rating_source(db)} e USING(track_version_id)
            WHERE e.active AND e.voter_id<>f.artist_id AND e.created_at<=:as_of
              AND (CAST(:since AS timestamptz) IS NULL OR e.created_at>=:since)
            UNION SELECT voter_id AS uid FROM comments
        )
        SELECT count(*) AS participants,coalesce(bool_or(uid=:uid),false) AS i_participated FROM people
    """), params).mappings().one())


def public_text(value):
    try:
        _text(value.replace("\n", " "))
    except AudioError:
        return None
    return value


def safe_review(row):
    return {**row, "comment": public_text(row["comment"])}



TRACK_GROUPS={"demos":"main","releases":"release","ai":"ai"}


def additions(db,kind,scope,params,settings,meta):
    if specialists.current(db) is None:
        raise HTTPException(503,"rankings_unavailable")
    if kind in ("specialists","collaborations"):
        weights=specialists.current(db)
        scoring=kind=="specialists"
        items=specialists.ranking(specialists.source(db,params),weights,specialists=scoring)
        return chart_page({**meta,"weights":weights}, items, [r for r in items if r["mine"]], params["offset"],
                          ranked=not scoring or bool(weights["work_weight"] or weights["partner_weight"]))
    if kind=="debut":
        rows=db.execute(published(db,f"""
            WITH {scope}, debuts AS (
                SELECT artist_id,min(approved_at) AS debut FROM candidates GROUP BY artist_id
            )
            SELECT f.artist_id, max(f.artist_name) AS artist_name, d.debut,count(*) AS tracks
            FROM filtered f JOIN debuts d USING(artist_id)
            WHERE (CAST(:since AS timestamptz) IS NULL OR d.debut>=:since)
            GROUP BY f.artist_id,d.debut ORDER BY d.debut DESC,f.artist_id
        """),params).mappings().all()
    else:
        if kind=="favorites":
            events="""
                SELECT track_id,user_id AS author,added_at AS stamp FROM zrd_extensions.track_favorites
            """
        else:
            from .feedback_archive import _base
            events=_base(db,"t.visible")+"""
                SELECT track_id,author,stamp FROM sources
                WHERE NOT confidential AND root IS NULL AND body IS NOT NULL
            """
        rows=db.execute(published(db,f"""
            WITH {scope}, signals AS ({events}), counts AS (
                SELECT f.track_id,count(DISTINCT s.author) AS audience
                FROM filtered f JOIN signals s ON s.track_id=f.track_id
                WHERE s.author<>f.artist_id AND s.stamp<=:as_of
                  AND (CAST(:since AS timestamptz) IS NULL OR s.stamp>=:since)
                GROUP BY f.track_id
            )
            SELECT f.track_id,f.track_version_id,f.artist_id,f.title,f.artist_name,f.genre,f.style,
                f.version_no,f.cover,f.playable,c.audience FROM filtered f JOIN counts c USING(track_id)
            ORDER BY c.audience DESC,f.track_id
        """),params).mappings().all()
    items=[dict(row,rank=i) for i,row in enumerate(rows,1)]
    page=chart_page(meta,items,[r for r in items if r["artist_id"]==params["uid"]][:PAGE],
                    params["offset"],ranked=True)
    if kind!="debut":
        page["items"]=ai_labels.decorate(db,page["items"])
    return page


def attach(api, connection, session):
    def participant(user=Depends(session), db=Depends(connection)):
        if not user.city_id:
            raise HTTPException(403, "city_required")
        if not current(db).settings["feature_flags"].get("artist_music", True):
            raise HTTPException(403, "music_disabled")
        return user

    specialists.attach(api,connection,participant)

    @api.get("/charts")
    def charts(filters: Annotated[ChartFilters, Query()], user=Depends(participant), db=Depends(connection)):
        settings = current(db).settings
        zone = settings["ratings"].get("time_zone", CHART_ZONE)
        frame = period_range(db, filters.period, zone)
        params = {**filters.model_dump(), **frame, "uid": user.id, "scope":"public"}
        experimental = filters.kind != "tracks" and settings["feature_flags"].get(
            "experimental_rankings", False
        ) and rankings_schema_ready(db)
        if filters.leaders and filters.kind != "tracks" and filters.kind not in TRACK_GROUPS:
            raise HTTPException(422, "invalid_leaderboard")
        scope = candidates(db, active_version=filters.kind in TRACK_GROUPS or bool(filters.leaders) or (experimental and filters.kind == "artists"),
                           group=TRACK_GROUPS.get(filters.kind),history=filters.kind=="debut")
        meta = {"period": filters.period, "time_zone": zone, **frame, "kind": filters.kind}
        if filters.leaders:
            return leaders_page(db, scope, params, settings, meta)
        if filters.kind in ("specialists","collaborations","favorites","discussed","debut"):
            return additions(db,filters.kind,scope,params,settings,meta)
        if filters.kind in ("participants", "reviewers"):
            if experimental:
                items, mine = people_rank(db, params, filters.kind)
                return chart_page(meta, items, mine, filters.offset, ranked=True)
            return {**meta, "ranked": False, "items": [], "facts": facts(db, scope, params, filters.kind)}
        rows = votes(db, scope, params)
        if filters.kind == "artists":
            items = artist_facts(rows, settings, rank=experimental)
            mine = [item for item in items if item["artist_id"] == user.id]
        else:
            items = ai_labels.decorate(db, ranked(rows, settings))
            mine = [item for item in items if item["artist_id"] == user.id][:PAGE]
        meta.update(minimum_votes=settings["ratings"]["chart_min_votes"], wilson_z=settings["ratings"]["wilson_z"])
        return chart_page(meta, items, mine, filters.offset, ranked=experimental or filters.kind == "tracks" or filters.kind in TRACK_GROUPS)

    @api.get("/charts/reviews")
    def reviews(filters: Annotated[ReviewFilters, Query()], user=Depends(participant), db=Depends(connection)):
        zone = current(db).settings["ratings"].get("time_zone", CHART_ZONE)
        frame = period_range(db, filters.period, zone)
        params = {**filters.model_dump(), **frame, "uid": user.id, "limit": PAGE+1}
        rows = db.execute(published(db, f"""
            WITH {candidates(db, history=True)}, entries AS (
                SELECT {COMMENT_KEY} AS id,c.comment,c.created_at,p.created_at AS aired_at,p.station_id,
                    f.track_id,f.track_version_id,f.title,f.artist_name,f.genre,f.style,f.city,f.public,f.cover,
                    c.voter_id=:uid AS mine,CASE WHEN c.voter_id=:uid OR f.artist_id=:uid THEN c.playback_session_id
                         END AS playback_session_id,
                    c.playback_session_id AS fixed_playback,c.voter_id AS fixed_voter,c.comment_hash AS fixed_comment,
                    e.value
                FROM filtered f JOIN playback_sessions p USING(track_version_id)
                JOIN feedback_comments c USING(playback_session_id)
                LEFT JOIN LATERAL (
                    SELECT x.value FROM {rating_source(db)} x
                    WHERE x.active AND x.voter_id=c.voter_id AND x.playback_session_id=c.playback_session_id
                      AND x.comment_hash=c.comment_hash AND x.created_at<=:as_of AND x.value IS NOT NULL
                    ORDER BY x.created_at DESC,x.request_id DESC LIMIT 1
                ) e ON true
                WHERE (CAST(:track AS uuid) IS NULL OR f.track_id=:track)
                  AND (CAST(:version AS text) IS NULL OR f.track_version_id=:version)
                  AND c.created_at<=:as_of AND (CAST(:since AS timestamptz) IS NULL OR c.created_at>=:since)
                  AND CASE :scope WHEN 'given' THEN c.voter_id=:uid WHEN 'received' THEN f.artist_id=:uid ELSE true END
                  AND CASE :kind WHEN 'like' THEN e.value=1 WHEN 'dislike' THEN e.value=-1
                    WHEN 'comment' THEN e.value IS NULL ELSE true END
            )
            SELECT id,comment,created_at,aired_at,station_id,track_id,track_version_id,title,artist_name,genre,style,
                city,public,cover,mine,playback_session_id,value FROM entries
            WHERE CAST(:before AS text) IS NULL OR (created_at,fixed_playback,fixed_voter,fixed_comment) <
                  (SELECT created_at,fixed_playback,fixed_voter,fixed_comment FROM entries WHERE id=:before)
            ORDER BY created_at DESC,fixed_playback DESC,fixed_voter DESC,fixed_comment DESC LIMIT :limit
        """), params).mappings().all()
        return {"items": ai_labels.decorate(db,[safe_review(row) for row in rows[:PAGE]]),
                "next": rows[PAGE - 1].id if len(rows) > PAGE else None, **frame, "time_zone": zone}
