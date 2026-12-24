"""Capabilities for the fixed role matrix in docs/SECURITY.md."""

OWNER = {"config", "assign_admin", "audit", "backups"}
ADMIN = {"assign_moderator", "stations", "queue", "first_track", "ban", "genres",
         "bindings", "statistics"}
MODERATOR = {"tracks", "comments", "projects", "reports", "temporary_ban"}
ROLES = {
    "user": {"participate"},
    "moderator": MODERATOR | {"participate"},
    "admin": ADMIN | MODERATOR | {"participate"},
    "owner": OWNER | ADMIN | MODERATOR | {"participate"},
}


def allowed(role: str, capability: str) -> bool:
    return capability in ROLES.get(role, set())
