"""First closed station. PostgreSQL owns eligibility and history, Icecast confirms starts."""

from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import datetime
import fcntl
import hmac
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import socket
import sys
from threading import Event, Lock, Thread
import time
from uuid import UUID, uuid4

from sqlalchemy import create_engine, text

from services.api.publication_read import effective
from services.api.votes import rating_source
from services.api import ai_labels, station_catalog
from services.api.settings import current, rotation_schema_ready
from services.bot.storage import GET_FILE_MAX_BYTES, MediaRef, StorageError, TelegramStorage
from services.worker.audio import _decode, mpeg_frames
from services.worker.audio_cache import AudioCache, AudioError
from .rotation import CatalogVersion, RotationDecision, plan


AIR = Path("/air")
AUTH = Path("/auth/source")
REDIS = "/run/zrd-redis/redis.sock"
MOUNT = "/main.mp3"
INTERVAL = 3840


def _require(ok):
    if not ok:
        raise ValueError("invalid_live_configuration")


def _tmpfs(path):
    with open("/proc/self/mountinfo", "rb") as mounts:
        for line in mounts:
            left, right = line.split(b" - ", 1)
            if left.split()[4] == os.fsencode(path) and right.split()[0] == b"tmpfs":
                return
    raise ValueError("tmpfs_required")


def _key(path):
    """Keep the per-mount key across restarts of only one of the two containers."""
    if not path.exists():
        with path.open("x", encoding="ascii") as target:
            target.write(secrets.token_hex(32))
        path.chmod(0o640)
    _require(not path.is_symlink() and path.is_file() and path.stat().st_size == 64)
    value = path.read_text("ascii")
    _require(re.fullmatch("[a-f0-9]{64}", value))
    return value


def icecast():
    _tmpfs(AUTH.parent)
    _tmpfs("/tmp")
    config = Path("/tmp/icecast.xml")
    config.write_text(f"""<icecast>
      <location>Closed</location><admin>radio@localhost</admin><hostname>icecast</hostname>
      <listen-socket><port>8000</port><bind-address>0.0.0.0</bind-address></listen-socket>
      <limits><sources>1</sources><clients>16</clients><burst-size>{INTERVAL}</burst-size></limits>
      <authentication>
        <source-password>{_key(AUTH)}</source-password>
        <admin-user>admin</admin-user><admin-password>{secrets.token_hex(32)}</admin-password>
        <relay-password>{secrets.token_hex(32)}</relay-password>
      </authentication>
      <mount type="normal">
        <mount-name>{MOUNT}</mount-name><public>0</public>
        <mp3-metadata-interval>{INTERVAL}</mp3-metadata-interval>
      </mount>
      <fileserve>0</fileserve>
      <paths><logdir>/tmp</logdir></paths>
      <logging><errorlog>-</errorlog><accesslog>-</accesslog><loglevel>1</loglevel></logging>
    </icecast>""", encoding="ascii")
    os.execve("/usr/bin/icecast2", ["icecast2", "-c", str(config)], {"PATH": "/usr/bin:/bin"})


def redis(*args):
    """Local ephemeral failure/backoff cache. Only fixed commands, no persistence."""
    words = [str(arg).encode("ascii") for arg in args]
    request = f"*{len(words)}\r\n".encode() + b"".join(
        f"${len(word)}\r\n".encode() + word + b"\r\n" for word in words
    )
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(1)
        conn.connect(REDIS)
        conn.sendall(request)
        with conn.makefile("rb") as stream:
            reply = stream.readline(64)
        _require(reply in (b"+PONG\r\n", b"+OK\r\n", b":0\r\n", b":1\r\n"))
        return reply != b":0\r\n"


@dataclass(frozen=True)
class Track:
    version: str
    ref: MediaRef
    seconds: float
    station: str = "main"
    decision: RotationDecision | None = field(default=None, compare=False)
    settings_revision: int | None = field(default=None, compare=False)

    @property
    def cooldown(self):
        return "zrd:" + self.station + ":defer:" + self.ref.sha256


@dataclass
class Item:
    track: Track
    path: Path
    expires: float
    marker: str = ""
    handed_off_at: datetime | None = None
    started: bool = False
    confirmed: Event = field(default_factory=Event)

    def remove(self):
        self.path.unlink(missing_ok=True)


