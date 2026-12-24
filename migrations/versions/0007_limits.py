"""Split source and stored MP3 budgets without rewriting configuration history."""

import json

from alembic import op
from sqlalchemy import text


revision = "0007"
down_revision = "0006"

UPGRADE = "Раздельные лимиты загрузки MP3 и хранения после замены тегов"
DOWNGRADE = "Возврат к общему лимиту MP3 до разделения лимитов в 0007"


def _transition(split):
    db = op.get_bind()
    db.execute(text("SELECT pg_advisory_xact_lock(740051)"))
    db.execute(text("SELECT singleton FROM config_head FOR UPDATE"))
    head = db.execute(text("""
        SELECT v.id, v.revision, v.settings->'uploads' AS uploads, v.change_reason,
               p.settings->'uploads' AS previous, (SELECT id FROM users WHERE role='owner') AS owner
        FROM config_head h JOIN config_versions v ON v.id=h.current_id
        LEFT JOIN config_versions p ON p.id=v.previous_id
    """)).mappings().one_or_none()
    # A fresh database is seeded by bootstrap, after all migrations have finished.
    if head is None or ("max_storage_bytes" in head.uploads) == split:
        return
    uploads = head.uploads.copy()
    old = uploads["max_file_bytes"]
    if split:
        # A direct re-upgrade restores even asymmetric custom budgets. Otherwise
        # only increase the old default. Preserve all stricter operator limits.
        if (head.change_reason == DOWNGRADE and head.previous
                and "max_storage_bytes" in head.previous):
            uploads["max_file_bytes"] = head.previous["max_file_bytes"]
            uploads["max_storage_bytes"] = head.previous["max_storage_bytes"]
        else:
            uploads["max_file_bytes"] = 24_000_000 if old == 20_000_000 else old
            uploads["max_storage_bytes"] = min(old, 20_000_000)
        uploads["max_duration_seconds"] = min(uploads["max_duration_seconds"], 480)
    else:
        uploads["max_file_bytes"] = min(old, uploads.pop("max_storage_bytes"), 20_000_000)
    diff = {
        f"uploads.{key}": [head.uploads.get(key), uploads.get(key)]
        for key in ("max_file_bytes", "max_storage_bytes", "max_duration_seconds")
        if head.uploads.get(key) != uploads.get(key)
    }
    args = {"actor": head.owner, "previous": head.id, "revision": head.revision + 1,
            "uploads": json.dumps(uploads), "reason": UPGRADE if split else DOWNGRADE}
    target = db.scalar(text("""
        INSERT INTO config_versions(revision,settings,created_by,previous_id,change_reason)
        SELECT :revision, jsonb_set(settings,'{uploads}',CAST(:uploads AS jsonb)),:actor,id,:reason
        FROM config_versions WHERE id=:previous RETURNING id
    """), args)
    # In a closed deployment the first Owner login may still be pending. The
    # immutable revision is retained without inventing a user for audit_log.
    if head.owner is not None:
        db.execute(text("""
            INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
            VALUES (:actor,:action,:target,CAST(:diff AS jsonb),:reason,gen_random_uuid())
        """), {**args, "target": target, "diff": json.dumps(diff),
               "action": "config.migration.0007" if split else "config.downgrade.0007"})
    db.execute(text("UPDATE config_head SET current_id=:target"), {"target": target})


def upgrade():
    _transition(True)


def downgrade():
    _transition(False)
