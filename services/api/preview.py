"""Authenticated previews of approved versions. No public file URLs or persistent copies."""

import os
import re
import tempfile
from concurrent.futures import Future
from pathlib import Path
from threading import BoundedSemaphore, Lock

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import text

from services.bot.storage import GET_FILE_MAX_BYTES, MediaRef, StorageError, TelegramStorage
from services.worker.audio_cache import AudioCache, AudioError

from .publication_read import published
from .settings import current


class PreviewSource(TelegramStorage):
    """Even an incorrect method choice cannot send or delete a Telegram message."""

    _methods = {"getFile"}

    def read(self, ref: MediaRef, cache: AudioCache) -> bytes:
        self._check_scope(ref)

        def verified(chunks):
            with cache.store(chunks, limit=ref.size, expected_sha256=ref.sha256) as item:
                if item.size_bytes != ref.size:
                    raise StorageError("integrity")
                return item.path.read_bytes()

        return self._retry(lambda: self._consume_download(ref, verified, require_unique_id=True))


class PreviewPool:
    """Concurrent requests for a single receipt share one verified download."""

    def __init__(self):
        root = Path(tempfile.gettempdir()) / f"zrd-preview-{os.getuid()}"
        self.cache = AudioCache(root, max_bytes=2 * GET_FILE_MAX_BYTES)
        self.loading = {}
        self.lock = Lock()

    def load(self, ref, token, chat_id):
        with self.lock:
            if pending := self.loading.get(ref):
                leader = False
            else:
                if len(self.loading) >= 2:
                    raise StorageError("busy")
                leader = True
                pending = self.loading[ref] = Future()
        if not leader:
            return pending.result(timeout=60)
        try:
            with PreviewSource(token, chat_id) as storage:
                content = storage.read(ref, self.cache)
            pending.set_result(content)
            return content
        except Exception:
            pending.set_exception(StorageError("unavailable"))
            raise
        finally:
            with self.lock:
                self.loading.pop(ref, None)


def _authorized(db, user, version):
    if not user.city_id:
        raise HTTPException(403, "city_required")
    if not db.scalar(text("""
        SELECT true FROM sessions WHERE digest=:digest AND user_id=:uid
            AND expires_at > clock_timestamp()
    """), {"digest": user.digest, "uid": user.id}):
        raise HTTPException(401, "invalid_session")
    if current(db).settings["feature_flags"].get("artist_music", True) is not True:
        raise HTTPException(403, "forbidden")
    row = db.execute(published(db, """
        SELECT v.bot_id, v.chat_id, v.telegram_message_id, v.telegram_file_id,
               v.telegram_file_unique_id, v.size_bytes, v.sha256
        FROM track_versions v JOIN tracks t ON t.id=v.track_id
        WHERE v.track_version_id=:version AND v.approved_at IS NOT NULL
          AND v.withdrawn_at IS NULL AND v.preview_allowed AND v.telegram_file_id IS NOT NULL
          AND (t.visible OR t.owner_id=:uid)
    """), {"version": version, "uid": user.id}).first()
    if not row:
        raise HTTPException(404, "preview_unavailable")
    return checked_ref(row)


def checked_ref(row):
    ref = MediaRef(*row)
    if (
        not ref.message_id or ref.message_id < 1
        or not ref.size or not 0 < ref.size <= GET_FILE_MAX_BYTES
        or not re.fullmatch("[0-9a-f]{64}", ref.sha256 or "")
        or not re.fullmatch("[a-zA-Z0-9_-]{1,1024}", ref.file_id or "")
        or not re.fullmatch("[a-zA-Z0-9_-]{1,1024}", ref.file_unique_id or "")
    ):
        raise HTTPException(503, "media_unavailable")
    return ref


def _channel():
    """Read-only access needs the configured storage channel, not the upload bot name."""
    configured = os.environ.get("TELEGRAM_STORAGE_CHAT_ID", "")
    if not re.fullmatch(r"-1[0-9]{12}", configured) or not (
        -1_997_852_516_352 <= int(configured) < -1_000_000_000_000
    ):
        raise HTTPException(503, "media_unavailable")
    return int(configured)


def attach_audio(api, connection, session, bot_token, check_preview):
    pool = PreviewPool()
    callers = BoundedSemaphore(4)

    @api.get("/music/audio/{track_version_id}", response_class=Response)
    def preview(track_version_id: str, request: Request,
                user=Depends(session), db=Depends(connection)):
        if request.query_params or "\x00" in track_version_id or len(track_version_id) > 128:
            raise HTTPException(422, "invalid_body")
        ref = _authorized(db, user, track_version_id)
        channel = _channel()
        if not callers.acquire(blocking=False):
            raise HTTPException(503, "media_unavailable")
        try:
            # The session dependency holds a shared users lock. Release it before network I/O.
            # Recheck the receipt, rights, session and Owner settings in a fresh transaction.
            db.commit()
            if check_preview(request) != user.telegram_id:
                raise HTTPException(401, "invalid_session")
            content = pool.load(ref, bot_token, channel)
            with db.engine.connect() as check:
                if _authorized(check, user, track_version_id) != ref:
                    raise HTTPException(404, "preview_unavailable")
            return Response(content, media_type="audio/mpeg", headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
                "Content-Disposition": "inline",
            })
        except (StorageError, AudioError, OSError):
            raise HTTPException(503, "media_unavailable") from None
        finally:
            callers.release()
