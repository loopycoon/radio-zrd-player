"""Time-limited synthetic P0-C sources. Run only on a private Docker test network."""

import json
import os
import secrets
import signal
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event

from services.radio.probe import FFMPEG, HOST, LocalIcecast, StationProbe

CLIP_SECONDS = 8
TONES = {"tone-440": (440, 44100), "tone-880": (880, 48000)}
SILENT = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def snapshot(station, connected):
    unavailable = {
        "state": "unavailable",
        "sequence": 0,
        "version_id": None,
        "airing_id": None,
        "server_start_at": None,
        "duration_seconds": None,
    }
    if not connected:
        return unavailable
    if station.state in ("idle", "starting"):
        return {**unavailable, "state": "starting"}
    if station.state != "live" or not station.airings:
        return unavailable
    event = station.airings[-1]
    if time.monotonic() - event.sent > CLIP_SECONDS + 1:
        return unavailable
    return {
        "state": "live",
        "sequence": event.sequence,
        "version_id": event.version_id,
        "airing_id": event.airing_id,
        "server_start_at": event.server_start_at.isoformat(),
        "duration_seconds": CLIP_SECONDS,
        "history": [
            {"sequence": past.sequence, "version_id": past.version_id, "airing_id": past.airing_id}
            for past in reversed(station.airings[-60:])
        ],
    }


def handler(stations, process):
    class Status(BaseHTTPRequestHandler):
        timeout = 1

        def log_message(self, *_):
            pass

        def do_GET(self):
            connected = process.poll() is None
            data = {key: snapshot(station, connected) for key, station in stations.items()}
            if self.path == "/on-air":
                code = 200
            elif self.path == "/health":
                code = 200 if all(row["state"] == "live" for row in data.values()) else 503
            else:
                self.send_error(404)
                return
            body = json.dumps(data).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return Status


@contextmanager
def icecast(root, server):
    config = root / "icecast.xml"
    config.write_text(f"""<icecast>
        <location>Lab</location><admin>lab@localhost</admin><hostname>broadcast</hostname>
        <listen-socket><port>{server.port}</port><bind-address>0.0.0.0</bind-address></listen-socket>
        <limits><sources>2</sources><clients>16</clients><burst-size>3840</burst-size></limits>
        <authentication>
            <source-password>{server.password}</source-password>
            <admin-user>admin</admin-user><admin-password>{secrets.token_hex(24)}</admin-password>
            <relay-password>{secrets.token_hex(24)}</relay-password>
        </authentication>
        <mount type="default"><mp3-metadata-interval>3840</mp3-metadata-interval></mount>
        <fileserve>0</fileserve>
        <paths><logdir>{root}</logdir></paths>
        <logging><errorlog>-</errorlog><accesslog>-</accesslog><loglevel>1</loglevel></logging>
    </icecast>""")
    with subprocess.Popen(["icecast2", "-c", config], **SILENT) as process:
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError("Icecast unavailable")
                try:
                    with socket.create_connection((HOST, server.port), timeout=1):
                        break
                except ConnectionRefusedError:
                    time.sleep(0.05)
            else:
                raise TimeoutError("Icecast start timed out")
            yield process
        finally:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()


def broadcast(root, lifetime, stop):
    radio = json.loads(Path("config/defaults.json").read_text())["radio"]
    server = LocalIcecast(8000, secrets.token_hex(24))
    stations = {key: StationProbe(server, key, radio) for key in ("test-a", "test-b")}
    paths = {}
    for version_id, (frequency, rate) in TONES.items():
        path = root / f"{version_id}.mp3"
        subprocess.run(
            [
                *FFMPEG,
                "-f",
                "lavfi",
                "-i",
                f"sine=f={frequency}:r={rate}:d={CLIP_SECONDS}",
                "-ac",
                "2",
                "-b:a",
                f"{radio['bitrate_kbps']}k",
                path,
            ],
            check=True,
            timeout=10,
            **SILENT,
        )
        paths[version_id] = path
    if os.getenv("ZRD_USE_MUSIC") == "1":
        paths = {"music-1": Path("/clips/04.mp3"), "music-2": Path("/clips/19.mp3")}
        if not all(p.is_file() for p in paths.values()):
            raise RuntimeError("Missing licensed P0 clips")
    with icecast(root, server) as process:
        with HTTPServer(("0.0.0.0", 8080), handler(stations, process)) as http:
            http.timeout = 0.2
            with ThreadPoolExecutor(max_workers=2) as pool:
                try:
                    # The bounded playlist also caps the in-memory event history.
                    cycles = lifetime // (2 * CLIP_SECONDS) + 1
                    pool.submit(stations["test-a"].play, list(paths) * cycles, paths.__getitem__)
                    pool.submit(
                        stations["test-b"].play, list(reversed(paths)) * cycles, paths.__getitem__
                    )
                    deadline = time.monotonic() + lifetime
                    while not stop.is_set() and time.monotonic() < deadline:
                        http.handle_request()
                finally:
                    for station in stations.values():
                        station.stop_requested.set()


def main():
    if os.getuid() == 0 or not Path("/.dockerenv").exists():
        raise SystemExit("Synthetic test requires the non-root lab container")
    lifetime = int(os.getenv("ZRD_BROADCAST_SECONDS", "3600"))
    if not 12 <= lifetime <= 3600:
        raise SystemExit("Expected 12 to 3600 seconds")
    os.umask(0o077)
    stop = Event()
    for event in (signal.SIGTERM, signal.SIGINT):
        signal.signal(event, lambda *_: stop.set())
    with TemporaryDirectory() as work:
        broadcast(Path(work), lifetime, stop)


if __name__ == "__main__":
    main()
