"""Isolated receipt changes with real MPEG, FFprobe, JPEG and an offline transport."""
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
import tempfile
from unittest.mock import Mock
from urllib.parse import parse_qs

import httpx
import pytest

from services.api.retag import inspect_written_tag
from services.api.retag_storage import RetagStorage
from services.api.studio import Artwork
from services.bot import storage
from services.bot.storage import MediaRef, StorageError
from services.worker.artwork import process, standard
from services.worker.audio import AudioError, _syncsafe
from services.worker.tags import _tag
from tests.test_community_artwork import _sample
from tests.test_live_uploads import mp3  # noqa: F401
from tests.test_tags import _tag as legacy_id3
from tests.test_telegram_storage import Bot, CHAT, TOKEN, error, ok


class Channel(Bot):
    """Keep prior files independently addressable, including the original upload."""

    def __init__(self):
        super().__init__()
        self.files = {}
        self.break_read = False

    def add(self, data):
        n = len(self.files) + 1
        ref = MediaRef(712, CHAT, n, f"doc_{n}", f"unique_{n}", len(data), sha256(data).hexdigest())
        self.files[ref.file_id] = (ref, data)
        return ref

    def __call__(self, request):
        assert request.url.host == "api.telegram.org" and request.url.scheme == "https"
        method = request.url.path.split("/")[-1]
        if request.method == "GET":
            self.calls.append("download")
            ref, data = self.files[method.removesuffix(".mp3")]
            if self.break_read and ref.message_id > 1:
                data = data[:-1] + bytes([data[-1] ^ 1])
            return httpx.Response(200, content=data)
        if method == "getFile":
            self.calls.append(method)
            file_id, = parse_qs(request.read())[b"file_id"]
            ref, _ = self.files[file_id.decode()]
            return ok({"file_path":f"documents/{ref.file_id}.mp3",
                       "file_unique_id":ref.file_unique_id, "file_size":ref.size})
        if method == "sendDocument" and not self.answers.get(method):
            super().__call__(request)
            ref = self.add(self.content)
            return ok({"chat":self.chat, "message_id":ref.message_id, "document":{
                "file_id":ref.file_id,"file_unique_id":ref.file_unique_id,"file_size":ref.size,
            }})
        assert method != "deleteMessage"
        return super().__call__(request)


def _mpeg(data):
    return data[10 + _syncsafe(data[6:10]):]


@pytest.fixture
def worker(monkeypatch, tmp_path):
    channel = Channel()
    monkeypatch.setenv("TELEGRAM_STORAGE_CHAT_ID", str(CHAT))
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "synthetic_bot")
    monkeypatch.setattr(storage, "telegram_http", lambda _: httpx.MockTransport(channel))
    leases = tmp_path / "temporary"
    leases.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(leases))
    service = RetagStorage(TOKEN, Artwork(TOKEN))
    options = dict(
        tags={"title":"Название", "artist":"Артист", "track_id":"track-old", "version_id":"v-original"},
        cover="standard", audio_sha256=None, before_send=Mock(), on_receipt=Mock(),
        limits=json.loads(Path("config/defaults.json").read_text())["uploads"],
    )
    yield service, channel, options
    assert not [p for p in leases.rglob("*") if p.is_file()]
    assert "deleteMessage" not in channel.calls


