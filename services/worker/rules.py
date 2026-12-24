"""Stateless policy functions. Callers must supply authorized server-side snapshots."""

import math
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Checks:
    # None means the check is outstanding. A failed search is never a negative match.
    audio_valid: bool | None = None
    rights_confirmed: bool | None = None
    replay_allowed: bool | None = None
    limits_ok: bool | None = None
    storage_verified: bool | None = None
    sha_match: bool | None = None
    fingerprint_match: bool | None = None
    acoustid_match: bool | None = None


@dataclass(frozen=True)
class Review:
    state: str
    reason: str
    reviewers: frozenset[str] = frozenset()


def moderation_route(
    settings: Mapping, checks: Checks, *, manual_approvals: int, retries_exhausted: bool = False
) -> Review:
    """Route to a check/review state. This never publishes, queues, or grants rights."""
    config = settings["moderation"]
    if type(manual_approvals) is not int or manual_approvals < 0:
        raise ValueError("invalid_approval_count")
    if config["mode"] not in ("manual", "hybrid", "auto"):
        raise ValueError("unknown_mode")

    required = ("audio_valid", "rights_confirmed", "replay_allowed", "limits_ok")
    for requirement in required:
        if getattr(checks, requirement) is False:
            return Review("rejected", requirement)
    if any(getattr(checks, field) is not True for field in required):
        return Review("pending", "incomplete")
    if checks.storage_verified is not True:
        return Review("retry_wait", "unverified_storage")

    initial = manual_approvals == 0 or manual_approvals < config["initial_manual_approved_tracks"]
    if initial:
        # A misconfigured role list cannot elevate a moderator on the first review.
        reviewers = frozenset({"owner", "admin"}).intersection(config["initial_review_roles"])
    else:
        reviewers = frozenset({"owner", "admin", "moderator"})
    searches = (checks.sha_match, checks.fingerprint_match, checks.acoustid_match)
    if any(match is True for match in searches):
        return Review("match_review", "possible_match", reviewers)
    if any(match is not False for match in searches):
        if retries_exhausted:
            return Review("manual_review", "check_unavailable", reviewers)
        return Review("retry_wait", "check_unavailable")
    if initial:
        return Review("manual_review", "initial_approval", reviewers)
    if config["mode"] == "manual":
        return Review("manual_review", "manual_mode", reviewers)
    return Review("passed", "checks_complete")


@dataclass(frozen=True)
class VoteEvent:
    version_id: str
    voter_id: str
    airing_id: str | None
    value: int | None  # None represents a withdrawal
    comment: str | None

    @property
    def key(self) -> tuple[str, str]:
        return self.version_id, self.voter_id


def active_votes(events: Iterable[VoteEvent]) -> dict[tuple[str, str], VoteEvent]:
    """Replay immutable events in commit order without discarding earlier feedback."""
    active = {}
    for event in events:
        if event.value is None:
            active.pop(event.key, None)
        else:
            active[event.key] = event
    return active


def vote_event(
    settings: Mapping,
    current: Mapping[tuple[str, str], VoteEvent],
    *,
    version_id: str,
    voter_id: str,
    owner_id: str,
    value: int | None,
    comment: str | None = None,
    airing_id: str | None = None,
    airing_version_id: str | None = None,
) -> VoteEvent | None:
    """Validate a proposed server-side mutation. Identical votes are a no-op."""
    config = settings["ratings"]
    if voter_id == owner_id:
        raise PermissionError("self_vote")
    if airing_id is not None and airing_version_id != version_id:
        raise ValueError("wrong_airing")
    if value is not None and (type(value) is not int or value not in (-1, 1)):
        raise ValueError("invalid_vote")
    if value is not None:
        if not isinstance(comment, str):
            raise ValueError("comment_required")
        # A pictograph or formatting control cannot pad a short response to the minimum.
        # Preserve the actual comment, including emoji, in the review.
        text = "".join(c for c in unicodedata.normalize("NFC", comment)
                       if c.isspace() or (unicodedata.category(c)[0] not in "CSM" and c not in "\u203c\u2049"))
        text = " ".join(text.split())
        if (
            len(text) < config["min_dislike_comment_chars"]
            or len(set(text.replace(" ", ""))) <= 1
            or not any(c.isalpha() for c in text)
        ):
            raise ValueError("invalid_comment")
    old = current.get((version_id, voter_id))
    if (old.value if old else None) == value:
        return None
    if old and not config["allow_vote_change_and_withdrawal"]:
        raise PermissionError("vote_locked")
    return VoteEvent(version_id, voter_id, airing_id, value, comment if value is not None else None)


@dataclass(frozen=True)
class TrackScore:
    count: int
    approval_percent: float | None
    chart_score: float | None
    in_chart: bool


def track_score(settings: Mapping, *, likes: int, dislikes: int) -> TrackScore:
    config = settings["ratings"]
    if any(type(n) is not int or n < 0 for n in (likes, dislikes)):
        raise ValueError("invalid_count")
    if config["track_chart_method"] != "wilson_lower_bound":
        raise ValueError("unknown_method")
    n = likes + dislikes
    if n == 0:
        return TrackScore(0, None, None, False)
    z = config["wilson_z"]
    if z <= 0 or not math.isfinite(z):
        raise ValueError("invalid_wilson_z")
    p = likes / n
    lower = (p + z * z / (2 * n) - z * math.sqrt((p * (1 - p) + z * z / (4 * n)) / n)) / (
        1 + z * z / n
    )
    return TrackScore(n, 100 * p, 100 * max(0.0, lower), n >= config["chart_min_votes"])


@dataclass(frozen=True)
class ReputationEvent:
    kind: str
    source_id: str
    beneficiary_id: str
    points: int
    reversal: bool


def reputation_change(
    settings: Mapping,
    ledger: Iterable[ReputationEvent],
    *,
    kind: str,
    source_id: str,
    beneficiary_id: str,
    confirmed: bool = False,
    reversal: bool = False,
) -> tuple[str, ReputationEvent | None]:
    """Propose an immutable change from a trusted confirmation, never a self-report."""
    points = settings["reputation"]
    if kind not in points or not source_id or not beneficiary_id:
        raise ValueError("invalid_reputation_event")
    if kind == "ordinary_vote":
        return "ignored", None
    if confirmed is not True:
        return "pending", None
    original = None
    for event in ledger:
        if (event.kind, event.source_id, event.beneficiary_id) == (kind, source_id, beneficiary_id):
            if not reversal or event.reversal:
                return "duplicate", None
            original = event
    if reversal:
        if original is None:
            raise ValueError("missing_original")
        # Reverse the actual historical amount, even after an Owner revision.
        delta = -original.points
    else:
        delta = points[kind]
    return "record", ReputationEvent(kind, source_id, beneficiary_id, delta, reversal)