class StationStorage(TelegramStorage):
    _methods = {"getFile"}

    def prepare(self, track, limits, cache):
        ref = track.ref
        self._check_scope(ref)
        _require(ref.size <= limits["max_storage_bytes"] and limits["format"] == "mp3"
                 and limits["bitrate_kbps"] == 320 and limits["bitrate_mode"] == "cbr"
                 and limits["channels"] == 2 and 0 < track.seconds <= limits["max_duration_seconds"])
        target = AIR / f"air-{uuid4().hex}.mp3"

        def verify(chunks):
            with cache.store(chunks, limit=ref.size, expected_sha256=ref.sha256) as item:
                _require(item.size_bytes == ref.size)
                frames = mpeg_frames(item, limits)
                samples, channels = _decode(item.path, frames.sample_rate, 320)
                duration = samples / frames.sample_rate
                _require(channels == 2 and frames.sample_rate in (44100, 48000)
                         and 0 < duration <= min(limits["max_duration_seconds"], 480)
                         and abs(duration - track.seconds) < 0.1)
                # Only MPEG frames go to the encoder. No tags, APIC, paths or private metadata.
                with target.open("xb") as output:
                    output.writelines(frames.chunks(item.path))
                target.chmod(0o640)

        try:
            self._retry(lambda: self._consume_download(ref, verify, require_unique_id=True))
            return Item(track, target, time.monotonic() + 540)
        except BaseException:
            target.unlink(missing_ok=True)
            raise


CATALOG_SOURCE = """
    WITH latest AS (
        SELECT DISTINCT ON (track_id) * FROM track_versions
        WHERE approved_at IS NOT NULL ORDER BY track_id, version_no DESC
    ), played AS (
        SELECT track_version_id, max(created_at) AS last_play
        FROM playback_sessions WHERE station_id=:station GROUP BY track_version_id
    )
    SELECT v.track_version_id, v.bot_id, v.chat_id, v.telegram_message_id,
           v.telegram_file_id, v.telegram_file_unique_id, v.size_bytes, v.sha256,
           u.duration_seconds, p.last_play IS NULL OR
               p.last_play <= clock_timestamp() - :hours * interval '1 hour' AS eligible
           {columns}
    FROM latest v JOIN tracks t ON t.id=v.track_id
    JOIN live_uploads u ON u.track_version_id=v.track_version_id
       AND u.track_id=v.track_id AND u.owner_id=t.owner_id
    LEFT JOIN played p ON p.track_version_id=v.track_version_id
    {votes}
    WHERE t.visible AND v.withdrawn_at IS NULL AND v.broadcast_allowed
      AND u.status='approved' AND u.rights_music AND u.rights_radio
      AND v.bot_id=:bot AND v.chat_id=:chat
      AND v.telegram_message_id>0 AND v.size_bytes BETWEEN 1 AND :max_bytes
      AND length(v.telegram_file_id) BETWEEN 1 AND 1024 AND v.telegram_file_id ~ '^[A-Za-z0-9_-]+$'
      AND length(v.telegram_file_unique_id) BETWEEN 1 AND 1024
      AND v.telegram_file_unique_id ~ '^[A-Za-z0-9_-]+$'
      AND v.sha256 IS NOT NULL AND u.duration_seconds>0 AND u.duration_seconds<=:max_duration
      AND (CAST(:genre AS text) IS NULL OR lower(v.genre)=lower(:genre))
    ORDER BY eligible DESC, CASE WHEN :premiere THEN p.last_play IS NULL ELSE false END DESC,
             p.last_play ASC NULLS LAST, v.approved_at, v.track_version_id
"""
CATALOG = CATALOG_SOURCE.format(columns="", votes="")
ROTATION_CATALOG = CATALOG_SOURCE.format(
    columns=",v.status,v.approved_at,p.last_play,COALESCE(scores.likes,0) AS likes,"
            "COALESCE(scores.dislikes,0) AS dislikes",
    votes="""LEFT JOIN (
        SELECT track_version_id,count(*) FILTER(WHERE value=1) AS likes,
               count(*) FILTER(WHERE value=-1) AS dislikes
        FROM feedback_events WHERE active GROUP BY track_version_id
    ) scores ON scores.track_version_id=v.track_version_id""",
)


