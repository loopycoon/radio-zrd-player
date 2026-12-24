from datetime import UTC, datetime
from unittest.mock import patch

import httpx
import pytest

from services.worker.acoustid import AcoustID, UserKey


def client(handler, pauses=None):
    return AcoustID("test-app", permitted=True, transport=httpx.MockTransport(handler),
                    pause=(pauses if pauses is not None else []).append)


def test_keys_and_cutover():
    seen = []

    def handler(req):
        seen.append(req)
        assert str(req.url) == "https://api.acoustid.org/v2/lookup"
        assert req.headers["Acoustid-App-Key"] == "test-app"
        assert req.method == "POST"
        assert b"test-" not in req.content
        return httpx.Response(200, json={"status": "ok", "results": []})

    service = client(handler)
    args = ("actor", "fp", 13)
    key = UserKey("actor", "test-key")
    assert "test-key" not in repr(key)
    assert service.lookup(*args, UserKey("other", "test-key")) == "manual_review"
    assert AcoustID("test-app").lookup(*args, key) == "manual_review"
    assert AcoustID("", permitted=True).lookup(*args, key) == "manual_review"
    with patch("services.worker.acoustid.datetime") as clock:
        clock.now.return_value = datetime(2026, 12, 31, 23, 59, tzinfo=UTC)
        assert service.lookup(*args) == "no_match"
        clock.now.return_value = datetime(2027, 1, 1, tzinfo=UTC)
        assert service.lookup(*args) == "manual_review"
        assert service.lookup(*args, key) == "no_match"
    assert len(seen) == 2 and seen[1].headers["Acoustid-User-Key"] == "test-key"


@pytest.mark.parametrize("status,payload,expected", [
    (200, {"status": "ok", "results": [{"id": "test"}]}, "match_review"),
    (200, {"status": "ok"}, "manual_review"),
    (200, [], "manual_review"),
    (200, {"status": "error", "error": {"code": 21}}, "manual_review"),
    (403, {}, "manual_review"), (503, {}, "manual_review"), (429, {}, "manual_review")
])
def test_fail_closed(status, payload, expected):
    service = client(lambda request: httpx.Response(status, json=payload))
    assert service.lookup("a", "fp", 12, UserKey("a", "test")) == expected


def test_recovery_backoff_and_exhaustion():
    attempts = []
    pauses = []

    def retry(req):
        attempts.append(1)
        if len(attempts) == 1:
            raise httpx.ReadTimeout("timeout")
        if len(attempts) == 2:
            return httpx.Response(429, headers={"Retry-After": "4"})
        return httpx.Response(200, json={"status": "ok", "results": []})

    args = ("a", "fp", 12, UserKey("a", "test"))
    assert client(retry, pauses).lookup(*args) == "no_match"
    assert len(attempts) == 3 and pauses[0] > 0.9 and pauses[1] > 3.9
    busy = client(lambda r: httpx.Response(429, headers={"Retry-After": "90"}))
    assert busy.lookup(*args) == "retry_wait"
