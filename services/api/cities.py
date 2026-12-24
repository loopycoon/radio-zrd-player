"""Offline, operator-only import of a reviewed Russian settlement CSV. No network calls."""

import argparse
import csv
import hashlib
import io
import json
import os
import re
import unicodedata
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

from psycopg import Error as DriverError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

# Limits on a maintenance job, independent of user upload policy.
MAX_BYTES = 64 * 1024**2
MAX_ROWS = 400_000
LICENSES = {"gar": "FNS-open-data", "wikidata": "CC0-1.0"}
HEADER = ["external_id", "canonical_name", "region_name"]


def _reference(source: str, value: str) -> str:
    if source == "gar":
        try:
            identifier = UUID(value)
        except ValueError:
            raise ValueError("invalid_reference") from None
        if not identifier.int or str(identifier) != value.lower():
            raise ValueError("invalid_reference")
        return "gar:" + str(identifier)
    if source == "wikidata" and re.fullmatch(r"Q[1-9][0-9]{0,15}", value):
        return "wikidata:" + value
    raise ValueError("invalid_reference")


def _name(value: str) -> str:
    value = unicodedata.normalize("NFC", value.strip(" "))
    if (
        not 0 < len(value) <= 256
        or not any(c.isalpha() for c in value)
        or value[0] in "=+-@"
        or any(not (c.isalnum() or c in " .,/()'’№«»-–—") for c in value)
    ):
        raise ValueError("invalid_label")
    return " ".join(value.split())


def normal(label: str) -> str:
    value = unicodedata.normalize("NFC",label).casefold().replace("ё","е")
    return re.sub(r"[\s–—-]+"," ",value).strip()


def region_key(label: str) -> str:
    """Match explicit regional aliases only. Keep the subject part of the key."""
    value = normal(label)
    value = re.sub(r"^(?:город федерального значения |город |г\. ?)(?=москва$|санкт петербург$|севастополь$)", "", value)
    value = re.sub(r" обл\.?$", " область", value)
    value = re.sub(r"^респ\.? ", "республика ", value)
    aliases = {
        "удмуртия": "удмуртская республика", "удмуртская респ.": "удмуртская республика",
        "татарстан": "республика татарстан", "татарстан республика": "республика татарстан",
        "башкортостан": "республика башкортостан", "крым": "республика крым",
        "республика татарстан (татарстан)": "республика татарстан",
    }
    return aliases.get(value,value)


def _rows(payload: bytes, source: str):
    seen = set()
    with io.TextIOWrapper(io.BytesIO(payload), encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, strict=True)
        try:
            if next(reader, None) != HEADER:
                raise ValueError("invalid_header")
            for fields in reader:
                if len(fields) != 3 or len(seen) >= MAX_ROWS:
                    raise ValueError("invalid_row_or_limit")
                ref = _reference(source, fields[0])
                if ref in seen:
                    raise ValueError("duplicate_reference")
                seen.add(ref)
                yield ref, _name(fields[1]), _name(fields[2])
        except (csv.Error, UnicodeError):
            raise ValueError("invalid_csv") from None
    if not seen:
        raise ValueError("empty_dataset")


