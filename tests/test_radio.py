"""Reproduce the P0-C experiment entirely on loopback with two tagged sine waves."""

import hashlib
import json
import re
import secrets
import socket
import subprocess
import time
from array import array
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.client import HTTPConnection
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from services.bot.card import Card
from services.radio.probe import FFMPEG, HOST, NO_TAGS, LocalIcecast, StationProbe

RADIO = json.loads(Path("config/defaults.json").read_text(encoding="utf-8"))["radio"]
BYTES_PER_MS = RADIO["bitrate_kbps"] / 8
TONES = {"a": (440, 44100), "b": (880, 48000)}


@pytest.fixture(scope="module")
def icecast():
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        server = LocalIcecast(sock.getsockname()[1], secrets.token_hex(24))
    with TemporaryDirectory() as work:
        config = Path(work) / "icecast.xml"
        config.write_text(f"""<icecast>
            <location>Test</location><admin>test@localhost</admin><hostname>icecast.test</hostname>
            <listen-socket><port>{server.port}</port><bind-address>{HOST}</bind-address></listen-socket>
            <limits><sources>3</sources><burst-size>3840</burst-size></limits>
            <authentication>
                <source-password>{server.password}</source-password>
                <admin-user>admin</admin-user><admin-password>{secrets.token_hex(24)}</admin-password>
                <relay-password>{secrets.token_hex(24)}</relay-password>
            </authentication>
            <mount type="default"><mp3-metadata-interval>3840</mp3-metadata-interval></mount>
            <fileserve>0</fileserve>
            <paths><logdir>{work}</logdir></paths>
            <logging><errorlog>error.log</errorlog><loglevel>2</loglevel></logging>
        </icecast>""")
        with subprocess.Popen(["icecast2", "-c", config]) as process:
            try:
                for _ in range(100):
                    if process.poll() is not None:
                        pytest.fail("Icecast terminated at startup. Run inside the non-root P0 image.")
                    try:
                        with socket.create_connection((HOST, server.port), timeout=1):
                            break
                    except ConnectionRefusedError:
                        time.sleep(0.05)
                else:
                    pytest.fail("Icecast startup timed out")
                yield server
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()


@pytest.fixture(scope="module")
def tones():
    with TemporaryDirectory() as work:
        paths = {v: Path(work) / f"{v}.mp3" for v in TONES}
        for version, (tone, rate) in TONES.items():
            subprocess.run(
                [*FFMPEG, "-f", "lavfi", "-i", f"sine=f={tone}:r={rate}:d=3", "-ac", "2",
                 "-metadata", f"title=P0 {tone}", "-b:a", f"{RADIO['bitrate_kbps']}k", paths[version]],
                check=True, timeout=10,
            )
        originals = [hashlib.sha256(p.read_bytes()).digest() for p in paths.values()]
        yield paths
        assert originals == [hashlib.sha256(p.read_bytes()).digest() for p in paths.values()]


def decode(mp3, *, comparison=False):
    pcm = array("h")
    result = subprocess.run(
        [*FFMPEG, "-f", "mp3", "-i", "pipe:0", "-ar", "48000", "-ac", "1", "-f", "s16le", "pipe:1"],
        input=mp3, timeout=10, capture_output=True, check=True,
    )
    if comparison:
        # Record the observed timestamp errors from mixed-rate copy. Reject other errors.
        lines = result.stderr.splitlines()
        assert all(b"non monotonically increasing dts" in line for line in lines), lines
        print(f"copy non_monotonic_dts={len(lines)}")
    else:
        assert not result.stderr, result.stderr
    pcm.frombytes(result.stdout)
    return pcm


def frequency(samples):
    crossings = sum(a < 0 <= b for a, b in zip(samples, samples[1:]))
    return crossings * 48000 / len(samples)


def quiet_ms(samples):
    # Count 1 ms blocks below -50 dBFS peak, including noncontiguous ones.
    return sum(max(map(abs, samples[i:i+48])) < 104 for i in range(0, len(samples), 48))


def test_radio_copy_comparison(tones):
    parts = [
        subprocess.check_output(
            [*FFMPEG, "-i", path, "-map", "0:a", "-c:a", "copy", *NO_TAGS], timeout=10,
        ) for path in tones.values()
    ]
    assert all(not part.startswith(b"ID3") for part in parts)
    # Sample-frequency index in the first MPEG-1 header from each part.
    rates = [(44100, 48000, 32000)[(part[2] >> 2) & 3] for part in parts]
    assert rates == [44100, 48000]
    copied = decode(b"".join(parts), comparison=True)
    gap = quiet_ms(copied[48000 * 2:48000 * 4])
    print(f"copy rates={rates} quiet_ms_at_join={gap} length_ms={len(copied)/48:.2f}")


def capture(station):
    assert station.started.wait(timeout=5)
    # Read ICY data on a separate socket from the source. Store byte offsets in audio only.
    data = bytearray()
    markers = []
    with closing(HTTPConnection(HOST, station.server.port, timeout=5)) as http:
        http.request("GET", station.mount, headers={"Icy-MetaData": "1"})
        with http.getresponse() as reply:
            assert reply.status == 200
            interval = int(reply.headers["icy-metaint"])
            assert 0 < interval <= 16000
            while len(data) < 4600 * BYTES_PER_MS:
                block = reply.read(interval)
                assert len(block) == interval
                data.extend(block)
                size = reply.read(1)[0] * 16
                if size:
                    tag = re.search(rb"StreamTitle='([^']+)'", reply.read(size))
                    if tag:
                        markers.append((tag[1].decode(), len(data), time.monotonic()))
    return bytes(data), markers


