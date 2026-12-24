"""A bounded P0 load probe for the loopback lab. No remote targets or music files."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from statistics import median
from time import monotonic
import json


def snapshot():
    con = HTTPConnection("127.0.0.1", 8781, timeout=4)
    try:
        con.request("GET", "/lab/on-air")
        response = con.getresponse()
        assert response.status == 200
        data = json.loads(response.read(4096))
        assert set(data) == {"test-a", "test-b"}
        assert all(mount["state"] == "live" for mount in data.values())
        return data
    finally:
        con.close()


def listen(index):
    station = "test-a" if index % 2 == 0 else "test-b"
    con = HTTPConnection("127.0.0.1", 8781, timeout=5)
    started = monotonic()
    try:
        con.request("GET", "/radio/" + station)
        response = con.getresponse()
        assert response.status == 200 and response.getheader("Content-Type") == "audio/mpeg"
        first = response.read(960)
        assert len(first) == 960
        t0 = monotonic()
        size = 0
        while monotonic() - t0 < 12:
            data = response.read(3840)
            if len(data) != 3840:
                raise RuntimeError("interrupted stream")
            size += len(data)
        return (t0 - started) * 1000, size * 8 / (monotonic() - t0) / 1000
    finally:
        con.close()


def main():
    before = snapshot()
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(listen, range(10)))
    after = snapshot()
    assert all(after[k]["sequence"] > before[k]["sequence"] for k in before)
    first, rates = zip(*results)
    print(json.dumps({
        "connections": len(results), "seconds_each": 12,
        "time_to_960_bytes_ms_median": round(median(first), 1),
        "time_to_960_bytes_ms_max": round(max(first), 1),
        "kbps_min": round(min(rates), 2), "kbps_max": round(max(rates), 2),
        "both_tracks_changed": True,
    }))
    if not all(300 < r < 340 for r in rates):
        raise SystemExit("Unexpected delivery rate, check buffering")


if __name__ == "__main__":
    main()
