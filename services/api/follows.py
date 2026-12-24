"""Personal views over community_follows and the existing stats31 activity journal.

The historic 'artist' key stores a *user* UUID. Listener handles are resolved server-side.
An account's subscriptions therefore survive adding or hiding a professional profile.
"""
import re
from typing import Literal

from fastapi import Depends, HTTPException, Query, Response
from sqlalchemy import text

from . import listeners

PAGE = 30
Audience = Literal["following", "followers", "history"]
MEMBERS = "zrd_extensions.community_follows"


def listener_target(db, viewer, handle, enabled):
    """Accept only public listener handles. A saved subscription can always be revoked."""
    if not re.fullmatch("[a-f0-9]{64}", handle):
        raise HTTPException(422, "invalid_body")
    args = {"uid": viewer, "handle": handle}
    if not enabled:
        return db.scalar(text(f"""
            SELECT f.subject FROM {MEMBERS} f
            WHERE f.user_id=:uid AND f.kind='artist'
              AND encode(sha256(uuid_send(f.subject::uuid)),'hex')=:handle
        """), args)
    if not listeners.installed(db):
        raise HTTPException(503, "community_unavailable")
    target = db.scalar(text(f"""
        SELECT p.author_id::text FROM ({listeners._visible(db, for_authors=True)}) p
        WHERE p.kind='listener' AND p.id=:handle AND NOT p.mine
    """), args)
    if not target:
        raise HTTPException(404, "not_found")
    return target


def subscriber_projection(db):
    """Each event retains its existing key. A private subscriber has no name or route."""
    if not listeners.installed(db):
        return "NULL::text", "", "'Новая подписка на вас'"
    source = listeners._visible(db, for_authors=True)
    return ("person.id", f"LEFT JOIN ({source}) person ON person.author_id=f.user_id",
            "coalesce(person.name,'Новая подписка на вас')")


def _source(tab):
    if tab == "history":
        return """
            SELECT e.subject::text AS person, e.kind AS action, e.stamp
            FROM zrd_extensions.stats_events e
            WHERE e.actor=:uid AND e.scope='account' AND e.kind IN ('follow','unfollow')
        """
    if tab == "followers":
        return f"""
            SELECT f.user_id::text AS person, 'subscriber' AS action, f.created_at AS stamp
            FROM {MEMBERS} f WHERE f.kind='artist' AND f.subject=CAST(:uid AS text)
        """
    return f"""
        SELECT f.subject AS person, 'follow' AS action, f.created_at AS stamp
        FROM {MEMBERS} f WHERE f.kind='artist' AND f.user_id=:uid
    """


def attach(api, connection, participant):
    @api.get("/community/subscriptions")
    def subscriptions(response: Response, tab: Audience = "following", offset: int = Query(0, ge=0, le=2**31-1),
                      focus: str | None = Query(None, pattern=r"^(?:[a-f0-9-]{36}|[a-f0-9]{64})$"),
                      user=Depends(participant), db=Depends(connection)):
        response.headers["Cache-Control"] = "private, no-store"
        if not listeners.installed(db):
            raise HTTPException(503, "community_unavailable")
        if tab == "history" and not db.scalar(text("SELECT to_regclass('zrd_extensions.stats_events')")):
            raise HTTPException(503, "history_unavailable")
        # Filter out hidden profiles before counting or applying pagination. Only the public
        # handle can cross this boundary; never return ledger keys or a Telegram identity.
        rows = db.execute(text(f"""
            WITH visible AS ({listeners._visible(db, for_authors=True)}), changes AS ({_source(tab)})
            SELECT p.id,p.kind,p.name,p.avatar,p.photo_url,c.stamp,c.action,
                EXISTS(SELECT FROM {MEMBERS} f WHERE f.user_id=:uid AND f.kind='artist'
                       AND f.subject=c.person) AS following
            FROM changes c JOIN visible p ON c.person=p.author_id::text
            WHERE NOT p.mine AND (CAST(:focus AS text) IS NULL OR p.id=:focus)
            ORDER BY c.stamp DESC,p.id,c.action LIMIT :take OFFSET :offset
        """), {"uid": user.id, "take": PAGE+1, "offset": offset, "focus": focus}).mappings().all()
        items = [{**row, "photo_url": listeners.telegram_photo(row.photo_url)} for row in rows[:PAGE]]
        return {"items": items, "next": offset + PAGE if len(rows)>PAGE else None}
