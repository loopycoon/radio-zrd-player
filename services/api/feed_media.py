"""Music cards in the feed are references, resolved under current visibility on each read."""
from collections import defaultdict
from typing import Literal
from uuid import UUID

from fastapi import HTTPException
from pydantic import Field, model_validator

from . import library, listeners
from .publication_read import published
from .settings import current
from .studio import Fields, Labels

Kind = Literal["track", "release", "playlist"]
KINDS = ("track", "release", "playlist")
PAGE = 16


class Attachments(Fields):
    track: Labels = Field(default_factory=list)
    release: Labels = Field(default_factory=list)
    playlist: Labels = Field(default_factory=list)

    @model_validator(mode="after")
    def identifiers(self):
        for kind in KINDS:
            for raw in getattr(self,kind):
                if str(UUID(raw)) != raw:
                    raise ValueError("invalid_attachment")
        return self

    def selected(self):
        return self.model_dump(exclude_defaults=True)


def _catalogue(db, kind, bounded):
    if kind == "track":
        return f"""
            WITH available AS ({library.latest(editorial=bounded)}), media AS (
                {library.MEDIA} WHERE v.visible
            )
            SELECT track_id AS id,title,artist,artist_id,cover,used_ai,genre,style,
                   track_version_id AS version,audio_url
            FROM media
        """
    if kind == "release":
        # Resolve only public audio, including when the reader owns a hidden track.
        return """
            SELECT r.id,r.title,coalesce(a.name,'') AS artist,r.owner_id AS artist_id,
                   art.id::text AS cover,ai.used_ai,r.genre,r.style,r.links,r.release_date,
                   v.track_version_id AS version,
                   CASE WHEN v.preview_allowed AND v.telegram_file_id IS NOT NULL
                     AND v.track_version_id ~ '^[a-zA-Z0-9-]{1,128}$'
                     THEN '/api/v1/music/audio/'||v.track_version_id END AS audio_url
            FROM releases r
            LEFT JOIN artist_profiles a ON a.user_id=r.owner_id
            LEFT JOIN zrd_extensions.release_tracklists x ON x.release_id=r.id AND x.owner_id=r.owner_id
            LEFT JOIN zrd_extensions.artwork art ON art.id=x.cover AND art.owner_id=r.owner_id
                   AND art.kind='cover' AND art.state='ready'
            LEFT JOIN track_versions v ON v.track_version_id=r.track_version_id AND v.owner_id=r.owner_id
                AND v.approved_at IS NOT NULL AND v.withdrawn_at IS NULL
                AND EXISTS(SELECT FROM tracks t WHERE t.id=v.track_id AND t.visible AND t.owner_id=r.owner_id)
            LEFT JOIN zrd_extensions.track_ai ai ON ai.track_version_id=v.track_version_id
            WHERE r.visible
        """
    return f"""
        WITH authors AS ({listeners._visible(db,for_authors=True)})
        SELECT p.id,p.name AS title,coalesce(a.name,'Слушатель') AS artist,
               CASE WHEN EXISTS (
                   SELECT FROM zrd_extensions.playlist_art_rights r
                   JOIN zrd_extensions.artwork art ON art.id=r.artwork_id AND art.sha256=r.sha256
                   WHERE r.playlist_id=p.id AND r.owner_id=p.owner_id AND r.artwork_id=p.cover
                       AND art.owner_id=p.owner_id AND art.kind='cover' AND art.state='ready'
               ) THEN p.cover::text END AS cover
        FROM zrd_extensions.playlists p
        JOIN zrd_extensions.playlist_visibility pv ON pv.playlist_id=p.id AND pv.is_public
        LEFT JOIN authors a ON a.author_id=p.owner_id
    """


def cards(db, uid, kind, *, ids=None, query="", offset=0):
    sql=_catalogue(db,kind,ids is not None)
    match = listeners.lower_ru("concat_ws(' ',title,artist)")
    condition = "id=ANY(CAST(:ids AS uuid[]))" if ids is not None else f"strpos({match},:q)>0"
    paging = "" if ids is not None else "ORDER BY title,id LIMIT :page OFFSET :offset"
    return db.execute(published(db,f"""
        SELECT :kind AS kind,record.* FROM ({sql}) record WHERE {condition} {paging}
    """),dict(uid=uid,kind=kind,ids=ids,q=query.lower().strip(),page=PAGE+1,offset=offset)).mappings().all()


def resolve(db, uid, selections):
    # At most one query per media type per page, regardless of repeated links.
    ids=defaultdict(set)
    for selection in selections:
        for kind,keys in selection.items():
            ids[kind].update(keys)
    if not ids or not current(db).settings["feature_flags"].get("artist_music", True):
        return {}
    return {(kind,str(row.id)):row for kind in KINDS if ids[kind]
            for row in cards(db,uid,kind,ids=list(ids[kind]))}


def require_public(db, uid, selected):
    if len(resolve(db,uid,[selected])) != sum(len(v) for v in selected.values()):
        raise HTTPException(422,"attachment_unavailable")


def decorate(db, uid, rows):
    available=resolve(db,uid,[r.attachments for r in rows])
    result=[]
    for row in rows:
        visible=[available[kind,key] for kind,keys in row.attachments.items()
                 for key in keys if (kind,key) in available]
        result.append({**row,"attachments":visible,"photo_url":listeners.telegram_photo(row.photo_url)})
    return result
