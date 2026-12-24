"""Bounded, offline playback probe. Never accepts a target URL, tokens or production settings."""
import argparse
import hashlib
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import shutil
import threading
import time

CC0 = "760d4dba26182a32d850797cc68a3ffddf628470080c6195bdd2cb26c150b6b9"
FIXTURE = Path(__file__).resolve().parent.parent / ".tmp/rights/boundary/test.mp3"
STATIONS = {"main": "icecast", "release": "icecast-release", "ai": "icecast-ai"}
BPS = 40_000
CHUNK = 3840  # Icecast initial burst
LAB_MARKER = "zrd-triple-local-only"


def check_frames(data):
    """Icecast may join in the middle of a frame. Check consecutive 320 stereo headers."""
    for pos in range(min(1046, len(data) - 3)):
        if data[pos] != 255:
            continue
        offset = pos
        rate = None
        for _ in range(3):
            if offset + 4 > len(data):
                break
            sync, layer, bits, extension = data[offset:offset + 4]
            freq = (bits >> 2) & 3
            if sync != 255 or layer & 254 != 250 or bits >> 4 != 14 or extension >> 6 >= 2:
                break
            if freq > 1 or (rate is not None and freq != rate):
                break
            rate = freq
            offset += 144000 * 320 // (44100, 48000)[freq] + ((bits >> 1) & 1)
        else:
            return pos
    raise ValueError("mpeg_headers")


def clips(path, seconds):
    if path.is_symlink() or path.stat().st_size != 20_000_000:
        raise ValueError("fixture_size")
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != CC0:
        raise ValueError("fixture_hash")
    result = {}
    for station, start in zip(STATIONS, (35, 150, 270), strict=True):
        offset = start * BPS
        offset += check_frames(data[offset:offset + CHUNK])
        result["/" + station] = data[offset:offset + seconds * BPS]
    return result


@contextmanager
def sources(lab, seconds):
    if lab:
        if os.environ.get("ZRD_LOAD_LAB") != LAB_MARKER or not Path("/.dockerenv").exists():
            raise ValueError("lab_only")
        yield {k: (host, 8000, "/main.mp3", None) for k, host in STATIONS.items()}
        return

    data = clips(FIXTURE, seconds)

    class Server(ThreadingHTTPServer):
        request_queue_size = 48

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            audio = data.get(self.path)
            if audio is None:
                self.send_error(404)
                return
            self.connection.settimeout(3)
            self.send_response(200)
            self.send_header("Content-Type", "audio/mpeg")
            self.send_header("Content-Length", str(len(audio)))
            self.end_headers()
            start = time.monotonic()
            try:
                for i in range(0, len(audio), CHUNK):
                    time.sleep(max(0, start + i / BPS - time.monotonic()))
                    self.wfile.write(audio[i:i + CHUNK])
            except OSError:
                return

    with Server(("127.0.0.1", 0), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
        thread.start()
        try:
            yield {
                path[1:]: (*server.server_address, path, hashlib.sha256(audio).digest())
                for path, audio in data.items()
            }
        finally:
            server.shutdown()
            thread.join()


def listener(target, seconds, barrier):
    host, port, path, expected = target
    total = 0
    first = gap = 0
    failed = None
    digest = hashlib.sha256()
    try:
        barrier.wait(5)
        last = start = time.monotonic()
        with closing(HTTPConnection(host, port, timeout=3)) as conn:
            conn.request("GET", path, headers={"Icy-MetaData": "0"})
            with conn.getresponse() as res:
                if res.status != 200 or res.headers.get_content_type() != "audio/mpeg":
                    raise ValueError("http")
                while total < seconds * BPS:
                    count = min(CHUNK, seconds * BPS - total)
                    chunk = res.read(count)
                    now = time.monotonic()
                    if len(chunk) != count:
                        raise ValueError("truncated")
                    if not total:
                        check_frames(chunk)
                        first = now - start
                    else:
                        gap = max(gap, now - last)
                    if now - start > seconds + 3 or gap > 1.5:
                        raise ValueError("stall")
                    digest.update(chunk)
                    last = now
                    total += count
                if last - start < seconds * .75:
                    raise ValueError("not_realtime")
                if expected is not None and digest.digest() != expected:
                    raise ValueError("checksum")
    except (HTTPException, OSError, threading.BrokenBarrierError) as exc:
        failed = type(exc).__name__
    except ValueError as exc:
        failed = str(exc)
    return total, first, gap, failed


def peak_memory():
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("faults", wintypes.DWORD),
                        ("peak", ctypes.c_size_t), ("rest", ctypes.c_size_t * 7)]

        c = Counters()
        try:
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                    wintypes.HANDLE(-1), ctypes.byref(c), ctypes.sizeof(c)):
                return round(c.peak / 2**20, 1)
        except OSError:
            return None
    else:
        import resource
        import sys
        value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        return round(value / (2**20 if sys.platform == "darwin" else 1024), 1)
    return None


def measure(lab=False, clients=3, seconds=10):
    if clients not in range(1, 13) or seconds not in range(3, 61):
        raise ValueError("load_bounds")
    count = len(STATIONS) * clients
    with sources(lab, seconds) as streams:
        barrier = threading.Barrier(count)
        cpu = time.process_time()
        start = time.monotonic()
        with ThreadPoolExecutor(max_workers=count) as pool:
            tasks = {s: [pool.submit(listener, target, seconds, barrier) for _ in range(clients)]
                     for s, target in streams.items()}
            rows = {s: [f.result() for f in jobs] for s, jobs in tasks.items()}
        elapsed = time.monotonic() - start
        cpu_seconds = time.process_time() - cpu
    flat = [r for group in rows.values() for r in group]
    failures = [r[3] for r in flat if r[3]]
    total = sum(r[0] for r in flat)
    return {
        "scope": "lab-icecast" if lab else "loopback-cc0",
        "clients": count, "seconds_requested": seconds, "wall_s": round(elapsed, 3),
        "successful": {s: sum(not r[3] for r in group) for s, group in rows.items()},
        "failures": failures, "bytes": total, "mbps": round(total * 8 / elapsed / 1e6, 3),
        "p95_start_ms": round(sorted(r[1] for r in flat)[math.ceil(count * .95) - 1] * 1000),
        "max_gap_ms": round(max(r[2] for r in flat) * 1000),
        "probe_cpu_percent_one_core": round(cpu_seconds * 100 / elapsed, 2),
        "probe_peak_mib": peak_memory(),
        "probe_disk_free_gib": round(shutil.disk_usage(Path(__file__).parent).free / 2**30, 2),
        "passed": not failures and total == count * seconds * BPS,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lab", action="store_true", help="in isolated Compose lab only")
    parser.add_argument("--clients", type=int, default=3, help="per station, 1..12")
    parser.add_argument("--seconds", type=int, default=10, help="3..60")
    args = parser.parse_args()
    try:
        report = measure(args.lab, args.clients, args.seconds)
    except (ValueError, OSError) as error:
        parser.error(str(error) if isinstance(error, ValueError) else type(error).__name__)
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(0 if report["passed"] else 1)
