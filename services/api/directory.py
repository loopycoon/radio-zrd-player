"""Staff-only projection. Signed Telegram identity never becomes a public artist alias."""

import unicodedata
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import text

from .auth import FRESHNESS

PAGE_SIZE = 25
SORT = {
    "registered_desc": "created_at DESC, id",
    "registered_asc": "created_at, id",
    "activity_desc": "last_activity_at DESC NULLS LAST, id",
    "activity_asc": "last_activity_at ASC NULLS LAST, id",
}


class DirectoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str = Field(default="", max_length=128)
    role: Literal["user", "moderator", "admin"] | None = None
    sort: Literal["registered_desc", "registered_asc", "activity_desc", "activity_asc"] = "registered_desc"
    page: int = Field(default=1, strict=True, ge=1, lt=2**31)

    @field_validator("q")
    @classmethod
    def normalize(cls, value):
        if any(unicodedata.category(c) in {"Cc", "Cs"} for c in value):
            raise ValueError("invalid query")
        return unicodedata.normalize("NFC", " ".join(value.split())).lower()


def installed(db):
    return db.scalar(text("""
        SELECT to_regclass('zrd_extensions.directory_pending') IS NOT NULL
           AND to_regclass('zrd_extensions.account_directory') IS NOT NULL
    """))


def remember(db, identity, digest):
    """Keep only signed labels until the challenge is redeemed or expires."""
    if not installed(db):
        return
    db.execute(text("DELETE FROM zrd_extensions.directory_pending WHERE expires_at<=clock_timestamp()"))
    photo = db.scalar(text("SELECT to_regclass('zrd_extensions.listener_profiles') IS NOT NULL"))
    db.execute(text(f"""
        INSERT INTO zrd_extensions.directory_pending
            (digest,signed_at,expires_at,first_name,last_name,username{",photo_url" if photo else ""})
        SELECT digest,:stamp,expires_at,:first,:last,:username{",:photo" if photo else ""} FROM membership_checks
        WHERE digest=:digest AND telegram_id=:uid
    """), {"stamp":identity.valid_until-FRESHNESS, "first":identity.first_name, "last":identity.last_name,
           "username":identity.username, "photo":identity.photo_url, "digest":digest, "uid":identity.telegram_id})


def record_membership(db, uid, confirmed, *, challenge=None):
    """No entry for unknown people. An outage is not proof of leaving a channel."""
    if type(confirmed) is not bool or not installed(db):
        return
    args = {"uid":uid, "confirmed":confirmed, "login":challenge is not None}
    db.execute(text("""
        INSERT INTO zrd_extensions.account_directory AS d
            (user_id,last_login_at,membership_confirmed,membership_checked_at,checked_config)
        SELECT u.id,CASE WHEN :login THEN statement_timestamp() END,
               :confirmed,statement_timestamp(),h.current_id
        FROM users u CROSS JOIN config_head h WHERE u.telegram_id=:uid
        ON CONFLICT (user_id) DO UPDATE SET
            last_login_at=GREATEST(d.last_login_at,excluded.last_login_at),
            membership_confirmed=excluded.membership_confirmed,
            membership_checked_at=excluded.membership_checked_at,
            checked_config=excluded.checked_config
        WHERE d.membership_checked_at<=excluded.membership_checked_at
    """), args)
    if challenge is not None:
        # A previous challenge can be redeemed after a newer account launch.
        # Absence of username in the latest signed profile explicitly clears it.
        photo = db.scalar(text("SELECT to_regclass('zrd_extensions.listener_profiles') IS NOT NULL"))
        db.execute(text(f"""
            WITH redeemed AS (
                DELETE FROM zrd_extensions.directory_pending WHERE digest=:digest
                RETURNING signed_at,captured_at,first_name,last_name,username{",photo_url" if photo else ""}
            )
            UPDATE zrd_extensions.account_directory d
            SET first_name=r.first_name,last_name=r.last_name,username=r.username,
                {"photo_url=r.photo_url,photo_captured_at=r.captured_at," if photo else ""}
                signed_at=r.signed_at,captured_at=r.captured_at
            FROM redeemed r, users u
            WHERE u.telegram_id=:uid AND d.user_id=u.id AND
                  (d.signed_at IS NULL OR (d.signed_at,d.captured_at)<(r.signed_at,r.captured_at))
        """), {"uid":uid,"digest":challenge})