@pytest.mark.parametrize("index", [0,1])
def test_legacy_retag_replacement_restore_and_no_duplicate(worker, mp3, index, tmp_path):  # noqa: F811
    service, channel, args = worker
    raw = _mpeg(mp3[index])
    obsolete = legacy_id3([(b"TIT2",b"old title"), (b"APIC",b"invalid legacy cover")])
    original = obsolete + raw + b"TAG" + bytes(125)
    source = channel.add(original)
    art = process(_sample(251,187), "cover")
    args.update(cover=channel.add(art.main))
    args["tags"].update(genre="", style=None, bpm=None)
    events = []
    args["before_send"].side_effect = lambda: events.append(("claim",channel.calls[-1]))
    args["on_receipt"].side_effect = lambda ref: events.append((ref,channel.calls[-1]))
    first = service.replace(source=source, **args)
    assert events == [("claim","getChatMember"),(first,"sendDocument")]
    assert channel.calls[-2:] == ["getFile","download"]
    assert channel.files[source.file_id] == (source, original)
    path = tmp_path / "proof.mp3"
    data = channel.files[first.file_id][1]
    assert _mpeg(data) == raw and data.count(b"APIC") == 1
    assert first.sha256 == sha256(data).hexdigest() != source.sha256
    path.write_bytes(data)
    fields, cover = inspect_written_tag(path)
    assert cover["sha256"] == sha256(art.jpeg).hexdigest()
    assert {x["label"]:x["value"] for x in fields} == {
        "TIT2":"Название","TPE1":"Артист","RADIO_ZRD_TRACK_ID":"track-old",
        "RADIO_ZRD_VERSION_ID":"v-original",
    }

    args["tags"].update(
        title="Исправлено", genre="Электроника", style="House", version_label="Версия для клуба",
        description="Проверка", bpm="124", key="Am", camelot="8A", composer="Композитор",
        performer_links=[("Проект", "https://example.org/песня")],
    )
    args.update(cover=channel.add(process(_sample(200,200), "cover").main),
                audio_sha256=sha256(raw).hexdigest())
    second = service.replace(source=first, **args)
    assert channel.files[first.file_id][1] == data
    data = channel.files[second.file_id][1]
    assert second.sha256 != first.sha256 and _mpeg(data) == raw
    path.write_bytes(data)
    fields, replacement = inspect_written_tag(path)
    assert replacement["sha256"] != cover["sha256"]
    decoded = {x["label"]:x["value"] for x in fields}
    assert decoded["RADIO_ZRD_VERSION_ID"] == "v-original"
    assert decoded["VERSION_LABEL"] == "Версия для клуба" and decoded["TIT2"] == "Исправлено"
    assert decoded["TCOM"] == "Композитор" and decoded["TBPM"] == "124"
    assert decoded["CAMELOT_KEY"] == "8A" and decoded["TKEY"] == "Am"
    assert decoded["ARTIST_LINKS: Проект"].startswith("https://example.org/%")

    args["cover"] = "standard"
    final = service.replace(source=second, **args)
    data = channel.files[final.file_id][1]
    assert _mpeg(data) == raw
    path.write_bytes(data)
    assert inspect_written_tag(path)[1]["sha256"] == sha256(standard().jpeg).hexdigest()
    assert service.replace(source=final, **args) == final
    assert args["before_send"].call_count == args["on_receipt"].call_count == 3
    assert channel.calls.count("sendDocument") == 3


def test_broken_readback_retries_only_the_saved_receipt(worker, mp3):  # noqa: F811
    service, channel, args = worker
    ref = channel.add(mp3[0])
    channel.break_read = True
    with pytest.raises(StorageError, match="integrity"):
        service.replace(source=ref, **args)
    staged, = args["on_receipt"].call_args.args
    channel.break_read = False
    assert service.verify(staged) == staged
    assert channel.calls.count("sendDocument") == 1
    assert channel.files[ref.file_id] == (ref,mp3[0])


@pytest.mark.parametrize("answer,code", [
    (error(403),"forbidden"), (error(429),"rate_limited"), (error(503),"delivery_unknown"),
    (httpx.ReadTimeout("interrupted"),"delivery_unknown"),
    (ok({"message_id":2,"chat":{"id":CHAT},"document":{"file_id":"x"}}),"delivery_unknown"),
    (ok({"message_id":1,"chat":{"id":CHAT},"document":{"file_id":"x","file_unique_id":"y"}}),
     "delivery_unknown"),
])
def test_unknown_send_or_rejection_never_writes_twice(worker,mp3,answer,code,caplog):  # noqa: F811
    service, channel, args = worker
    ref = channel.add(mp3[0])
    channel.answers["sendDocument"] = [answer]
    with pytest.raises(StorageError, match=code) as exc:
        service.replace(source=ref, **args)
    assert TOKEN not in str(exc.value) + caplog.text
    assert channel.calls.count("sendDocument") == 1 and len(channel.files) == 1
    args["before_send"].assert_called_once_with()
    args["on_receipt"].assert_not_called()


