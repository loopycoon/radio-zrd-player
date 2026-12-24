"""Prepare and verify one replacement document. Never change the published pointer here."""
from collections.abc import Callable, Mapping
from hashlib import sha256
import json
import os
import re
import subprocess
from threading import BoundedSemaphore
from typing import Literal
from urllib.parse import quote

import httpx

from services.bot.storage import GET_FILE_MAX_BYTES, MediaRef, StorageError, TelegramStorage
from services.worker.artwork import APIC_LIMIT
from services.worker.audio import AudioError
from services.worker.tags import LINK_FRAMES, TEXT_FRAMES, PreparedTrack, prepare_track

from .preview import PreviewPool, PreviewSource


def _validate_receipt(ref, bot, channel):
    if not isinstance(ref, MediaRef):
        raise StorageError("integrity")
    if (type(ref.bot_id) is not int or ref.bot_id != bot
            or type(ref.chat_id) is not int or ref.chat_id != channel):
        raise StorageError("wrong_scope")
    if (type(ref.message_id) is not int or ref.message_id <= 0
            or type(ref.size) is not int or not 0 < ref.size <= GET_FILE_MAX_BYTES
            or not isinstance(ref.sha256, str) or not re.fullmatch("[0-9a-f]{64}", ref.sha256)
            or not all(isinstance(s, str) and re.fullmatch("[a-zA-Z0-9_-]{1,1024}", s)
                       for s in (ref.file_id, ref.file_unique_id))):
        raise StorageError("integrity")


def _check_jpeg(jpeg):
    """Decode only the freshly generated APIC. No access to files, URLs or inherited secrets."""
    side, size = APIC_LIMIT
    if not isinstance(jpeg, bytes) or not 100 <= len(jpeg) <= size:
        raise AudioError("invalid_cover")
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-max_alloc", "10000000", "-threads", "1",
             "-max_pixels", str(side * side), "-protocol_whitelist", "pipe", "-f", "jpeg_pipe",
             "-show_entries", "frame=width,height", "-of", "json", "-i", "pipe:0"],
            input=jpeg, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=True,
            env={"PATH": os.defpath, "LC_ALL": "C"}, timeout=9,
        )
        frame, = json.loads(probe.stdout)["frames"]
        if probe.stderr or not 0 < frame["width"] == frame["height"] <= side:
            raise AudioError("invalid_cover")
    except (OSError, subprocess.TimeoutExpired):
        raise AudioError("media_unavailable") from None
    except (ValueError, KeyError, TypeError, subprocess.CalledProcessError):
        raise AudioError("invalid_cover") from None


def verified_tags(prepared: PreparedTrack, tags: Mapping, jpeg: bytes | None):
    """Compare the parsed ID3v2.3 content against the intended public card."""
    from .retag import inspect_written_tag

    fields, cover = inspect_written_tag(prepared.path)
    expected = []
    for key, name in TEXT_FRAMES:
        if tags.get(key):
            frame = name if len(name) == 4 and name.startswith("T") else "TXXX"
            expected.append({"frame":frame, "label":name, "value":tags[key]})
    for field, role in LINK_FRAMES:
        for label, url in tags.get(field, ()):
            expected.append({"frame":"WXXX", "label":f"{role}: {label}",
                             "value":quote(url, safe=":/?#[]@!$&'()*+,;=%")})
    if fields != expected:
        raise AudioError("invalid_metadata")
    if jpeg is None:
        if cover is not None:
            raise AudioError("invalid_cover")
    else:
        if (not cover or cover["mime"] != "image/jpeg" or cover["size_bytes"] != len(jpeg)
                or cover["sha256"] != sha256(jpeg).hexdigest()):
            raise AudioError("invalid_cover")
        _check_jpeg(jpeg)
    return fields, cover


