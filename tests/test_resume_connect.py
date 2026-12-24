"""Re-use a saved, synthetic binding. Never open a socket or prompt for credentials."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest


def load(name):
    spec = importlib.util.spec_from_file_location(name, "infra/" + name + ".py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def resume(tmp_path, monkeypatch):
    wizard, helper = load("telegram-setup"), load("connect-telegram")
    wizard.BASE = Path("/opt/radio-zrd/check-0123456789ab/app")
    wizard.trusted = Mock()
    wizard.upload = Mock(return_value=0)
    helper.ROOT = tmp_path
    tmp_path.chmod(0o700)
    bot, owner, admin = 123456, 4000001, 4000002
    channel, group, first, second = range(-1000000000210, -1000000000206)
    helper.membership_chats = lambda: [first, second]
    helper.reachability = Mock()
    helper.closed_binding = lambda: dict(owner=str(owner), admin=str(admin), bot="fixture_bot")
    helper.release_settings = lambda: {"public_name": "FixtureName", "invite_digest": "0"*64}
    helper.save_env(tmp_path, "api", TELEGRAM_BOT_TOKEN=str(bot)+":"+"a"*30, PUBLIC_BASE_URL=helper.ORIGIN)
    helper.save_env(tmp_path, "owner", OWNER_TELEGRAM_ID=str(owner))
    helper.save_env(tmp_path, "telegram", TELEGRAM_BOT_USERNAME="fixture_bot",
                    TELEGRAM_STORAGE_CHAT_ID=str(channel), TELEGRAM_GROUP_CHAT_ID=str(group))
    helper.save(tmp_path, "topics.json", json.dumps({
        "schema_version": 1, "community_group_id": group,
        "topics": [{"name": "original", "message_thread_id": 45}],
    }))
    state = SimpleNamespace(wizard=wizard, helper=helper, active=Mock(return_value=True),
                            public=second, reject=None, ids=(bot, owner, admin), checked=[],
                            secondary=[], second_ready=False)

    def call(method, params=None):
        if method == "getMe":
            return dict(id=bot, username="fixture_bot", is_bot=True)
        if method == "getWebhookInfo":
            return dict(url="https://synthetic.invalid/endpoint")
        chat = params["chat_id"]
        if chat in ("@FixtureName", second):
            state.secondary.append(method)
        if method == "getChat":
            if chat == "@FixtureName":
                return dict(id=state.public, type="channel", username="FixtureName")
            return dict(id=chat, type="supergroup" if chat == group else "channel", is_forum=True)
        assert method == "getChatMember"
        uid = params["user_id"]
        if chat == first:
            state.checked.append(uid)
            if uid == state.reject:
                raise helper.Stop("first")
        if chat == second and not state.second_ready:
            raise helper.Stop("second")
        return dict(user=dict(id=uid, is_bot=uid == bot), status="administrator", can_post_messages=True)

    helper.Telegram = lambda _: SimpleNamespace(call=call)
    wizard.run_path = lambda path: ({"active": state.active} if path.endswith("closed-policy.py")
                                    else vars(helper))
    monkeypatch.setattr("builtins.input", Mock(side_effect=AssertionError("unexpected input")))
    state.snapshot = lambda: {p.name: (p.stat().st_ino, p.read_bytes()) for p in tmp_path.iterdir()}
    return state


def test_resume_preserves_single_topic_and_does_not_invent_membership(resume, capsys):
    before = resume.snapshot()
    verified = []
    assert resume.wizard.configure(initial=True, verified_links=verified) == 0
    assert not verified and not resume.secondary
    resume.active.assert_called_once_with()
    assert before == resume.snapshot()
    assert resume.checked == list(resume.ids)
    resume.wizard.upload.assert_called_once_with(initial=True)
    out = capsys.readouterr().out
    assert "membership_2=" not in out and "invites=not_saved" in out
    assert "synthetic.invalid" not in out


@pytest.mark.parametrize("who", [0, 1, 2])
def test_first_always_mandatory(resume, who):
    resume.reject = resume.ids[who]
    assert resume.wizard.configure(initial=True) == 2
    resume.wizard.upload.assert_not_called()


def test_no_approval_is_strict(resume):
    resume.active.return_value = False
    assert resume.wizard.configure(initial=True) == 2
    resume.wizard.upload.assert_not_called()


def test_strict_chat_mismatch_is_a_stop(resume):
    resume.active.return_value = False
    resume.second_ready = True
    resume.public -= 7
    assert resume.wizard.configure(initial=True) == 3
    resume.wizard.upload.assert_not_called()


def test_strict_bot_and_users_checked_twice(resume):
    resume.active.return_value = False
    resume.second_ready = True
    assert resume.wizard.configure(initial=True) == 0
    assert resume.secondary == ["getChatMember", "getChat", "getChatMember", "getChatMember"]