def _eligible_track(row, station, decision=None, revision=None):
    return Track(row.track_version_id, MediaRef(*row[1:8]), row.duration_seconds,
                 station, decision, revision)


def station_filter(station):
    if station in ("ai","release"):
        return station
    if station=="main" and os.environ.get("ZRD_SPLIT_STATIONS")=="1":
        return "main"
    return None


def _rotation_track(db, params, config):
    catalog = ROTATION_CATALOG.replace("feedback_events", rating_source(db)+" e")
    sql = station_catalog.route(db, catalog, station_filter(params["station"]))
    rows = {row.track_version_id: row for row in db.execute(text(effective(db, sql)), params)
            if re.fullmatch("[A-Za-z0-9_-]{1,128}", row.track_version_id)}
    if not rows:
        return None
    prior = db.execute(text("""
        SELECT weights,credit FROM zrd_extensions.rotation_decisions
        WHERE station_id=:station ORDER BY sequence DESC LIMIT 1
    """), params).first()
    cooldown = {}

    def available(version):
        track = _eligible_track(rows[version], params["station"])
        if track.cooldown not in cooldown:
            cooldown[track.cooldown] = redis("EXISTS", track.cooldown)
        return not cooldown[track.cooldown]

    now = db.scalar(text("SELECT clock_timestamp()"))
    candidates = [CatalogVersion(row.track_version_id, row.status, row.approved_at, row.last_play,
                                 row.likes, row.dislikes) for row in rows.values()]
    decision = plan(candidates, config.settings, now, prior, available)
    if decision:
        return _eligible_track(rows[decision.version_id], params["station"], decision, config.revision)
    return None


def select_track(db, bot, chat, *, station="main", genre=None):
    _require(re.fullmatch(r"[a-z0-9_-]{1,63}", station) is not None)
    config = current(db)
    settings = config.settings
    radio, limits = settings["radio"], settings["uploads"]
    _require(radio["audio_codec"] == "mp3" and radio["bitrate_kbps"] == 320
             and radio["bitrate_mode"] == "cbr" and radio["channels"] == 2
             and 48000 in radio["sample_rates_hz"])
    if radio["broadcast_enabled_mode"] != "24_7" or redis("EXISTS", f"zrd:{station}:pause"):
        return None, limits
    params = {
        "bot": bot, "chat": chat, "max_bytes": min(GET_FILE_MAX_BYTES, limits["max_storage_bytes"]),
        "max_duration": min(480, limits["max_duration_seconds"]),
        "hours": radio["min_repeat_interval_hours"], "premiere": radio["premiere_priority"],
        "station": station, "genre": genre,
    }
    if settings["feature_flags"].get("weighted_rotation") is True and rotation_schema_ready(db):
        return _rotation_track(db, params, config), limits
    sql = station_catalog.route(db, CATALOG, station_filter(station))
    rows = db.execute(text(effective(db, sql)), params)
    for row in rows:
        if not row.eligible and not radio["allow_repeat_when_insufficient_tracks"]:
            break
        if not re.fullmatch("[A-Za-z0-9_-]{1,128}", row.track_version_id):
            continue
        track = _eligible_track(row, station)
        if not redis("EXISTS", track.cooldown):
            return track, limits
    return None, limits


def _end(db, station="main"):
    db.execute(text("""
        UPDATE playback_sessions SET ends_at=greatest(created_at,clock_timestamp())
        WHERE station_id=:station AND ends_at > clock_timestamp()
    """), {"station": station})


def register(db, item):
    """Only invoked after the exact marker was heard in real ICY frames."""
    sequence, playback = item.marker.split("-", 1)[0], item.marker.rsplit("-", 1)[1]
    station = item.track.station
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": "zrd.radio." + station})
    _end(db, station)
    written = db.scalar(text("""
        INSERT INTO playback_sessions
          (playback_session_id, track_version_id, station_id, sequence, ends_at)
        SELECT :id,:version,:station,:sequence,clock_timestamp() + :duration * interval '1 second'
        WHERE NOT EXISTS (SELECT FROM playback_sessions WHERE station_id=:station AND sequence>=:sequence)
        RETURNING true
    """), dict(id=UUID(playback), version=item.track.version, sequence=int(sequence),
               station=station, duration=item.track.seconds))
    _require(written is True)
    if item.track.decision:
        _record_rotation(db, item, UUID(playback), int(sequence))


