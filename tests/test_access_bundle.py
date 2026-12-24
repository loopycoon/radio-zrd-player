"""Release delivery is data-only, including Python sources and migrations."""

import hashlib
import io
import os
from pathlib import Path
from runpy import run_path
import stat
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest


mod = run_path("infra/access/bundle.py")
unpack, receive = mod["unpack"], mod["receive"]
API = "services/api/__main__.py"
INDEX = "apps/web/dist/index.html"
ASSET = "apps/web/dist/assets/main-1_2.js"
BASE = [API, INDEX, ASSET]
PAYLOAD = b"raise RuntimeError('must never run')"


def archive(names=BASE, *, mode=stat.S_IFREG | 0o644, method=zipfile.ZIP_STORED):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as out:
        for name in names:
            entry = zipfile.ZipInfo(name)
            entry.create_system = 3
            entry.external_attr = mode << 16
            out.writestr(entry, PAYLOAD, compress_type=method)
    return buf.getvalue()


def test_payload_stays_inert_and_readable_by_container(tmp_path):
    tmp_path.chmod(0o700)
    names = BASE + ["services/bot/start.py", "migrations/versions/0008_testers.py",
                    "migrations/extensions/0001.py", "apps/web/dist/assets/main.css"]
    previous = os.umask(0o077)
    try:
        unpack(archive(names), tmp_path)
    finally:
        os.umask(previous)
    for name in names:
        file = tmp_path / name
        assert file.read_bytes() == PAYLOAD
        assert file.stat().st_mode & 0o777 == 0o644
        assert file.parent.stat().st_mode & 0o777 == 0o755
    assert tmp_path.stat().st_mode & 0o777 == 0o755


@pytest.mark.parametrize("name", [
    "../other.py", "services/../run.py", "services/./run.py", "services//run.py",
    "/services/api/run.py", r"services\api\run.py", "services/a.py\n", "services/a.py:stream",
    "services/а.py", "services/.hidden.py", "services/api/__MAIN__.py",
    "services/" + "a/" * 16 + "file.py", "services/" + "a" * 250 + ".py",
    "migrations/versions/more/test.py", "migrations/env.py", "infra/access/manage.py",
    "apps/web/dist/assets/run.js.map", "apps/web/dist/assets/evil.html", ".env",
])
def test_reject_unsafe_names_before_writing(name, tmp_path):
    with pytest.raises(ValueError):
        unpack(archive(BASE + [name]), tmp_path)
    assert not list(tmp_path.iterdir())


def test_reject_corruption_duplicates_links_and_hidden_data(tmp_path):
    valid = archive()
    with pytest.warns(UserWarning):
        duplicate = archive(BASE + [API])
    for data in (
        archive(BASE[:-1]), archive(BASE[1:]), archive(BASE[::2]), duplicate,
        archive(mode=stat.S_IFREG | 0o755), archive(mode=stat.S_IFLNK | 0o644),
        archive(mode=stat.S_IFIFO | 0o644), archive(method=zipfile.ZIP_DEFLATED),
        valid.replace(PAYLOAD, b"a" * len(PAYLOAD), 1), valid[:-2], valid + b"hidden",
        valid.replace(b"__main__.py", b"__main__\x00py"), b"arbitrary",
        archive(BASE + [f"services/{i}.py" for i in range(1022)]), bytes(mod["LIMIT"] + 1),
    ):
        with pytest.raises(ValueError):
            unpack(data, tmp_path)
        assert not list(tmp_path.iterdir())


def test_no_overwriting_or_following_links(tmp_path):
    target = tmp_path / "target"
    target.mkdir(mode=0o700)
    stage = tmp_path / "stage"
    stage.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError):
        unpack(archive(), stage)
    (target / "services").symlink_to(tmp_path, target_is_directory=True)
    with pytest.raises(ValueError):
        unpack(archive(), target)
    assert not (tmp_path / "api").exists()


def test_receive_pins_digest_and_uses_fixed_unprivileged_reader(monkeypatch):
    data = archive()
    digest = hashlib.sha256(data).hexdigest()
    run = Mock(return_value=SimpleNamespace(stdout=data))
    write = Mock()
    monkeypatch.setitem(receive.__globals__, "os", SimpleNamespace(geteuid=lambda: 0))
    monkeypatch.setitem(receive.__globals__, "unpack", write)
    monkeypatch.setattr(subprocess, "run", run)
    destination = Path("/isolated-test-destination")
    for bad in (digest + "\n", digest.upper(), "../" + digest, digest[:-1]):
        with pytest.raises(ValueError):
            receive(bad, destination)
    run.assert_not_called()
    with pytest.raises(ValueError):
        receive("0" * 64, destination)
    write.assert_not_called()
    receive(digest, destination)
    write.assert_called_once_with(data, destination)
    args, kwargs = run.call_args
    assert args[0] == ["/usr/sbin/runuser", "-u", "zrd-deploy", "--", "/usr/bin/head",
                       "-c", "8388609", "/home/zrd-deploy/radio-zrd/incoming.zip." + digest]
    assert kwargs["cwd"] == "/" and kwargs["check"] and not kwargs.get("shell")
    assert kwargs["timeout"] <= 15 and kwargs["stderr"] == subprocess.DEVNULL
