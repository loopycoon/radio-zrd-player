"""Metadata search over the existing on-demand library. No broadcast queue or permissions writes."""
import re
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, model_validator
from sqlalchemy import text

from . import listeners, releases, station_catalog, studio
from .listeners import lower_ru
from .publication_read import published

Term = Annotated[str, StringConstraints(strip_whitespace=True, max_length=120,
                                        pattern=r"^[^\x00-\x1f\x7f]*$")]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    q: Term = ""
    genre: Term = ""
    style: Term = ""
    ai: Literal["all", "yes", "no", "unknown"] = "all"
    order: Literal["recent", "oldest", "title", "artist", "tempo"] = "recent"
    playable: StrictBool = False
    genres: studio.Labels = []
    styles: studio.Labels = []
    subgenres: studio.Labels = []
    keywords: studio.Labels = []
    title: Term = ""
    artist: Term = ""
    album: Term = ""
    description: Term = ""
    city: Term = ""
    key: Term = ""
    minimum: studio.Tempo | None = None
    maximum: studio.Tempo | None = None
    instrumental: StrictBool | None = None
    year: int | None = Field(default=None, strict=True, ge=1000, le=9999)
    station: Literal["main", "release", "ai"] | None = None

    @model_validator(mode="after")
    def bounds(self):
        if self.minimum is not None and self.maximum is not None and self.maximum < self.minimum:
            raise ValueError("tempo_range")
        return self


def writable(db):
    return bool(db.scalar(text("""
        SELECT EXISTS(SELECT FROM pg_attribute WHERE attrelid=to_regclass('zrd_extensions.preferences')
            AND attname='library_filters' AND NOT attisdropped)
    """)))


def options(db, uid, latest):
    can_save = writable(db)
    saved = db.scalar(text("""
        SELECT library_filters FROM zrd_extensions.preferences WHERE user_id=:uid
    """), {"uid": uid}) if can_save else None
    vocabulary = studio.vocabulary(db)
    # The selectors must also find historical metadata outside today's upload vocabulary.
    rows = db.execute(published(db, f"""
        WITH available AS ({latest}),
        metadata AS (
            SELECT v.genre,v.style,d.details
            FROM available v LEFT JOIN live_uploads u ON u.track_version_id=v.track_version_id
                AND u.owner_id=v.owner_id AND u.track_id=v.track_id AND u.status='approved'
            LEFT JOIN zrd_extensions.upload_details d ON d.upload_id=u.upload_id
        )
        SELECT kind,label FROM (
            SELECT 'genres' AS kind,genre AS label FROM metadata
            UNION SELECT 'styles',style FROM metadata
            UNION SELECT 'genres',jsonb_array_elements_text(details->'genres') FROM metadata
            UNION SELECT 'styles',jsonb_array_elements_text(details->'styles') FROM metadata
            UNION SELECT 'subgenres',jsonb_array_elements_text(details->'subgenres') FROM metadata
            UNION SELECT 'keywords',jsonb_array_elements_text(details->'tags') FROM metadata
        ) AS labels
        WHERE length(label) BETWEEN 1 AND 80 ORDER BY kind,lower(label) LIMIT 3000
    """), {"uid":uid})
    values = {name:dict.fromkeys(vocabulary.get(name, []))
              for name in ("genres","styles","subgenres","keywords")}
    for kind, label in rows:
        values[kind][label] = None
    return {**{k:list(v) for k,v in values.items()}, "keys":studio.KEYS, "saving":can_save,
            "filters": Filters.model_validate(saved or {}).model_dump(exclude_defaults=True)}


def save(db, uid, body):
    if not writable(db):
        raise HTTPException(503,"library_unavailable")
    db.execute(text("""
        INSERT INTO zrd_extensions.preferences(user_id,library_filters)
        VALUES(:uid,CAST(:filters AS jsonb))
        ON CONFLICT(user_id) DO UPDATE SET library_filters=EXCLUDED.library_filters
    """), {"uid":uid, "filters":body.model_dump_json(exclude_defaults=True)})
    return {"saved":True}