def _record_rotation(db, item, airing_id, sequence):
    decision = item.track.decision
    args = {"id": airing_id, "seq": sequence, "version": item.track.version,
            "station": item.track.station, "revision": item.track.settings_revision,
            "reason": decision.reason, "bucket": decision.bucket, "handed_off": item.handed_off_at,
            "weight": json.dumps(decision.weights), "credit": json.dumps(decision.credit)}
    sql = """
        INSERT INTO zrd_extensions.rotation_decisions(
            playback_id,station_id,sequence,track_version_id,settings_revision,reason,bucket,
            weights,credit,handed_off_at,eligible_at_confirmation)
        VALUES (:id,:station,:seq,:version,:revision,:reason,:bucket,CAST(:weight AS jsonb),
            CAST(:credit AS jsonb),:handed_off,EXISTS(
                SELECT FROM live_uploads u JOIN track_versions v USING(track_version_id)
                JOIN tracks t ON t.id=v.track_id
                WHERE v.track_version_id=:version AND v.approved_at IS NOT NULL
                    AND v.broadcast_allowed AND v.withdrawn_at IS NULL AND t.visible
                    AND u.status='approved' AND u.rights_music AND u.rights_radio
                    AND NOT EXISTS(SELECT FROM track_versions newer
                        WHERE newer.track_id=v.track_id AND newer.approved_at IS NOT NULL
                            AND newer.version_no>v.version_no)))
    """
    db.execute(text(ai_labels.route(db,sql,"ai" if item.track.station=="ai" else "main")), args)


def markers(response):
    """Read the actual private mount as a monitor. Do not retain bytes or report a listener."""
    _require(response.status == 200 and response.getheader("icy-metaint") == str(INTERVAL))
    while True:
        audio = response.read(INTERVAL)
        if len(audio) != INTERVAL:
            return
        size = response.read(1)
        if not size:
            return
        if not size[0]:
            continue
        metadata = response.read(size[0] * 16)
        _require(len(metadata) == size[0] * 16)
        match = re.search(rb"StreamTitle='([1-9][0-9]{0,14}-[A-Za-z0-9_-]{1,128}-[a-f0-9]{32})';",
                          metadata)
        if match and audio.count(b"\xff\xfb\xe4") >= 3:
            yield match[1].decode("ascii")


