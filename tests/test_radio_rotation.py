import json
from collections import Counter
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from services.radio.rotation import Candidate, StationQueue

RADIO = json.loads(Path("config/defaults.json").read_text(encoding="utf-8"))["radio"]
START = datetime(2026, 12, 13, tzinfo=UTC)
TRACK = Candidate(
    genre="test", bucket="top", approved=True, storage_verified=True, active_version=True,
    rights_active=True, available=True, suspended=False, withdrawn=False,
)


def run_slot(queue, catalog, minutes, settings=RADIO):
    slot = queue.start_next(catalog, settings, START + timedelta(minutes=minutes))
    assert slot is not None
    queue.finish(slot.sequence)
    return slot


def test_t09_fifo_and_independent_stations():
    a, b = StationQueue("test"), StationQueue("other")
    other = replace(TRACK, genre="other")
    catalog = {"a": TRACK, "b": other}
    current = a.start_next(catalog, RADIO, START)
    assert current.version_id == "a"
    catalog.update({"new-2": TRACK, "new-1": TRACK})
    assert a.enqueue("new-2", TRACK)
    assert a.enqueue("new-1", TRACK)
    assert not a.enqueue("new-2", TRACK)
    assert not b.enqueue("new-1", TRACK)
    assert b.enqueue("b", other)
    assert run_slot(b, catalog, 0).version_id == "b"
    assert a.start_next(catalog, RADIO, START) == current
    a.finish(current.sequence)
    assert [run_slot(a, catalog, i).version_id for i in [3, 6]] == ["new-2", "new-1"]
    assert [s.reason for s in a.history] == ["rotation", "premiere", "premiere"]
    with pytest.raises(ValueError):
        a.finish(current.sequence)


@pytest.mark.parametrize("change", [
    {"active_version": False}, {"storage_verified": False}, {"rights_active": False},
    {"approved": False}, {"available": False}, {"suspended": True}, {"withdrawn": True},
    {"genre": "other"},
])
def test_t09_recheck_before_premiere_and_repeat_exception(change):
    queue = StationQueue("test")
    assert queue.enqueue("x", TRACK)
    invalid = replace(TRACK, **change)
    assert queue.start_next({"x": invalid}, RADIO, START) is None
    assert queue.start_next({"y": TRACK}, RADIO, START, enabled=False) is None
    catalog = {"x": invalid, "y": TRACK}
    assert run_slot(queue, catalog, 0).version_id == "y"
    result = run_slot(queue, catalog, 5)
    assert result.version_id == "y" and result.reason == "repeat_exception"


def test_t10_six_hour_boundary_and_oldest_exception():
    queue = StationQueue("test")
    songs = {"a": TRACK, "b": TRACK}
    assert run_slot(queue, songs, 0).version_id == "a"
    assert run_slot(queue, songs, 5).version_id == "b"
    strict = {**RADIO, "allow_repeat_when_insufficient_tracks": False}
    assert queue.start_next(songs, strict, START + timedelta(hours=6, microseconds=-1)) is None
    assert run_slot(queue, songs, 360).reason == "rotation"
    assert run_slot(queue, songs, 364).version_id == "b"
    assert queue.history[-1].reason == "repeat_exception"
    shorter = {**strict, "min_repeat_interval_hours": 3}
    assert run_slot(queue, songs, 540, shorter).version_id == "a"


def test_t10_rotation_slots_and_config_change():
    queue = StationQueue("test")
    catalog = {f"{k}-{i}": replace(TRACK, bucket=k)
               for k in RADIO["rotation_weights_percent"] for i in range(32)}
    catalog["premiere"] = TRACK
    assert queue.enqueue("premiere", TRACK)
    assert run_slot(queue, catalog, 0).reason == "premiere"
    slots = [run_slot(queue, catalog, i * 4) for i in range(1, 101)]
    assert all(s.reason == "rotation" for s in slots)
    assert Counter(catalog[s.version_id].bucket for s in slots) == {
        "top": 30, "under_rated": 30, "recent": 20, "library": 20,
    }
    assert len({s.version_id for s in slots}) == 100
    equal = {**RADIO, "rotation_weights_percent": dict.fromkeys(RADIO["rotation_weights_percent"], 25)}
    changed = [run_slot(queue, catalog, 400 + i * 5, equal) for i in range(1, 101)]
    assert Counter(catalog[s.version_id].bucket for s in changed) == equal["rotation_weights_percent"]
    assert all(s.reason == "rotation" for s in changed)


def test_t10_empty_buckets_zero_weights_and_cycle():
    queue = StationQueue("test")
    catalog = {"a": TRACK, "b": TRACK, "c": TRACK}
    assert [run_slot(queue, catalog, 360*i).version_id for i in range(6)] == list("abcabc")
    weights = {**RADIO["rotation_weights_percent"], "top": 0, "library": 50}
    changed = {**RADIO, "rotation_weights_percent": weights}
    assert run_slot(queue, catalog, 2160, changed).reason == "zero_weight_fallback"
    bad = {**changed, "rotation_weights_percent": {**weights, "top": 1}}
    with pytest.raises(ValueError):
        run_slot(queue, catalog, 2500, bad)
