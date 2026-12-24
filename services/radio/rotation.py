"""Deterministic radio rotation for real catalogs and the local station model."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from services.worker.rules import track_score

BUCKETS = ("top", "under_rated", "recent", "library")
RECENT_DAYS = 14
TOP_DIVISOR = 5


def weighted_bucket(pools, weights, credit):
    """Advance the same smooth weighted sequence for nonempty buckets."""
    for bucket in pools:
        credit[bucket] += weights[bucket]
    chosen = min(pools, key=lambda bucket: (-credit[bucket], bucket))
    credit[chosen] -= sum(weights[bucket] for bucket in pools)
    return chosen


@dataclass(frozen=True)
class CatalogVersion:
    version_id: str
    status: str
    approved_at: datetime
    last_play: datetime | None
    likes: int
    dislikes: int


@dataclass(frozen=True)
class RotationDecision:
    version_id: str
    reason: str
    bucket: str | None
    weights: dict[str, int]
    credit: dict[str, int]


def _buckets(catalog, settings, now):
    scores = {entry.version_id: track_score(settings, likes=entry.likes, dislikes=entry.dislikes)
              for entry in catalog}
    ranked = [(version, score) for version, score in scores.items() if score.in_chart]
    ranked.sort(key=lambda item: (-item[1].chart_score, -item[1].count, item[0]))
    top = {version for version, _ in ranked[:(len(ranked) + TOP_DIVISOR - 1) // TOP_DIVISOR]}
    recent = now - timedelta(days=RECENT_DAYS)
    result = {}
    for item in catalog:
        if not scores[item.version_id].in_chart:
            bucket = "under_rated"
        elif item.approved_at >= recent:
            bucket = "recent"
        elif item.version_id in top:
            bucket = "top"
        else:
            bucket = "library"
        result[item.version_id] = bucket
    return result


def plan(catalog, settings, now, prior, available):
    """Select from approved receipts; callers advance the saved credit only at a heard start."""
    radio = settings["radio"]
    weights = {bucket: radio["rotation_weights_percent"][bucket] for bucket in BUCKETS}
    if any(type(weight) is not int or weight < 0 for weight in weights.values()) or sum(weights.values()) != 100:
        raise ValueError("Invalid rotation weights")
    credit = dict.fromkeys(BUCKETS, 0)
    if prior and prior[0] == weights:
        credit.update({name: prior[1][name] for name in BUCKETS})

    def decision(item, reason, bucket=None):
        return RotationDecision(item.version_id, reason, bucket, weights, credit)

    elapsed = now - timedelta(hours=radio["min_repeat_interval_hours"])
    ordered = sorted(catalog, key=lambda item: (
        item.last_play is not None, item.last_play or item.approved_at, item.approved_at, item.version_id
    ))
    if radio["premiere_priority"]:
        premiere = next((item for item in ordered if item.status == "demo" and item.last_play is None
                         and available(item.version_id)), None)
        if premiere:
            return decision(premiere, "premiere")
    eligible = [item for item in ordered if item.last_play is None or item.last_play <= elapsed]
    assignments = _buckets(ordered, settings, now)
    pools = {}
    wanted_groups = sum(value > 0 for value in weights.values())
    for item in eligible:
        bucket = assignments[item.version_id]
        if weights[bucket] and bucket not in pools and available(item.version_id):
            pools[bucket] = item
        if len(pools) == wanted_groups:
            break
    if pools:
        chosen = weighted_bucket(pools, weights, credit)
        return decision(pools[chosen], "rotation", chosen)
    fallback = next((item for item in eligible if available(item.version_id)), None)
    if fallback:
        return decision(fallback, "zero_weight_fallback", assignments[fallback.version_id])
    if radio["allow_repeat_when_insufficient_tracks"]:
        fallback = next((item for item in ordered if available(item.version_id)), None)
        if fallback:
            return decision(fallback, "repeat_exception", assignments[fallback.version_id])
    return None


@dataclass(frozen=True)
class Candidate:
    genre: str
    bucket: str  # Classification is external pending Q07.
    approved: bool
    storage_verified: bool
    active_version: bool
    rights_active: bool
    available: bool
    suspended: bool
    withdrawn: bool

    def playable(self, genre: str) -> bool:
        return (
            self.genre == genre and self.approved and self.storage_verified
            and self.active_version and self.rights_active and self.available
            and not self.suspended and not self.withdrawn
        )


@dataclass(frozen=True)
class Slot:
    sequence: int
    version_id: str
    reason: str
    started_at: datetime


class StationQueue:
    """Finite in-memory test model. Clock and validated Owner settings are injected."""

    def __init__(self, genre: str):
        self.genre = genre
        self.current: Slot | None = None
        self.history: list[Slot] = []
        self._pending: dict[str, None] = {}
        self._last: dict[str, datetime] = {}
        self._weights: dict[str, int] = {}
        self._credit: dict[str, int] = {}

    def enqueue(self, version_id: str, candidate: Candidate) -> bool:
        if not candidate.playable(self.genre) or version_id in self._last or version_id in self._pending:
            return False
        self._pending[version_id] = None
        return True

    def finish(self, sequence: int) -> None:
        if self.current is None or self.current.sequence != sequence:
            raise ValueError("Stale station event")
        self.current = None

    def _oldest(self, versions):
        return min(versions, key=lambda v: (v in self._last, self._last.get(v), v))

    def _rotate(self, eligible, playable, weights):
        pools: dict[str, list[str]] = {}
        for version in eligible:
            bucket = playable[version].bucket
            if weights[bucket]:
                pools.setdefault(bucket, []).append(version)
        if not pools:
            return self._oldest(eligible), "zero_weight_fallback"
        # Smooth weighted round-robin among non-empty groups. Never accrue unused slots.
        if self._weights != weights:
            self._weights = dict(weights)
            self._credit = dict.fromkeys(weights, 0)
        winner = weighted_bucket(pools, weights, self._credit)
        return self._oldest(pools[winner]), "rotation"

    def start_next(
        self, catalog: dict[str, Candidate], radio: dict, now: datetime, *, enabled: bool = True
    ) -> Slot | None:
        """Call only for simulated starts. A mid-track call cannot consume a queue entry."""
        if self.current is not None:
            return self.current
        if now.utcoffset() != timedelta(0) or (self.history and now < self.history[-1].started_at):
            raise ValueError("Expected chronological UTC timestamps")
        if not enabled:
            return None
        weights = radio["rotation_weights_percent"]
        if sum(weights.values()) != 100 or any(type(w) is not int or w < 0 for w in weights.values()):
            raise ValueError("Invalid rotation weights")
        playable = {v: item for v, item in catalog.items() if item.playable(self.genre)}
        if not playable:
            return None
        pending = next((v for v in self._pending if v in playable), None)
        if radio["premiere_priority"] and pending is not None:
            version, reason = pending, "premiere"
        else:
            interval = timedelta(hours=radio["min_repeat_interval_hours"])
            eligible = [v for v in playable if v not in self._last or now - self._last[v] >= interval]
            if eligible:
                version, reason = self._rotate(eligible, playable, weights)
            elif radio["allow_repeat_when_insufficient_tracks"]:
                version, reason = self._oldest(playable), "repeat_exception"
            else:
                return None
        self._pending.pop(version, None)
        self._last[version] = now
        self.current = Slot(len(self.history) + 1, version, reason, now)
        self.history.append(self.current)
        return self.current