def _projection(db):
    # Support the old API slot's database and isolated core-only installations.
    # Never infer an activity time from registration or a membership from a session.
    has_directory, has_community, has_studio = db.execute(text("""
        SELECT to_regclass('zrd_extensions.account_directory') IS NOT NULL,
               to_regclass('zrd_extensions.community_profiles') IS NOT NULL,
               to_regclass('zrd_extensions.artist_details') IS NOT NULL
    """)).one()
    fields = """
        NULL::text AS first_name,NULL::text AS last_name,NULL::text AS username,
        NULL::timestamptz AS last_activity_at,NULL::boolean AS membership_confirmed,
        NULL::timestamptz AS membership_checked_at
    """
    tables = ""
    if has_directory:
        fields = """
            d.first_name,d.last_name,d.username,d.last_login_at AS last_activity_at,
            CASE WHEN old.settings->'membership'=cur.settings->'membership'
                 THEN d.membership_confirmed END AS membership_confirmed,
            CASE WHEN old.settings->'membership'=cur.settings->'membership'
                 THEN d.membership_checked_at END AS membership_checked_at
        """
        tables = """
            LEFT JOIN zrd_extensions.account_directory d ON d.user_id=u.id
            LEFT JOIN config_versions old ON old.id=d.checked_config
            JOIN config_head h ON true JOIN config_versions cur ON cur.id=h.current_id
        """
    if has_community:
        tables += " LEFT JOIN zrd_extensions.community_profiles cp ON cp.user_id=u.id"
    tables += " LEFT JOIN artist_profiles a ON a.user_id=u.id AND :music"
    if has_community:
        tables += " AND COALESCE(cp.discoverable,true)"
        if db.scalar(text("SELECT to_regclass('zrd_extensions.artist_pages') IS NOT NULL")):
            tables += """ AND NOT EXISTS(SELECT FROM zrd_extensions.artist_pages ap
                                            WHERE ap.user_id=u.id AND ap.hidden)"""
    fields += ",a.name AS artist_name, a.user_id AS profile_id"
    if has_studio:
        fields += """
            ,CASE WHEN ad.info->'public_city'='true'::jsonb THEN c.canonical_name END AS city,
            art.id AS avatar
        """
        tables += """
            LEFT JOIN zrd_extensions.artist_details ad ON ad.user_id=a.user_id
            LEFT JOIN cities c ON c.id=u.city_id AND c.active
            LEFT JOIN zrd_extensions.artwork art ON art.id=ad.avatar AND art.kind='avatar'
                AND art.owner_id=a.user_id AND art.state='ready'
        """
    else:
        fields += ",NULL::text AS city,NULL::uuid AS avatar"
    return fields, tables


