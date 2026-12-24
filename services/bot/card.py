"""Build a test airing card from a real source event. No delivery side effects."""

import re
from dataclasses import dataclass

from services.radio.probe import Airing


@dataclass(frozen=True)
class Card:
    airing_id: str
    version_id: str
    station_sequence: int
    title: str
    artist: str
    genre: str
    style: str
    city: str | None
    city_public: bool
    description: str | None
    feedback_request: str | None
    likes: int
    dislikes: int
    artwork_ref: str | None = None

    def preview(self, event: Airing, bot_username: str) -> dict:
        if (
            (self.airing_id, self.version_id, self.station_sequence)
            != (event.airing_id, event.version_id, event.sequence)
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", self.airing_id)
            or not re.fullmatch(r"[a-zA-Z0-9_]{1,32}", bot_username)
            or event.server_start_at.utcoffset() is None
            or event.sequence < 1
        ):
            raise ValueError("invalid_airing")
        if not all(value.strip() for value in (self.artist, self.title, self.genre, self.style)):
            raise ValueError("incomplete_metadata")
        if any(type(n) is not int or n < 0 for n in (self.likes, self.dislikes)):
            raise ValueError("unknown_rating")

        def single_line(value: str) -> str:
            return " ".join(value.split())

        lines = [
            f"{single_line(self.artist)} — {single_line(self.title)}",
            f"{single_line(self.genre)} / {single_line(self.style)}",
        ]
        if self.city_public is True and self.city:
            lines.append(single_line(self.city))
        if self.description:
            lines.append(single_line(self.description))
        if self.feedback_request:
            lines.append(f"Автор просит отзыв · {single_line(self.feedback_request)}")
        lines.append(f"За {self.likes} · Против {self.dislikes}")
        text = "\n".join(lines)
        if len(text) > (1024 if self.artwork_ref else 4096):
            raise ValueError("card_too_long")
        return {
            "text": text,
            "launch_url": f"https://t.me/{bot_username}?startapp={self.airing_id}",
            "has_artwork": bool(self.artwork_ref),
            "airing_id": event.airing_id,
            "version_id": event.version_id,
            "started_at": event.server_start_at.isoformat(),
        }