def test_rejection_before_send_leaves_original_and_no_claim(worker,mp3,monkeypatch):  # noqa: F811
    service, channel, args = worker
    ref = channel.add(mp3[0])
    for change, code in (
        ({"chat_id":CHAT - 1},"wrong_scope"), ({"bot_id":7120},"wrong_scope"),
        ({"size":20_000_001},"integrity"), ({"file_unique_id":"other"},"integrity"),
    ):
        with pytest.raises(StorageError, match=code):
            service.replace(source=replace(ref, **change), **args)
    with pytest.raises(StorageError, match="integrity"):
        service.replace(source=replace(ref,sha256="0"*64),**args)
    with pytest.raises(StorageError, match="integrity"):
        service.replace(source=ref, **{**args, "audio_sha256":"0"*64})
    for bad_cover in ("unknown", replace(ref, chat_id=CHAT - 1)):
        with pytest.raises(StorageError):
            service.replace(source=ref, **{**args, "cover":bad_cover})
    for limit,code in (("max_storage_bytes","storage_too_large"),("max_file_bytes","too_large")):
        with pytest.raises(AudioError, match=code):
            service.replace(source=ref, **{**args, "limits":{**args["limits"],limit:4096}})
    monkeypatch.setattr(service._artwork, "read", lambda *a, **k:b"\xff\xd8\xff" + bytes(200) + b"\xff\xd9")
    with pytest.raises(AudioError):
        service.replace(source=ref, **args)
    args["before_send"].assert_not_called()
    assert "sendDocument" not in channel.calls and len(channel.files)==1


def test_concurrent_claim_denied_at_final_boundary(worker,mp3):  # noqa: F811
    service, channel, args = worker
    args["before_send"].side_effect = StorageError("stale_revision")
    with pytest.raises(StorageError, match="stale_revision"):
        service.replace(source=channel.add(mp3[0]),**args)
    assert channel.calls[-1] == "getChatMember"
    args["on_receipt"].assert_not_called()


def test_missing_or_failed_receipt_commit_never_replaces_source(worker,mp3):  # noqa: F811
    service, channel, args = worker
    ref = channel.add(mp3[0])
    with pytest.raises(StorageError, match="missing_ledger"):
        service.replace(source=ref, **{**args, "on_receipt":None})
    assert not channel.calls
    args["on_receipt"].side_effect = RuntimeError("no commit")
    with pytest.raises(RuntimeError, match="no commit"):
        service.replace(source=ref, **args)
    assert channel.calls.count("sendDocument") == 1
    assert channel.calls[-1] == "sendDocument"
    assert channel.files[ref.file_id] == (ref,mp3[0])
    args["before_send"].assert_called_once_with()


def test_duplicate_apic_is_not_a_valid_replacement(tmp_path):
    picture = b"\0image/jpeg\0\x03\0" + standard().jpeg
    path = tmp_path / "duplicate.mp3"
    path.write_bytes(legacy_id3([(b"APIC", picture), (b"APIC", picture)]))
    with pytest.raises(AudioError, match="invalid_cover|invalid_metadata"):
        inspect_written_tag(path)


def test_empty_legacy_labels_opt_in_only_and_payload_bounded():
    fields = dict(title="Title",artist="Author",track_id="t",version_id="v")
    with pytest.raises(AudioError, match="invalid_metadata"):
        _tag(fields)
    _tag(fields,allow_missing_genre_style=True)
    fields["performer_links"] = [("Artist", "https://example.org/" + "a"*4000)] * 130
    with pytest.raises(AudioError, match="invalid_metadata"):
        _tag(fields,allow_missing_genre_style=True)


def test_invalid_readback_fields_and_cover_fail_closed(worker,mp3,monkeypatch):  # noqa: F811
    from services.api import retag

    service, channel, args = worker
    ref = channel.add(mp3[0])
    real = retag.inspect_written_tag

    def mutated(path):
        fields, cover = real(path)
        fields[0]["value"] = "Wrong title"
        return fields, cover

    monkeypatch.setattr(retag, "inspect_written_tag", mutated)
    with pytest.raises(AudioError, match="invalid_metadata"):
        service.replace(source=ref,**args)
    monkeypatch.setattr(retag, "inspect_written_tag", lambda path:(real(path)[0],None))
    with pytest.raises(AudioError, match="invalid_cover"):
        service.replace(source=ref,**args)
    args["before_send"].assert_not_called()
    assert "sendDocument" not in channel.calls