class Scheduler:
    """One bounded look-ahead slot. A fetch or hand-off never counts as a playback."""

    def __init__(self, engine, storage, cache, *, station="main", genre=None):
        self.engine, self.storage, self.cache = engine, storage, cache
        self.station = station
        self.genre = genre
        self.lock = Lock()
        self.wake = Event()
        self.ready = self.issued = self.active = None

    def pick(self, db):
        return select_track(db, self.storage._bot_id, self.storage._chat_id,
                            station=self.station, genre=self.genre)

    def prepare(self):
        with self.lock:
            for name in ("ready", "issued", "active"):
                item = getattr(self, name)
                if item and item.expires < time.monotonic():
                    item.remove()
                    setattr(self, name, None)
            if self.ready or self.issued:
                return
        with self.engine.connect() as db:
            track, limits = self.pick(db)
        if not track:
            return
        try:
            item = self.storage.prepare(track, limits, self.cache)
        except (StorageError, AudioError, ValueError, OSError) as exc:
            retry = getattr(exc, "retry_after", None)
            redis("SET", f"zrd:{self.station}:pause" if retry else track.cooldown, 1, "EX", retry or 30)
            return
        with self.lock:
            self.ready = item

    def take(self):
        with self.lock:
            item = self.ready
            if not item or self.issued:
                return None
            # Recheck approval, latest version, receipt, rotation and rights at the boundary.
            with self.engine.begin() as db:
                current_track, _ = self.pick(db)
                if current_track == item.track:
                    # Ordered with the existing author withdrawal and moderation locks.
                    owner = db.scalar(text("""
                        SELECT owner_id FROM live_uploads WHERE track_version_id=:version FOR SHARE NOWAIT
                    """), {"version": item.track.version})
                    if owner:
                        locked = db.scalar(text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 1))"),
                                           {"key": "uploads:" + str(owner)})
                        if not locked:
                            return None
                        current_track, _ = self.pick(db)
                    else:
                        current_track = None
                if (item.track != current_track or not item.path.is_file()
                        or time.monotonic() >= item.expires):
                    self.ready = None
                    item.remove()
                    return None
                item.track = current_track
                if current_track.decision:
                    item.handed_off_at = db.scalar(text("SELECT clock_timestamp()"))
                sequence = db.scalar(text("""
                    SELECT coalesce(max(sequence),0)+1 FROM playback_sessions WHERE station_id=:station
                """), {"station": self.station})
            _require(0 < sequence < 10**15)
            item.marker = f"{sequence}-{item.track.version}-{uuid4().hex}"
            # Liquidsoap may reserve the successor as soon as the current file starts.
            # The decoder can reopen that file only at the actual track boundary.
            boundary = self.active.expires if self.active else time.monotonic()
            item.expires = max(boundary, time.monotonic()) + 15
            self.ready, self.issued = None, item
            # This is a revocable reservation, not a decoder path.
            return item.marker

    def refresh(self):
        # The decoder polls /next once per second even during a long track.
        # Check the reserved successor without keeping a DB transaction alive.
        item = self.issued
        if not item or item.started:
            return
        with self.engine.connect() as db:
            chosen, _ = self.pick(db)
        with self.lock:
            if self.issued is item and not item.started and chosen != item.track:
                item.remove()
                self.issued = None

    @contextmanager
    def grant(self, marker):
        # Keep the *upload* row shared only between the final hand-off and the first
        # audible ICY packet. An author withdrawal takes FOR UPDATE on that row.
        # Neither the recording nor the actual playback transaction is locked.
        with self.engine.begin() as db:
            with self.lock:
                item = self.issued
                uri = None
                if item and item.marker == marker and not item.started:
                    db.execute(text("SET LOCAL idle_in_transaction_session_timeout='4s'"))
                    owner = db.scalar(text("""
                        SELECT owner_id FROM live_uploads WHERE track_version_id=:version FOR SHARE NOWAIT
                    """), {"version":item.track.version})
                    chosen, _ = self.pick(db)
                    if not owner or chosen != item.track or not item.path.is_file() or item.expires<=time.monotonic():
                        self.issued = None
                        item.remove()
                    else:
                        item.track = chosen
                        item.started = True
                        item.expires = time.monotonic()+3.5
                        if chosen.decision:
                            item.handed_off_at = db.scalar(text("SELECT clock_timestamp()"))
                        uri = f'annotate:title="{item.marker}":{item.path}'
                        self.wake.set()
            try:
                yield uri
            finally:
                if uri and not item.confirmed.wait(max(0,min(3.5,item.expires-time.monotonic()))):
                    # Do not leave a usable unopened path past the guard timeout.
                    with self.lock:
                        if self.issued is item:
                            item.remove()
                            self.issued = None

    def dispatch(self, send):
        self.refresh()
        reserved = self.issued
        marker = reserved.marker if reserved else self.take()
        if not marker:
            return send(None)
        with self.lock:
            # expires has a two-second safety margin. Do not grant a decoder
            # path for a queued successor several minutes before its start.
            if self.active and self.active.expires-time.monotonic() > 4.5:
                return send(None)
        with self.grant(marker) as uri:
            return send(uri)

    def heard(self, marker):
        with self.lock:
            item = self.issued
            if not item or not item.started or marker != item.marker or time.monotonic() >= item.expires:
                return
            with self.engine.begin() as db:
                register(db, item)
            item.confirmed.set()
            if self.active:
                self.active.remove()
            item.expires = time.monotonic() + item.track.seconds + 2
            self.active, self.issued = item, None

    def monitor(self):
        while True:
            self.wake.wait()
            try:
                with self.lock:
                    if not self.issued and not self.active:
                        self.wake.clear()
                        continue
                with closing(HTTPConnection("icecast", 8000, timeout=4)) as client:
                    client.request("GET", MOUNT, headers={"Icy-MetaData": "1"})
                    with client.getresponse() as response:
                        for marker in markers(response):
                            self.heard(marker)
                with self.lock:
                    if self.active:
                        with self.engine.begin() as db:
                            _end(db, self.station)
                        self.active.remove()
                        self.active = None
            except Exception:
                # Do not publish a guessed start or leak upstream details.
                time.sleep(0.25)

    def run(self):
        while True:
            try:
                self.prepare()
            except Exception:
                pass  # DB, Redis or storage outage. No synthetic fallback.
            time.sleep(1)


