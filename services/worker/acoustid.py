"""P0 AcoustID lookup only. No account creation, upload, submission or approval."""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from threading import Lock
from time import monotonic, sleep
from typing import Protocol

import httpx

USER_KEY_FROM = date(2027, 1, 1)


@dataclass(frozen=True)
class UserKey:
    account: str
    secret: str = field(repr=False)


class Matcher(Protocol):
    def lookup(self, account: str, fingerprint: str, seconds: int,
               user_key: UserKey | None = None) -> str: ...


class AcoustID:
    """One serialized P0 worker. Share a limiter across all workers before scaling."""

    def __init__(self, app_key, *, permitted=False, transport=None, pause=sleep):
        self._app_key = app_key
        self._permitted = permitted
        self._transport = transport
        self._pause = pause
        self._lock = Lock()
        self._next = 0.0

    def lookup(self, account, fingerprint, seconds, user_key=None):
        if not self._permitted or not self._app_key or not fingerprint or seconds <= 0:
            return "manual_review"
        if user_key and (not account or user_key.account != account or not user_key.secret):
            return "manual_review"
        if not user_key and datetime.now(UTC).date() >= USER_KEY_FROM:
            return "manual_review"
        headers = {"Acoustid-App-Key": self._app_key}
        if user_key:
            headers["Acoustid-User-Key"] = user_key.secret
        with self._lock, httpx.Client(
            transport=self._transport, timeout=8, follow_redirects=False, trust_env=False
        ) as client:
            for attempt in range(3):
                delay = self._next - monotonic()
                if delay > 0:
                    self._pause(delay)
                self._next = monotonic() + 0.35
                try:
                    response = client.post("https://api.acoustid.org/v2/lookup", headers=headers,
                                           data={"duration": seconds, "fingerprint": fingerprint})
                    if response.status_code == 429 or response.status_code >= 500:
                        retry = response.headers.get("Retry-After", "0")
                        if not retry.isdecimal() or len(retry) > 5 or int(retry) > 30:
                            self._next = monotonic() + (int(retry) if retry.isdecimal()
                                                        and len(retry) <= 8 else 60)
                            return "retry_wait"
                        self._next = monotonic() + max(int(retry), 2**attempt)
                        continue
                    if response.status_code != 200:
                        return "manual_review"
                    data = response.json()
                    if not isinstance(data, dict) or data.get("status") != "ok":
                        return "manual_review"
                    results = data.get("results")
                    if not isinstance(results, list):
                        return "manual_review"
                    return "match_review" if results else "no_match"
                except httpx.TransportError:
                    self._next = monotonic() + 2**attempt
                except (ValueError, RecursionError, UnicodeError):
                    return "manual_review"
        return "manual_review"
