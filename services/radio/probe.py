"""P0 only. A finite Icecast source connecting locally to short synthetic fixtures."""

import base64
import re
import socket
import subprocess
import time
from collections.abc import Callable, Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.client import HTTPConnection
from pathlib import Path
from queue import SimpleQueue
from threading import Event
from urllib.parse import urlencode
from uuid import uuid4

HOST = "127.0.0.1"
RATE = 48_000
FRAME_SAMPLES = 1152  # MPEG-1 Layer III
RAW = ["-f", "s16le", "-ar", str(RATE), "-ac", "2"]
FFMPEG = ["ffmpeg", "-nostdin", "-v", "error", "-xerror"]
NO_TAGS = ["-map_metadata", "-1", "-id3v2_version", "0", "-write_xing", "0", "-f", "mp3", "pipe:1"]


@dataclass(frozen=True)
class Airing:
    sequence: int
    version_id: str
    sample_offset: int
    sent: float
    server_start_at: datetime
    airing_id: str = field(default_factory=lambda: uuid4().hex)

    @property
    def marker(self) -> str:
        return f"{self.sequence}-{self.version_id}-{self.airing_id}"


@dataclass(frozen=True)
class LocalIcecast:
    port: int
    password: str = field(repr=False)

    def _auth(self) -> str:
        return "Basic " + base64.b64encode(f"source:{self.password}".encode()).decode()

    def connect(self, sock: socket.socket, mount: str) -> None:
        sock.sendall(
            (f"SOURCE {mount} HTTP/1.0\r\nAuthorization: {self._auth()}\r\n"
             "Content-Type: audio/mpeg\r\nIce-Public: 0\r\n\r\n").encode()
        )
        with sock.makefile("rb") as response:
            if response.readline(256).split()[1:2] != [b"200"]:
                raise ConnectionError("Icecast rejected source")

    def set_title(self, mount: str, marker: str) -> None:
        query = urlencode({"mount": mount, "mode": "updinfo", "song": marker})
        with closing(HTTPConnection(HOST, self.port, timeout=3)) as http:
            http.request("GET", "/admin/metadata?" + query, headers={"Authorization": self._auth()})
            reply = http.getresponse()
            if reply.status != 200 or b"<return>1</return>" not in reply.read(4096):
                raise ConnectionError("Icecast metadata not accepted")


class StationProbe:
    """One encoder per mount. A failed fetch never emits a track marker."""

    def __init__(self, server: LocalIcecast, name: str, settings: Mapping):
        if not re.fullmatch(r"[a-z0-9-]+", name):
            raise ValueError("Invalid station name")
        if (
            settings["audio_codec"] != "mp3" or settings["bitrate_kbps"] != 320
            or settings["bitrate_mode"] != "cbr" or settings["channels"] != 2
            or RATE not in settings["sample_rates_hz"]
        ):
            raise ValueError("Unsupported P0 encoder format")
        self.mount = f"/{name}.mp3"
        self.server = server
        self.bps = settings["bitrate_kbps"] * 1000
        self.airings: list[Airing] = []
        self.unavailable: list[str] = []
        self.boundaries = SimpleQueue()
        self.started = Event()
        self.stop_requested = Event()
        self.state = "idle"

    def _feed(self, output, versions: Iterable[str], fetch: Callable[[str], Path]) -> None:
        samples = 0
        with output:
            for version in versions:
                if self.stop_requested.is_set():
                    return
                if not re.fullmatch(r"[a-z0-9-]{1,48}", version):
                    raise ValueError("Invalid fixture ID")
                try:
                    # Restrict FFmpeg to local MP3 fixtures, no arbitrary protocol or playlists.
                    path = fetch(version).resolve(strict=True)
                    pcm = subprocess.run(
                        [*FFMPEG, "-protocol_whitelist", "file", "-f", "mp3", "-i", path,
                         "-map", "0:a:0", "-t", "10.1", *RAW, "pipe:1"],
                        stdout=subprocess.PIPE, check=True, timeout=10,
                    ).stdout
                except (OSError, subprocess.SubprocessError):
                    self.unavailable.append(version)
                    continue
                if not pcm or len(pcm) > RATE * 4 * 10:
                    raise ValueError("Use synthetic fixtures up to 10 seconds")
                self.boundaries.put((samples, version))
                output.write(pcm)
                samples += len(pcm) // 4  # 16-bit stereo

    def _send(self, sock: socket.socket, stream) -> None:
        frame_size = self.bps * FRAME_SAMPLES // (RATE * 8)
        samples = 0
        pending = None
        while frame := stream.read(frame_size):
            if len(frame) != frame_size:
                raise ValueError("Incomplete MP3 frame")
            if not samples:
                self.server.connect(sock, self.mount)
                start = time.monotonic()
            if self.stop_requested.wait(max(0, start + samples / RATE - time.monotonic())):
                return
            sock.sendall(frame)
            if pending is None and not self.boundaries.empty():
                pending = self.boundaries.get()
            if pending and samples >= pending[0]:
                event = Airing(len(self.airings) + 1, pending[1], samples,
                               time.monotonic(), datetime.now(UTC))
                self.server.set_title(self.mount, event.marker)
                self.airings.append(event)
                self.state = "live"
                self.started.set()
                pending = None
            samples += FRAME_SAMPLES

    def play(self, versions: Iterable[str], fetch: Callable[[str], Path]) -> None:
        if self.state != "idle":
            raise RuntimeError("Probe is single-use")
        self.state = "starting"
        encode = [
            *FFMPEG, "-probesize", "32", "-analyzeduration", "1", *RAW, "-i", "pipe:0",
            "-c:a", "libmp3lame", "-b:a", str(self.bps), "-reservoir", "0", *NO_TAGS,
        ]
        try:
            with socket.create_connection((HOST, self.server.port), timeout=5) as sock:
                with subprocess.Popen(encode, stdin=subprocess.PIPE, stdout=subprocess.PIPE) as proc:
                    with ThreadPoolExecutor(max_workers=1) as writer:
                        result = writer.submit(self._feed, proc.stdin, versions, fetch)
                        try:
                            self._send(sock, proc.stdout)
                            if not self.stop_requested.is_set():
                                result.result()
                                if proc.wait(timeout=5):
                                    raise RuntimeError("Encoder failed")
                        finally:
                            if proc.poll() is None:
                                proc.kill()
            if self.stop_requested.is_set():
                self.state = "stopped"
            else:
                self.state = "ended" if self.airings else "unavailable"
        except Exception:
            self.state = "error"
            raise