def users(db, actor, query, delegable, *, legacy=False, after=None):
    from .settings import current

    owner = actor.role == "owner"
    if query.role == "admin" and not owner:
        raise HTTPException(403,"forbidden")
    q = query.q
    args = {"actor":actor.id, "owner":owner, "role":query.role, "after":after,
            "music":current(db).settings["feature_flags"].get("artist_music",True),
            "limit":51 if legacy else PAGE_SIZE, "offset":0 if legacy else (query.page-1)*PAGE_SIZE,
            "q":q.removeprefix("@"), "username_only":q.startswith("@"),
            "numeric":q.isascii() and q.isdecimal()}
    fields, tables = _projection(db)
    order = "id" if legacy else SORT[query.sort]
    # Use literal substring search (no wildcard expansion). Explicit Russian case
    # folding also works on databases initialized with the plain C locale.
    rows = db.execute(text(f"""
        WITH permitted AS (
            SELECT u.id,u.role,u.access_revision,u.created_at,u.telegram_id::text AS telegram_id,
                   CASE WHEN u.city_id IS NULL THEN 'onboarding' ELSE 'registered' END AS account_status,
                   {fields}
            FROM users u {tables}
            WHERE u.id<>:actor AND u.role<>'owner' AND (:owner OR u.role IN ('user','moderator'))
              AND (CAST(:role AS text) IS NULL OR u.role=:role)
              AND (CAST(:after AS uuid) IS NULL OR u.id>:after)
        ), found AS (
            SELECT * FROM permitted
            WHERE CASE
                WHEN :numeric THEN telegram_id=:q
                WHEN :username_only THEN :q<>'' AND strpos(lower(username),:q)>0
                WHEN :q='' THEN true
                ELSE strpos(lower(username),:q)>0 OR strpos(lower(translate(
                    concat_ws(' ',first_name,last_name,artist_name),
                    'АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ',
                    'абвгдеёжзийклмнопрстуфхцчшщъыьэюя')), :q)>0
            END
        ), page AS (
            SELECT * FROM found ORDER BY {order} LIMIT :limit OFFSET :offset
        ), grants AS (
            SELECT g.grantee_id, array_agg(g.capability) AS permissions
            FROM role_grants g JOIN page p ON p.id=g.grantee_id
            WHERE revoked_at IS NULL GROUP BY g.grantee_id
        ), totals AS (
            SELECT t.owner_id,count(DISTINCT t.id) AS uploaded,
                   count(DISTINCT t.id) FILTER(WHERE v.approved_at IS NOT NULL
                                               AND v.withdrawn_at IS NULL) AS approved
            FROM page p JOIN tracks t ON t.owner_id=p.id AND t.visible
            JOIN track_versions v ON v.track_id=t.id AND v.owner_id=t.owner_id
            GROUP BY t.owner_id
        ), cards AS (
            SELECT p.*,g.permissions, COALESCE(n.uploaded,0) AS uploaded_tracks,
                   COALESCE(n.approved,0) AS approved_tracks
            FROM page p LEFT JOIN grants g ON g.grantee_id=p.id LEFT JOIN totals n ON n.owner_id=p.id
        )
        SELECT cards.*,summary.total FROM (SELECT count(*) AS total FROM found) summary
        LEFT JOIN cards ON true ORDER BY {order}
    """), args).mappings().all()
    total = rows[0].total
    items = []
    for row in rows:
        if row.id is None:
            continue
        data = dict(row)
        data.pop("total")
        data["grants"] = sorted(set(data.pop("permissions") or ()) & delegable)
        items.append(data)
    if legacy:
        return {"items":items[:50],"next_cursor":items[49]["id"] if len(items)>50 else None}
    return {"items":items,"total":total,"page":query.page,"page_size":PAGE_SIZE,
            "has_more":query.page*PAGE_SIZE < total}


def history(db, actor, uid, page, delegable):
    owner = actor.role == "owner"
    permitted = db.scalar(text("""
        SELECT true FROM users WHERE id=:uid AND id<>:actor AND role<>'owner'
            AND (:owner OR role IN ('user','moderator')) FOR SHARE
    """), {"actor":actor.id,"uid":uid,"owner":owner})
    if not permitted:
        raise HTTPException(403,"forbidden")
    # A limited history is not the Owner audit log. Neither the actor nor reason
    # nor a change involving a hidden staff role may leak to an Admin.
    rows = db.execute(text("""
        SELECT id,created_at,diff->'role'->>0 AS from_role,diff->'role'->>1 AS to_role,
               CASE WHEN :owner THEN reason END AS reason,diff->'grants'->0 AS grants
        FROM audit_log
        WHERE target_id=:uid AND action IN ('role.changed','role.initial')
          AND (:owner OR (diff->'role'->>0 IN ('user','moderator')
                      AND diff->'role'->>1 IN ('user','moderator')))
        ORDER BY created_at DESC,id DESC LIMIT :limit OFFSET :offset
    """), {"uid":uid,"owner":owner,"limit":PAGE_SIZE+1,"offset":(page-1)*PAGE_SIZE}).mappings().all()
    entries = []
    for row in rows[:PAGE_SIZE]:
        data = dict(row)
        data["revoked_grants"] = sorted(set(data.pop("grants") or ()) & delegable)
        entries.append(data)
    return {"items":entries,"has_more":len(rows)>PAGE_SIZE}
