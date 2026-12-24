"""Short-lived membership diagnostics available from a VPS loopback slot."""

from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Lock
from time import monotonic
from uuid import UUID

from fastapi import Depends, HTTPException, Request

from services.bot.membership import MembershipUnavailable, membership_observation
from services.bot.menu import GROUP
from .beta_channel_policy import beta_check_args
from .beta_invite import HOSTS, PROXY_HEADERS
from .settings import current

_subject = ContextVar("verified_membership_subject", default=None)
MAX_AGE = 600


def remember_verified_subject(telegram_id):
    """Called after the challenge check has authenticated the bound Telegram ID."""
    box = _subject.get()
    if box is not None:
        box["id"] = telegram_id


def verified_subject():
    return (_subject.get() or {}).get("id")


def local_operator(request):
    if (request.headers.get("host") not in HOSTS
            or PROXY_HEADERS.intersection(request.headers)):
        raise HTTPException(404, "not_found")


class EntryObservations:
    def __init__(self):
        self._events = deque(maxlen=32)
        self._lock = Lock()
        self._probe_after = 0

    def _expire(self, now):
        while self._events and self._events[0][0] < now - MAX_AGE:
            self._events.popleft()

    @contextmanager
    def track(self, request_id, operation):
        started = monotonic()
        entry = {"request": str(request_id), "operation": operation, "phase": "received"}
        subject = {}
        subject_state = _subject.set(subject)
        state = membership_observation.set(entry)
        try:
            yield entry
        except HTTPException as error:
            entry["http"] = error.status_code
            raise
        except Exception:
            entry["http"] = 500
            raise
        else:
            entry["http"] = 200
        finally:
            membership_observation.reset(state)
            _subject.reset(subject_state)
            now = monotonic()
            entry["elapsed_ms"] = round((now - started) * 1000)
            with self._lock:
                self._expire(now)
                self._events.append((now, entry, subject.get("id")))

    def ordinary_subject(self, code):
        with self._lock:
            self._expire(monotonic())
            return next((uid for _, item, uid in self._events
                         if item["request"] == code and item.get("challenge") == "valid"
                         and item.get("audience") == "user"), None)

    def radio(self, uid, event):
        with self._lock:
            self._expire(monotonic())
            for _, item, subject in reversed(self._events):
                if subject == uid and item["phase"] == "session_issued":
                    item[event] = True
                    break

    def attach(self, app, connection, verifier):
        @app.get("/_maintenance/membership", include_in_schema=False)
        def recent(request: Request):
            local_operator(request)
            with self._lock:
                self._expire(monotonic())
                return {"checks": [item.copy() for _, item, _ in self._events]}

        @app.get("/_maintenance/membership/{code}", include_in_schema=False)
        def recheck(request: Request, code: UUID, db=Depends(connection)):
            local_operator(request)
            now = monotonic()
            with self._lock:
                self._expire(now)
                uid = next((uid for _, item, uid in self._events
                            if item["request"] == str(code) and item.get("challenge") == "valid"), None)
                if uid is None:
                    raise HTTPException(404, "not_found")
                if now < self._probe_after:
                    raise HTTPException(429, "slow_down")
                self._probe_after = now + 15
            try:
                groups, _ = beta_check_args(current(db).settings["membership"], GROUP)
            except ValueError:
                raise HTTPException(409, "group_unavailable") from None
            db.commit()
            outcome = {"request": str(code), "group": groups[0], "verified_subject": True}
            state = membership_observation.set(outcome)
            try:
                outcome["member"] = verifier.check_first(uid, groups)
            except MembershipUnavailable as exc:
                outcome.update(member=None, retry_after=exc.retry_after)
            finally:
                membership_observation.reset(state)
            return outcome
