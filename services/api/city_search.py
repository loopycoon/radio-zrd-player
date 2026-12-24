"""Shared authenticated settlement lookup and explicit manual selection."""
import hashlib

from fastapi import HTTPException
from sqlalchemy import text

from .cities import _name, normal, region_key
from .city_directory import DATE, directory

# PostgreSQL with LC_CTYPE=C does not fold Cyrillic. Use the same spelling for е and ё.
UPPER = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯё"
# PostgreSQL folds the constant condition while planning. On UTF-8 locales use
# native lower() rather than scanning the transliteration map for every character.
FOLD = (f"(CASE WHEN lower('ЯЁ')='яё' THEN replace(lower(canonical_name),'ё','е') "
        f"ELSE translate(lower(canonical_name),'{UPPER}','{normal(UPPER)}') END)")
FOLD = f"translate({FOLD},'-–—','   ')"
FULL = FOLD.replace("canonical_name", "canonical_name || ' ' || region_name")


def search(db, query, cursor=None):
    if "\x00" in query or len(query) > 128:
        raise HTTPException(422, "invalid_body")
    q = normal(query.replace(",", " "))
    index = directory()
    if index:
        return index.search(db,q,cursor)
    if not q:
        rows = db.execute(text("""
            SELECT id,canonical_name,region_name FROM cities WHERE active
            AND (CAST(:after AS uuid) IS NULL OR (canonical_name,region_name,id) > (
                SELECT canonical_name,region_name,id FROM cities WHERE id=:after AND active
            ))
            ORDER BY canonical_name,region_name,id LIMIT 51
        """), {"after": cursor})
    else:
        # Compute the cursor in the same order as results. Direct town matches must
        # win over prefixes, substrings and matches in the name of the region.
        rows = db.execute(text(f"""
            WITH hits AS NOT MATERIALIZED (
                SELECT id,canonical_name,region_name,
                    CASE WHEN {FOLD}=:q AND canonical_name=region_name THEN -1
                         WHEN {FOLD}=:q THEN 0 WHEN strpos({FOLD},:q)=1 THEN 1
                         WHEN strpos({FOLD},:q)>0 THEN 2 ELSE 3 END AS priority
                FROM cities WHERE active AND strpos({FULL}, :q)>0
            )
            SELECT id,canonical_name,region_name FROM hits
            WHERE CAST(:after AS uuid) IS NULL OR (priority,canonical_name,region_name,id) > (
                SELECT priority,canonical_name,region_name,id FROM hits WHERE id=:after
            )
            ORDER BY priority,canonical_name,region_name,id LIMIT 51
        """), {"q": q, "after": cursor})
    items = [dict(row) for row in rows.mappings()]
    return {"items":items[:50], "next_cursor":items[49]["id"] if len(items)>50 else None}


def gar_release(db):
    if directory():
        return DATE.isoformat()
    return db.scalar(text("""
        SELECT diff #>> '{release,1}' FROM audit_log
        WHERE action='cities.import.gar' ORDER BY created_at DESC, id DESC LIMIT 1
    """))


def _matches(db, key):
    matches = [row for row in db.execute(text("""
        SELECT id,canonical_name,region_name FROM cities
    """)) if (normal(row.canonical_name),region_key(row.region_name))==key]
    if len(matches)>1:
        raise HTTPException(422, "ambiguous_city")
    return matches


def select_city(db, uid, target):
    # Resolve a directory ID to an existing local row, or create exactly that
    # one settlement in the transaction of an explicit authenticated selection.
    index = directory()
    place = index.by_id.get(target) if index else None
    if place:
        db.execute(text("SELECT pg_advisory_xact_lock(740052)"))
        ref = "gar:"+str(place.id)
        row = db.execute(text("SELECT id FROM cities WHERE external_ref=:ref"), {"ref":ref}).first()
        if row:
            target = row.id
        else:
            matches = _matches(db,place.key)
            if matches:
                target = matches[0].id
            else:
                db.execute(text("""
                    INSERT INTO cities (id,canonical_name,region_name,external_ref)
                    VALUES (:id,:city,:region,:ref) ON CONFLICT DO NOTHING
                """), {"id":target,"city":place.name,"region":place.region,"ref":ref})
                target = db.scalar(text("SELECT id FROM cities WHERE external_ref=:ref"), {"ref":ref})
    row = db.execute(text("""
        UPDATE users SET city_id=cities.id FROM cities
         WHERE users.id=:uid AND cities.active AND cities.id=:city
         RETURNING users.id,users.role,users.city_id
    """), {"city":target, "uid":uid}).first()
    if not row:
        raise HTTPException(422, "unknown_city")
    return row


def manual(db, uid, city, region):
    try:
        city, region = _name(city), _name(region)
    except ValueError:
        raise HTTPException(422, "invalid_body") from None
    key = normal(city), region_key(region)
    db.execute(text("SELECT pg_advisory_xact_lock(740052)"))
    matches = _matches(db,key)
    index = directory()
    if matches:
        target = matches[0].id
    elif index and key in index.by_name:
        target = index.by_name[key].id
    else:
        ref = "manual:" + hashlib.sha256((city.casefold()+"\n"+region.casefold()).encode()).hexdigest()
        db.execute(text("""
            INSERT INTO cities(canonical_name,region_name,external_ref) VALUES (:city,:region,:ref)
            ON CONFLICT(external_ref) DO NOTHING
        """), {"city":city, "region":region, "ref":ref})
        target = db.scalar(text("SELECT id FROM cities WHERE external_ref=:ref"), {"ref":ref})
    return select_city(db,uid,target)
