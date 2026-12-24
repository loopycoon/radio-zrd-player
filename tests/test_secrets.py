import stat

import pytest

from infra.secrets import collect, write_group


def test_create_rotate_and_permissions(tmp_path):
    root = tmp_path / "outside"
    values = collect("acoustid-test", lambda _: "fake-value")
    write_group(root, "acoustid-test", values)
    target = root / "acoustid-test.env"
    assert stat.S_IMODE(root.stat().st_mode) == 0o700
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(ValueError):
        write_group(root, "acoustid-test", values)
    replacement = collect("acoustid-test", lambda _: "fake-changed")
    write_group(root, "acoustid-test", replacement, rotate=True)
    assert "fake-value" not in target.read_text()
    assert len(list(root.iterdir())) == 1
    root.chmod(0o755)
    with pytest.raises(ValueError):
        write_group(root, "acoustid-test", values, rotate=True)


def test_injection_and_wrong_channel():
    with pytest.raises(ValueError):
        collect("acoustid-test", lambda _: "fake\nEXTRA=value")
    items = iter(["sample_bot", "-1001234567890", "-1001234567890"])
    with pytest.raises(ValueError):
        collect("telegram", lambda _: next(items))
