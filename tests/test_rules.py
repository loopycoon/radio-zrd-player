"""Pure domain checks independent of Telegram, persistence and chart publication."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from services.worker.rules import (
    Checks,
    active_votes,
    moderation_route,
    reputation_change,
    track_score,
    vote_event,
)


@pytest.fixture
def settings():
    return json.loads(Path("config/defaults.json").read_text())


CLEAN = Checks(
    audio_valid=True,
    rights_confirmed=True,
    replay_allowed=True,
    limits_ok=True,
    storage_verified=True,
    sha_match=False,
    fingerprint_match=False,
    acoustid_match=False,
)


@pytest.mark.parametrize("mode", ["manual", "auto", "hybrid"])
def test_t06_first_approval_cannot_be_bypassed(settings, mode):
    settings["moderation"]["mode"] = mode
    settings["moderation"]["initial_review_roles"].append("moderator")
    rejected = replace(CLEAN, audio_valid=False)
    assert moderation_route(settings, rejected, manual_approvals=0).state == "rejected"
    first = moderation_route(settings, CLEAN, manual_approvals=0)
    assert first.state == "manual_review"
    assert first.reviewers == {"owner", "admin"}
    later = moderation_route(settings, CLEAN, manual_approvals=1)
    assert later.state == ("manual_review" if mode == "manual" else "passed")
    settings["moderation"]["initial_manual_approved_tracks"] = 2
    assert moderation_route(settings, CLEAN, manual_approvals=1).state == "manual_review"


@pytest.mark.parametrize("check", ["sha_match", "fingerprint_match", "acoustid_match"])
def test_t06_unchecked_or_matched_is_not_passed(settings, check):
    unavailable = replace(CLEAN, **{check: None})
    assert moderation_route(settings, unavailable, manual_approvals=1).state == "retry_wait"
    retry = moderation_route(settings, unavailable, manual_approvals=1, retries_exhausted=True)
    assert retry.state == "manual_review" and "moderator" in retry.reviewers
    match = replace(CLEAN, **{check: True})
    first = moderation_route(settings, match, manual_approvals=0)
    assert first.state == "match_review" and first.reviewers == {"owner", "admin"}
    assert moderation_route(settings, match, manual_approvals=2).state == "match_review"


@pytest.mark.parametrize(
    "check", ["audio_valid", "limits_ok", "rights_confirmed", "replay_allowed", "storage_verified"]
)
def test_t06_nonnegotiable_checks(settings, check):
    for result in (False, None):
        state = moderation_route(
            settings, replace(CLEAN, **{check: result}), manual_approvals=3, retries_exhausted=True
        )
        assert state.state in ("retry_wait", "pending", "rejected")
        assert not state.reviewers


def test_t13_immutable_history_across_airings_and_versions(settings):
    events = []
    reason = "Бас заглушает вокал во втором куплете."

    def cast(version, airing, value, comment=None):
        event = vote_event(
            settings,
            active_votes(events),
            version_id=version,
            owner_id="artist",
            voter_id="fan",
            value=value,
            comment=comment,
            airing_id=airing,
            airing_version_id=version,
        )
        if event:
            events.append(event)

    cast("v1", "first", -1, reason)
    cast("v1", "repeat", -1, reason)
    assert len(events) == 1
    cast("v1", "repeat", 1, reason)
    assert len(active_votes(events)) == 1
    assert active_votes(events)[("v1", "fan")].value == 1
    cast("v2", "new", 1, reason)
    assert len(active_votes(events)) == 2
    cast("v2", "new", None)
    assert set(active_votes(events)) == {("v1", "fan")}
    assert len(events) == 4 and events[0].comment == reason
    assert events[0].airing_id == "first"


@pytest.mark.parametrize("value", [-1, 1])
def test_t13_self_vote_and_wrong_airing_forbidden(settings, value):
    args = dict(version_id="v", value=value, owner_id="artist", comment="Поменьше баса. " * 3)
    with pytest.raises(PermissionError, match="self_vote"):
        vote_event(settings, {}, voter_id="artist", **args)
    with pytest.raises(ValueError, match="wrong_airing"):
        vote_event(settings, {}, voter_id="fan", airing_id="a", airing_version_id="v2", **args)


@pytest.mark.parametrize("value", [-1, 1])
def test_t13_unicode_boundary_and_config(settings, value):
    args = dict(version_id="v", value=value, owner_id="artist", voter_id="fan")
    exact = "Бас заглушает вокал во втором куплете"[:29] + "!"
    assert len(exact) == 30
    for invalid in [None, "", " " * 45, "А" * 50, "Бас" + "\u200b" * 50, exact[:-1] + " "]:
        with pytest.raises(ValueError):
            vote_event(settings, {}, comment=invalid, **args)
    assert vote_event(settings, {}, comment=exact, **args).value == value
    settings["ratings"]["min_dislike_comment_chars"] = 31
    with pytest.raises(ValueError):
        vote_event(settings, {}, comment=exact, **args)


@pytest.mark.parametrize(
    "up,down,reference,eligible",
    [
        (2, 0, 34.23719528896, False),
        (950, 50, 93.46858639155, True),
        (0, 10, 0, True),
        (7, 3, 39.67732199796, True),
    ],
)
def test_t16_wilson_reference(settings, up, down, reference, eligible):
    score = track_score(settings, likes=up, dislikes=down)
    assert score.chart_score == pytest.approx(reference, abs=1e-8)
    assert score.approval_percent == pytest.approx(100 * up / (up + down))
    assert score.in_chart == eligible


def test_t16_no_votes_threshold_and_owner_revision(settings):
    empty = track_score(settings, likes=0, dislikes=0)
    assert empty.chart_score is empty.approval_percent is None and not empty.in_chart
    old = track_score(settings, likes=9, dislikes=0)
    assert not old.in_chart
    settings["ratings"].update(chart_min_votes=9, wilson_z=1.5)
    new = track_score(settings, likes=9, dislikes=0)
    assert new.in_chart and old.chart_score < new.chart_score
    with pytest.raises(ValueError):
        track_score(settings, likes=-1, dislikes=2)


@pytest.mark.parametrize(
    "kind,points",
    [
        ("useful_review_by_author", 5),
        ("useful_review_by_moderator", 10),
        ("confirmed_collaboration", 20),
        ("confirmed_project_support", 10),
        ("spam_or_abuse", -10),
        ("confirmed_copyright_violation", -100),
    ],
)
def test_t15_awards_reversals_and_duplicates(settings, kind, points):
    args = dict(kind=kind, source_id="source", beneficiary_id="member")
    assert reputation_change(settings, [], **args) == ("pending", None)
    args["confirmed"] = True
    state, event = reputation_change(settings, [], **args)
    assert state == "record" and event.points == points
    assert reputation_change(settings, [event], **args) == ("duplicate", None)
    settings["reputation"][kind] *= 2
    state, undo = reputation_change(settings, [event], reversal=True, **args)
    assert state == "record" and undo.points == -event.points and undo.reversal
    assert reputation_change(settings, [event, undo], reversal=True, **args) == ("duplicate", None)
    assert reputation_change(settings, [event, undo], **args) == ("duplicate", None)


def test_t15_no_points_for_votes_or_unknown_actions(settings):
    args = dict(source_id="source", beneficiary_id="member", confirmed=True)
    assert reputation_change(settings, [], kind="ordinary_vote", **args) == ("ignored", None)
    with pytest.raises(ValueError, match="missing_original"):
        reputation_change(settings, [], kind="confirmed_project_support", reversal=True, **args)
    with pytest.raises(ValueError, match="invalid_reputation_event"):
        reputation_change(settings, [], kind="custom_bonus", **args)