def handler(station, key):
    class Internal(BaseHTTPRequestHandler):
        timeout = 2

        def log_message(self, *_):
            pass

        def do_GET(self):
            status, body = 503, b""
            try:
                if self.path == "/health":
                    with station.engine.connect() as db:
                        _require(db.scalar(text("SELECT 1")) == 1 and redis("PING"))
                    status = 200
                elif self.path == "/next" and hmac.compare_digest(self.headers.get("X-Air-Key", ""), key):
                    return station.dispatch(lambda uri: self.reply(200,uri.encode("ascii")) if uri
                                            else self.reply(204,b""))
                else:
                    status = 404
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception:
                pass
            self.reply(status,body)

        def reply(self,status,body):
            self.send_response(status)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            self.wfile.flush()
            self.connection.shutdown(socket.SHUT_WR)

    return Internal


def serve(engine, storage):
    station_id = os.environ.get("ZRD_STATION_ID","main")
    _require(station_id in {"main","ai","release"})
    if station_id=="release":
        _require(os.environ.get("ZRD_SPLIT_STATIONS")=="1")
    _tmpfs(AIR)
    _tmpfs("/tmp")
    with (AIR / "lock").open("a") as leader:
        fcntl.flock(leader, fcntl.LOCK_EX | fcntl.LOCK_NB)
        resume = None
        enabled = station_id!="main" or os.environ.get("ZRD_PUBLICATION_READER") == "1"
        if enabled:
            from .handoff import heartbeat, restore
            if station_id=="main":
                resume = restore(engine, AIR)
        for path in AIR.iterdir():
            if resume and path == resume.path:
                continue
            if re.fullmatch(r"air-[0-9a-f]{32}\.mp3", path.name):
                path.unlink()
        key = _key(AIR / "key")
        cache = AudioCache(Path("/tmp/intake"), max_bytes=GET_FILE_MAX_BYTES)
        station = Scheduler(engine, storage, cache, station=station_id)
        station.active = resume
        with ThreadingHTTPServer(("0.0.0.0", 8091), handler(station, key)) as http:
            Thread(target=station.monitor, daemon=True).start()
            Thread(target=station.run, daemon=True).start()
            if enabled:
                Thread(target=heartbeat, args=(station,), daemon=True).start()
            http.serve_forever()


def main():
    os.umask(0o077)
    if sys.argv[1:] == ["icecast"]:
        icecast()
    elif sys.argv[1:] == ["health"]:
        with closing(HTTPConnection("127.0.0.1", 8091, timeout=2)) as client:
            client.request("GET", "/health")
            _require(client.getresponse().status == 200)
    elif sys.argv[1:] == ["scheduler"]:
        from services.api.__main__ import telegram_token

        _require(os.environ["TELEGRAM_PROXY_URL"] == "unix:///run/zrd-telegram/api.sock")
        chat = int(os.environ["TELEGRAM_STORAGE_CHAT_ID"])
        _require(-1_997_852_516_352 <= chat < -1_000_000_000_000)
        engine = create_engine(os.environ["DATABASE_URL"], hide_parameters=True, pool_pre_ping=True,
                               connect_args={"connect_timeout": 3, "options": "-c statement_timeout=2000"})
        with StationStorage(telegram_token(), chat) as storage:
            serve(engine, storage)
    else:
        raise ValueError("invalid_mode")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit(2) from None