def live_frames(data):
    # Trim partial frames at both ends of a live connection. 48 kHz at 320k -> 960 bytes.
    first = data.index(b"\xff\xfb\xe4")
    frame_bytes = 960
    data = data[first:first + (len(data)-first) // frame_bytes * frame_bytes]
    assert all(data[i:i+3] == b"\xff\xfb\xe4" for i in range(0, len(data), frame_bytes))
    return data, first


def measure(station, recording, order):
    data, markers = recording
    expected = [event.marker for event in station.airings]
    assert [event.version_id for event in station.airings] == order
    assert list(dict.fromkeys(marker for marker, _, _ in markers)) == expected
    for event in station.airings:
        title = f"Тон {TONES[event.version_id][0]} Гц"
        card = Card(
            event.airing_id, event.version_id, event.sequence, title, "Синтетика", "Тест",
            "Сигнал", None, False, None, None, 0, 0,
        ).preview(event, "Synthetic_bot")
        assert card["launch_url"].endswith("?startapp=" + event.airing_id)
        assert title in card["text"] and card["version_id"] == event.version_id
    _, meta_pos, received = next(row for row in markers if row[0] == expected[1])
    lag_ms = (received - station.airings[1].sent) * 1000
    data, first = live_frames(data)
    info = json.loads(subprocess.check_output(
        ["ffprobe", "-v", "error", "-f", "mp3", "-show_entries",
         "stream=codec_name,bit_rate,sample_rate,channels", "-of", "json", "pipe:0"],
        input=data, timeout=10,
    ))["streams"][0]
    assert info == dict(codec_name="mp3", bit_rate="320000", sample_rate="48000", channels=2)
    pcm = decode(data)
    start, end = [TONES[v][0] for v in order]
    assert abs(frequency(pcm[4800:24000]) - start) < 5
    assert abs(frequency(pcm[-24000:-4800]) - end) < 5
    # Estimate transition by the first 20 ms window matching the second frequency.
    pos = next(i for i in range(4800, len(pcm)-960, 960) if abs(frequency(pcm[i:i+960])-end) < 80)
    quiet = quiet_ms(pcm[pos-4800:pos+4800])
    skew = (meta_pos - first) / BYTES_PER_MS - pos / 48
    print(f"{station.mount} {info} tone={start}->{end} quiet_ms={quiet} "
          f"icy_minus_pcm_ms={skew:.1f} metadata_arrival_ms={lag_ms:.1f}")
    assert quiet < 5
    assert abs(skew) < 650  # Local regression threshold only. WebView latency remains unknown.


class Listener:
    def __init__(self):
        self.active = None
        self.http = None

    def pause(self):
        if self.active:
            self.active.close()
            self.active = None
        if self.http:
            self.http.close()
            self.http = None

    def play(self, station):
        self.pause()
        assert station.started.wait(timeout=5)
        self.http = HTTPConnection(HOST, station.server.port, timeout=5)
        self.http.request("GET", station.mount, headers={"Connection": "close"})
        self.active = self.http.getresponse()
        assert self.active.status == 200
        return self.active


def test_radio_parallel_streams(tones, icecast):
    a = StationProbe(icecast, "one", RADIO)
    b = StationProbe(icecast, "two", RADIO)

    def fetch(version):
        if version == "missing":
            assert a.started.wait(timeout=5) and a.state == "live"
            raise ConnectionError("simulated Telegram outage")
        return tones[version]

    with ThreadPoolExecutor(max_workers=4) as pool:
        first = pool.submit(a.play, ["a", "missing", "b"], fetch)
        second = pool.submit(b.play, ["b", "a"], fetch)
        live_a, live_b = pool.submit(capture, a), pool.submit(capture, b)
        listener = Listener()
        try:
            old = listener.play(a)
            assert old.read(4096)
            other = listener.play(b)
            assert old.closed and other.read(4096)
            listener.pause()
            assert other.closed and listener.active is None
            assert a.started.wait(timeout=5)
            time.sleep(max(0, a.airings[0].sent + 3.6 - time.monotonic()))
            resumed = decode(live_frames(listener.play(a).read(24000))[0])
            assert abs(frequency(resumed[4800:-4800]) - 880) < 5
        finally:
            listener.pause()
        first.result()
        second.result()
        assert a.unavailable == ["missing"] and b.unavailable == []
        assert a.state == b.state == "ended"
        measure(a, live_a.result(), ["a", "b"])
        measure(b, live_b.result(), ["b", "a"])


def test_radio_unavailable(icecast):
    def missing(_):
        raise FileNotFoundError

    probe = StationProbe(icecast, "empty", RADIO)
    probe.play(["a"], missing)
    assert probe.state == "unavailable"
    assert probe.unavailable == ["a"]
    assert not probe.started.is_set() and not probe.airings


def test_radio_auth_failure(tones, icecast):
    server = LocalIcecast(icecast.port, secrets.token_hex(24))
    probe = StationProbe(server, "wrong", RADIO)
    with pytest.raises(ConnectionError):
        probe.play(["a"], tones.__getitem__)
    assert probe.state == "error"
    assert not probe.started.is_set() and not probe.airings


def test_radio_invalid_format_and_name():
    server = LocalIcecast(0, secrets.token_hex(24))
    with pytest.raises(ValueError):
        StationProbe(server, "one", {**RADIO, "bitrate_kbps": 192})
    with pytest.raises(ValueError):
        StationProbe(server, "../admin", RADIO)
