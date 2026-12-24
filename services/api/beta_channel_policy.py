"""Versioned beta membership target, independent of forum operations."""

import hashlib
import hmac
import re
from dataclasses import dataclass

BETA_CHANNEL_ID = -1000000008101


@dataclass(frozen=True)
class BetaChannel:
    chat_id: int
    invite_url: str


def beta_channel(policy):
    """Return no override for legacy settings, and reject a malformed override."""
    if "beta_channel" not in policy:
        return None
    binding = policy["beta_channel"]
    if (type(binding) is not dict or set(binding) != {"chat_id", "invite_url", "sha256"}
            or type(binding["chat_id"]) is not int or binding["chat_id"] != BETA_CHANNEL_ID):
        raise ValueError("invalid beta channel")
    invite, expected = binding["invite_url"], binding["sha256"]
    if (not isinstance(invite, str) or len(invite) > 256
            or not re.fullmatch(r"https://t\.me/(?:\+(?![0-9]+$)|joinchat/)[A-Za-z0-9_-]+", invite)
            or not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)
            or not hmac.compare_digest(hashlib.sha256(invite.encode()).hexdigest(), expected)):
        raise ValueError("invalid beta channel invitation")
    return BetaChannel(BETA_CHANNEL_ID, invite)


def beta_check_args(policy, main_group):
    """Args for check_first, which never sends a request for the second element."""
    chats = tuple(policy["chat_ids"])
    if chats[0] != main_group:
        raise ValueError("unexpected forum")
    channel = beta_channel(policy)
    if channel is None:
        return chats, None
    return (channel.chat_id, main_group), channel