def projection(db):
    # Match only the exact version on visible releases. No lookup by an artist's private city,
    # the free-form upload city, a draft, a hidden artist page or the title of a recording.
    entries = ""
    if releases.available(db):
        entries = """ OR (r.kind IN ('album','ep') AND EXISTS(
            SELECT FROM zrd_extensions.release_tracklists rl
            WHERE rl.release_id=r.id AND rl.owner_id=r.owner_id
                AND rl.entries @> jsonb_build_array(jsonb_build_object('track_version_id',v.track_version_id))
        ))"""
    labels = """
        routing.category,
        coalesce(nullif(d.details->>'album',''),album.titles[1]) AS album,
        coalesce(left(d.details->>'release_date',4),album.years[1]) AS release_year,
        d.details->'instrumental' AS instrumental,d.details->'tags' AS keywords,
        d.details->>'description' AS description,person.city AS city,
    """
    joins = f"""
        CROSS JOIN LATERAL (
            SELECT CASE WHEN ai.used_ai THEN 'ai' WHEN {station_catalog.released(db)} THEN 'release'
                        ELSE 'main' END AS category
        ) routing
        LEFT JOIN ({listeners._visible(db, for_authors=True)}) person
            ON person.author_id=v.owner_id AND person.kind='artist'
        LEFT JOIN LATERAL (
            SELECT array_agg(r.title ORDER BY r.release_date DESC,r.id) AS titles,
                array_agg(left(r.release_date::text,4) ORDER BY r.release_date DESC,r.id) AS years
            FROM releases r WHERE r.visible AND r.owner_id=v.owner_id
              AND (r.track_version_id=v.track_version_id {entries})
        ) album ON true
    """
    return labels, joins


def criteria(body):
    tests = ["(v.visible OR :mine)"]
    params = {}
    fields = {
        "title":"v.title", "artist":"concat_ws(' ',u.artist,a.name)",
        "album":"concat_ws(' ',d.details->>'album',array_to_string(album.titles,' '))",
        "genre":"concat_ws(' ',v.genre,d.details->>'genres')",
        "style":"concat_ws(' ',v.style,d.details->>'styles',d.details->>'subgenres')",
        "description":"d.details->>'description'", "city":"person.city",
    }
    for field, column in fields.items():
        value = getattr(body,field)
        if value:
            tests.append(f"strpos({lower_ru(column)},:{field})>0")
            params[field] = value.lower()
    if body.key:
        tests.append(lower_ru("coalesce(d.details->>'key',v.key)")+"=:musical_key")
        params["musical_key"] = body.key.lower()
    if body.year:
        tests.append("(left(d.details->>'release_date',4)=:year OR :year=ANY(album.years))")
        params["year"] = str(body.year)
    if body.instrumental is not None:
        tests.append("d.details->'instrumental'=to_jsonb(CAST(:instrumental AS boolean))")
        params["instrumental"] = body.instrumental
    if body.station:
        tests.append("routing.category=:station")
        params["station"] = body.station
    if body.ai != "all":
        tests.append({"yes":"ai.used_ai","no":"NOT ai.used_ai","unknown":"ai.used_ai IS NULL"}[body.ai])
    if body.playable:
        tests.append("(v.preview_allowed AND v.stored AND v.track_version_id ~ '^[a-zA-Z0-9-]{1,128}$')")
    for name, op in (("minimum",">="),("maximum","<=")):
        if (value:=getattr(body,name)) is not None:
            tests.append(f"v.bpm{op}:{name}")
            params[name] = value
    for field, column in (("genres","genre"),("styles","style"),("subgenres",None),("keywords",None)):
        choices = getattr(body,field)
        if not choices:
            continue
        params[field] = [x.lower() for x in choices]
        values = f"CAST(:{field} AS text[])"
        alternate = f"{lower_ru('v.'+column)}=ANY({values}) OR " if column else ""
        key = "tags" if field=="keywords" else field
        tests.append(f"""({alternate}EXISTS(
            SELECT FROM jsonb_array_elements_text(d.details->'{key}') tag(label)
            WHERE {lower_ru('tag.label')}=ANY({values})))""")
    if body.q:
        tempo = re.fullmatch(r"(\d{1,3})(?:\s*[-–—]\s*(\d{1,3}))?\s*bpm",body.q,re.I)
        if tempo:
            tests.append("v.bpm BETWEEN :b1 AND :b2")
            params.update(b1=int(tempo[1]), b2=int(tempo[2] or tempo[1]))
        else:
            query = ("concat_ws(' ',"+",".join(fields.values())+
                     ", d.details->>'tags',d.details->>'keywords',v.key,v.bpm,"
                     "d.details->>'key',left(d.details->>'release_date',4),array_to_string(album.years,' '))")
            tests.append(f"""NOT EXISTS(SELECT FROM unnest(CAST(:terms AS text[])) words(term)
                WHERE strpos({lower_ru(query)},term)=0)""")
            params["terms"] = body.q.lower().split()
    return " AND ".join(tests), params
