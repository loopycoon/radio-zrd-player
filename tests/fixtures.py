"""Synthetic Telegram launches and explicitly limited city samples for the lab."""

import hashlib
import hmac
import json
import secrets
import time
from urllib.parse import urlencode

from sqlalchemy import text

OWNER_ID = 4_000_000_321


class MemberFixture:
    """Synthetic identity for tests outside the dedicated membership cases."""

    def check(self, user_id, chat_ids):
        return True, True

    def verify_links(self, chat_ids, urls):
        # The preview must never accept real, unverified invitations.
        return False


def signed(secret, uid=OWNER_ID, stamp=None, **extra):
    fields = {
        "query_id": secrets.token_hex(12),
        "auth_date": str(int(time.time()) if stamp is None else stamp),
        "user": json.dumps({"id": uid, "first_name": "Тест"}, ensure_ascii=False),
        "signature": "test-field",
        **extra,
    }
    key = hmac.new(b"WebAppData", secret.encode(), hashlib.sha256).digest()
    data = "\n".join(f"{name}={fields[name]}" for name in sorted(fields))
    fields["hash"] = hmac.new(key, data.encode(), hashlib.sha256).hexdigest()
    return urlencode(fields)


def seed_cities(db):
    db.execute(text("""
        INSERT INTO cities(canonical_name,region_name,external_ref) VALUES
        ('Самара','Самарская область','test-1'),
        ('Советск','Кировская область','test-2'),
        ('Советск','Калининградская область','test-3'),
        ('Ширяево','Самарская область','test-4')
        ON CONFLICT DO NOTHING
    """))