class _SingleSend(TelegramStorage):
    """Only channel health checks and one transmission. No delete, no write retry."""

    _methods = {"getMe", "getChat", "getChatMember", "sendDocument"}

    def _retry(self, operation, *, write=False):
        if not write:
            return super()._retry(operation)
        try:
            return operation()
        except (httpx.HTTPError, httpx.StreamError, httpx.InvalidURL, OSError):
            raise StorageError("delivery_unknown") from None

    def stage(self, source, prepared, before_send, on_receipt):
        self.health()
        with prepared.path.open("rb") as media:
            data = media.read(GET_FILE_MAX_BYTES + 1)
        if (len(data) != prepared.size_bytes or len(data) > GET_FILE_MAX_BYTES
                or sha256(data).hexdigest() != prepared.sha256):
            raise StorageError("integrity")
        before_send()
        receipt = self._upload(data, prepared.sha256)
        try:
            _validate_receipt(receipt, self._bot_id, self._chat_id)
        except StorageError:
            raise StorageError("delivery_unknown") from None
        if (receipt.message_id == source.message_id or receipt.file_id == source.file_id
                or receipt.file_unique_id == source.file_unique_id
                or receipt.sha256 != prepared.sha256 or receipt.size != prepared.size_bytes):
            raise StorageError("delivery_unknown")
        on_receipt(receipt)
        return receipt


class RetagStorage:
    """Only the calling transaction can approve a verified receipt for publication.

    before_send must atomically recheck permission, expected revision and claim a
    single attempt in the durable ledger. on_receipt must store an *unverified*
    receipt. Never retry a claimed write after an interrupted or ambiguous result.
    If the receipt exists, retry only verify(). An identical file reuses the
    existing checked receipt without either callback.
    """

    def __init__(self, bot_token, artwork):
        self._token = bot_token
        self._artwork = artwork
        self._pool = PreviewPool()
        self._slots = BoundedSemaphore(2)

    def _read(self, ref, channel):
        with PreviewSource(self._token, channel) as reader:
            _validate_receipt(ref, reader._bot_id, channel)
            # A fresh getFile and actual download with matching file_unique_id.
            try:
                data = reader.read(ref, self._pool.cache)
            except AudioError as error:
                if error.code == "cache_full":
                    raise
                raise StorageError("integrity") from None
        if len(data) != ref.size or sha256(data).hexdigest() != ref.sha256:
            raise StorageError("integrity")
        return data

    def verify(self, ref: MediaRef) -> MediaRef:
        """Read only a previously staged receipt, never resend a document."""
        from .uploads import _storage

        if not self._slots.acquire(blocking=False):
            raise StorageError("busy")
        try:
            self._read(ref, _storage()[0])
            return ref
        finally:
            self._slots.release()

    def replace(
        self, *, source: MediaRef, audio_sha256: str | None,
        tags: Mapping, cover: MediaRef | Literal["standard"] | None, limits: Mapping,
        before_send: Callable[[], None], on_receipt: Callable[[MediaRef], None],
    ) -> MediaRef:
        from .uploads import _storage

        if not callable(before_send) or not callable(on_receipt):
            raise StorageError("missing_ledger")
        if not self._slots.acquire(blocking=False):
            raise StorageError("busy")
        try:
            channel, name = _storage()
            original = self._read(source, channel)
            if cover is not None and cover != "standard":
                _validate_receipt(cover, source.bot_id, channel)
            jpeg = self._artwork.read(cover or "standard", kind="cover", jpeg=True)
            if not jpeg:
                raise AudioError("invalid_cover")
            with prepare_track((original,), limits, tags, jpeg, allow_missing_genre_style=True) as prepared:
                # Older uploads may have only the full file digest. prepare_track
                # still compares the old and new MPEG ranges byte for byte.
                if (prepared.source_sha256 != source.sha256 or prepared.source_size_bytes != source.size
                        or audio_sha256 is not None and prepared.audio_sha256 != audio_sha256):
                    raise StorageError("integrity")
                verified_tags(prepared, tags, jpeg)
                if prepared.sha256 == source.sha256:
                    return source
                if _storage() != (channel, name):
                    raise StorageError("wrong_scope")
                with _SingleSend(self._token, channel, username=name) as writer:
                    receipt = writer.stage(source, prepared, before_send, on_receipt)
            # Keep the original slot while we check the actual Telegram bytes.
            # A later retry of this step alone will use verify() and its own slot.
            if _storage() != (channel, name):
                raise StorageError("wrong_scope")
            self._read(receipt, channel)
            return receipt
        finally:
            self._slots.release()
