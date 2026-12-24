"""Account-scoped player preferences. This module never opens an audio stream."""

from typing import Annotated, Literal

from fastapi import Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints
from sqlalchemy import text

Station = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_-]{1,128}$")]


class PlayerPreferences(BaseModel):
    model_config = ConfigDict(extra="forbid")

    station_id: Station | None = None
    volume: int = Field(default=15, strict=True, ge=0, le=100)
    visualization: Literal["off", "spectrum"] = "off"
    autoplay: StrictBool = True


def _available(db):
    if not db.scalar(text("SELECT to_regclass('zrd_extensions.player_preferences') IS NOT NULL")):
        raise HTTPException(503, "player_preferences_unavailable")


def _read(db, uid):
    row = db.execute(text("""
        SELECT station_id,volume,visualization,autoplay
        FROM zrd_extensions.player_preferences WHERE user_id=:uid
    """), {"uid": uid}).mappings().first()
    return PlayerPreferences(**row) if row else PlayerPreferences()


def attach(api, connection, listener):
    @api.get("/radio/player-preferences")
    def preferences(user=Depends(listener), db=Depends(connection)):
        _available(db)
        return _read(db, user.id)

    @api.patch("/radio/player-preferences")
    def amend(body: PlayerPreferences, user=Depends(listener), db=Depends(connection)):
        _available(db)
        changes = body.model_dump(exclude_unset=True)
        station = changes.get("station_id")
        if station is not None and station != "main" and not db.scalar(text("""
            SELECT EXISTS (SELECT FROM playback_sessions WHERE station_id=:station
                           AND created_at<=clock_timestamp())
        """), {"station": station}):
            raise HTTPException(422, "unknown_station")
        if not changes:
            return _read(db, user.id)
        db.execute(text("""
            INSERT INTO zrd_extensions.player_preferences(user_id) VALUES (:uid) ON CONFLICT DO NOTHING
        """), {"uid": user.id})
        fields = ", ".join(f"{key}=:{key}" for key in PlayerPreferences.model_fields if key in changes)
        row = db.execute(text(f"""
            UPDATE zrd_extensions.player_preferences SET {fields} WHERE user_id=:uid
            RETURNING station_id,volume,visualization,autoplay
        """), {"uid": user.id, **changes}).mappings().one()
        return PlayerPreferences(**row)
