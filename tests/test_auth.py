import time
from urllib.parse import parse_qsl, urlencode

import pytest

from services.api.access import allowed
from services.api.auth import authenticate
from tests.fixtures import OWNER_ID, signed


@pytest.mark.parametrize("uid", [0, -1, True, 2**52, "1", None, 1.0])
def test_reject_bad_id(uid):
    with pytest.raises(ValueError):
        authenticate(signed("test", uid), "test")


def test_t01_tamper_duplicates_reordering():
    stamp = int(time.time())
    raw = signed("test", stamp=stamp)
    identity = authenticate(raw, "test", stamp)
    assert identity.telegram_id == OWNER_ID
    reordered = urlencode(list(reversed(parse_qsl(raw))))
    assert authenticate(reordered, "test", stamp) == identity
    for invalid in [raw + "&%75ser=1", raw + "&hash=0", raw.replace(str(OWNER_ID), "23"),
                    raw[:-1], raw + "&bad=%", raw + "&broken", signed("wrong"),
                    signed("test", stamp=stamp-300), signed("test", stamp=stamp+1),
                    signed("test", user='{"id":1,"id":2}'), signed("test", user="[]")]:
        with pytest.raises(ValueError):
            authenticate(invalid, "test", stamp)


@pytest.mark.parametrize("capability,count", [
    ("config", 1), ("assign_admin", 1), ("assign_moderator", 2), ("stations", 2),
    ("queue", 2), ("first_track", 2), ("tracks", 3), ("comments", 3), ("projects", 3),
    ("reports", 3), ("temporary_ban", 3), ("ban", 2), ("genres", 2), ("bindings", 2),
    ("statistics", 2), ("audit", 1), ("backups", 1), ("participate", 4), ("unknown", 0)
])
def test_t22_matrix(capability, count):
    for i, role in enumerate(["owner", "admin", "moderator", "user", "unknown"]):
        assert allowed(role, capability) == (i < count)