def import_csv(
    stream, *, source: str, license_id: str, release: date, sha256: str,
    db=None, owner_id: int | None = None, collect=None,
) -> dict:
    """With no connection, only validate. With a trusted transaction, update by stable ID."""
    if source not in LICENSES or LICENSES[source] != license_id:
        raise ValueError("unsupported_license_or_source")
    if release > datetime.now(UTC).date():
        raise ValueError("future_release")
    payload = stream.read(MAX_BYTES + 1)
    if len(payload) > MAX_BYTES:
        raise ValueError("oversized_dataset")
    if hashlib.sha256(payload).hexdigest() != sha256:
        raise ValueError("checksum_mismatch")
    info = {"source": source, "license": license_id, "release": release.isoformat(), "sha256": sha256}
    if db is None:
        count = 0
        for row in _rows(payload,source):
            if collect is not None:
                collect(*row)
            count += 1
        return info | {"rows":count, "applied":False}
    if collect is not None:
        raise ValueError("collector_is_read_only")

    with db.begin_nested():
        actor = db.scalar(text(
            "SELECT id FROM users WHERE telegram_id=:uid AND role='owner' FOR SHARE"
        ), {"uid": owner_id})
        if actor is None:
            raise PermissionError("owner_required")
        db.execute(text("SELECT pg_advisory_xact_lock(740052)"))
        action = "cities.import." + source
        # Older lab imports may have flat metadata. Read it without mutating the audit log.
        last = db.scalar(text("""
            SELECT diff FROM audit_log WHERE action=:action
            ORDER BY coalesce(diff #>> '{release,1}', diff->>'release') DESC,
                     created_at DESC, id DESC LIMIT 1
        """), {"action": action}) or {}
        previous = {
            key: value[1] if isinstance(value, list) else value for key, value in last.items()
        }
        if previous.get("release", "") > info["release"]:
            raise ValueError("stale_release")
        db.execute(text("""
            CREATE TEMP TABLE zrd_city_import (
                external_ref text PRIMARY KEY, canonical_name text NOT NULL, region_name text NOT NULL
            ) ON COMMIT DROP
        """))
        # Never reassign a profile to a new UUID. Match reviewed rows to unkeyed
        # settlements with the same normalised name *and* region, including disabled
        # rows. A privileged refresh can attach the stable ref to an exact match.
        existing = {}
        for row in db.execute(text("""
            SELECT id,canonical_name,region_name,external_ref FROM cities
            WHERE external_ref LIKE 'manual:%'
        """)):
            key = normal(row.canonical_name), region_key(row.region_name)
            existing.setdefault(key, []).append(row.id)
        count = matched = 0
        keep = {}
        with db.connection.driver_connection.cursor() as cursor:
            with cursor.copy("COPY pg_temp.zrd_city_import FROM STDIN") as copy:
                for row in _rows(payload, source):
                    ref, name, region = row
                    count += 1
                    key = normal(name), region_key(region)
                    if key in existing:
                        if key in keep or len(existing[key])>1:
                            raise ValueError("ambiguous_manual")
                        keep[key] = ref
                        matched += 1
                    else:
                        copy.write_row(row)
        for key, ref in keep.items():
            db.execute(text("""
                UPDATE cities SET external_ref=:ref WHERE id=:id AND external_ref LIKE 'manual:%'
            """), {"ref":ref, "id":existing[key][0]})
        changed = db.execute(text("""
            INSERT INTO cities (external_ref, canonical_name, region_name)
            SELECT external_ref, canonical_name, region_name FROM pg_temp.zrd_city_import
            ON CONFLICT (external_ref) DO UPDATE SET
                canonical_name=excluded.canonical_name, region_name=excluded.region_name
            WHERE (cities.canonical_name, cities.region_name)
                IS DISTINCT FROM (excluded.canonical_name, excluded.region_name)
        """)).rowcount
        db.execute(text("DROP TABLE pg_temp.zrd_city_import"))
        info.update(rows=count, changed=changed, matched=matched)
        diff = {key: [previous.get(key, "—"), value] for key, value in info.items()}
        db.execute(text("""
            INSERT INTO audit_log(actor_id,action,target_id,diff,reason,request_id)
            VALUES (:actor,:action,:batch,CAST(:diff AS jsonb),:reason,:request)
        """), {
            "actor": actor, "action": action, "batch": uuid4(), "diff": json.dumps(diff),
            "reason": "Загрузка проверенного справочника", "request": uuid4(),
        })
        return info | {"applied": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv_path", type=Path)
    parser.add_argument("--source", required=True, choices=LICENSES)
    parser.add_argument("--license-id", required=True, choices=LICENSES.values())
    parser.add_argument("--release", required=True, type=date.fromisoformat)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    metadata = dict(
        source=args.source, license_id=args.license_id, release=args.release, sha256=args.sha256
    )
    try:
        if args.csv_path.is_symlink() or not args.csv_path.is_file():
            raise ValueError("invalid_path")
        with args.csv_path.open("rb") as stream:
            if args.apply:
                owner_id = int(os.environ["OWNER_TELEGRAM_ID"])
                engine = create_engine(os.environ["DATABASE_URL"], hide_parameters=True)
                with engine.begin() as db:
                    result = import_csv(stream, db=db, owner_id=owner_id, **metadata)
            else:
                result = import_csv(stream, **metadata)
        print(json.dumps(result))
    except (ValueError, KeyError, OSError, SQLAlchemyError, DriverError):
        raise SystemExit("Импорт отменён. Проверьте файл, контрольную сумму, права и версию.") from None


if __name__ == "__main__":
    main()
