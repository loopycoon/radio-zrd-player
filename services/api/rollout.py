"""Pre-switch readiness gate, requested explicitly by the authorized deploy command."""

import os
import time

from sqlalchemy import text

from services.bot.menu import GROUP, reconcile

# The packager stamps only an explicit --confirm-menu release. Normal starts are inert.
MENU_REQUEST = 0


def approved(engine):
    with engine.connect() as db:
        return db.scalar(text("""
            SELECT b.revision=2 AND b.chat_id=:chat AND b.operator_group_id=b.chat_id
                AND b.operator_approved_at IS NOT NULL
                AND v.settings #>> '{membership,chat_ids,0}' = CAST(b.chat_id AS text)
            FROM beta_access b CROSS JOIN config_head h JOIN config_versions v ON v.id=h.current_id
            WHERE b.singleton AND h.singleton
        """), {"chat": GROUP}) is True


def check_release(engine, token, group):
    if not MENU_REQUEST or time.time() - MENU_REQUEST > 180:
        return None
    blocked = {"ready": False, "stage": "binding"}
    if (time.time() < MENU_REQUEST - 10 or group != str(GROUP)
            or os.getenv("TELEGRAM_PROXY_URL") != "unix:///run/zrd-telegram/api.sock"
            or os.getenv("TELEGRAM_GROUP_CHAT_ID") != str(GROUP)
            or os.getenv("TELEGRAM_BOT_USERNAME", "").lstrip("@").casefold() != "radio_zrd_example_bot"):
        return blocked
    try:
        if not approved(engine):
            return {"ready": False, "stage": "approval"}
        report = reconcile(token)
        # No locks or open database transactions while waiting for the Bot API.
        report["group_beta"] = approved(engine)
        if not report["group_beta"]:
            report.update(ready=False, stage="approval")
        return report
    except Exception:
        # Never render the HTTP exception chain (endpoint contains a credential).
        return {"ready": False, "stage": "preflight"}
