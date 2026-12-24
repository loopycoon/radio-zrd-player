"""Telegram Mini App HMAC and short-lived opaque credentials."""

import hashlib
import hmac
import json
import re
import time
import unicodedata
from dataclasses import dataclass, field
from urllib.parse import parse_qsl

FRESHNESS = 300
SESSION_TTL = 900


@dataclass(frozen=True)
class Identity:
    telegram_id: int
    replay_id: str
    valid_until: int
    first_name: str | None = field(default=None, repr=False)
    last_name: str | None = field(default=None, repr=False)
    username: str | None = field(default=None, repr=False)
    photo_url: str | None = field(default=None, repr=False)


def telegram_photo(url):
    """Accept only a signed Telegram avatar, never an arbitrary remote image or bot URL."""
    if isinstance(url, str) and len(url) <= 1024 and re.fullmatch(
        r"https://(?:t\.me/i/userpic/(?:[0-9]+/)?|cdn[0-9]*\.(?:telesco\.pe|telegram-cdn\.org)/file/)"
        r"[A-Za-z0-9_-]+(?:\.(?:jpeg|jpg|svg|png|webp))?", url,
    ):
        return url
    return None


def _label(value):
    """Whitelisted display data only. Do not retain links, contact data or raw JSON."""
    if not isinstance(value, str):
        return None
    clean = "".join(c for c in value if unicodedata.category(c) not in {"Cc", "Cf", "Cs"})
    return unicodedata.normalize("NFC", " ".join(clean.split()))[:256] or None


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def authenticate(raw: str, token: str, now: int | None = None) -> Identity:
    now = int(time.time()) if now is None else now
    if not token or len(raw) > 16384 or re.search(r"%(?![0-9A-Fa-f]{2})", raw):
        raise ValueError
    fields = unique_object(parse_qsl(
        raw, strict_parsing=True, errors="strict", keep_blank_values=True, max_num_fields=40
    ))
    claimed = fields.pop("hash", "")
    if not re.fullmatch("[0-9a-f]{64}", claimed):
        raise ValueError
    if any(not re.fullmatch("[a-zA-Z0-9_]+", k) or re.search(r"[\r\n\x00]", v)
           for k, v in fields.items()):
        raise ValueError
    payload = "\n".join(f"{key}={value}" for key, value in sorted(fields.items()))
    secret = hmac.digest(b"WebAppData", token.encode(), "sha256")
    expected = hmac.digest(secret, payload.encode(), "sha256").hex()
    if not hmac.compare_digest(claimed, expected):
        raise ValueError
    stamp = fields.get("auth_date", "")
    if not re.fullmatch("[0-9]{1,12}", stamp) or not 0 <= now - int(stamp) < FRESHNESS:
        raise ValueError
    try:
        user = json.loads(fields.get("user", ""), object_pairs_hook=unique_object)
    except RecursionError:
        raise ValueError from None
    uid = user.get("id") if isinstance(user, dict) else None
    if type(uid) is not int or not 0 < uid < 2**52 or user.get("is_bot"):
        raise ValueError
    # Canonical signed content, independent of URL encoding and field order.
    username = user.get("username")
    if not isinstance(username, str) or not re.fullmatch(r"[a-zA-Z0-9_]{1,64}", username):
        username = None
    return Identity(uid, digest(expected), int(stamp) + FRESHNESS,
                    _label(user.get("first_name")), _label(user.get("last_name")), username,
                    telegram_photo(user.get("photo_url")))
