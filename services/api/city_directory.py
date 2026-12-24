"""Validated server-side directory. Only explicit selections add rows to cities."""
from datetime import date
from functools import lru_cache
from heapq import nsmallest
from importlib.util import find_spec
from io import BytesIO
from typing import NamedTuple
from uuid import UUID

from sqlalchemy import text

from .cities import import_csv, normal, region_key

SHA256 = "ec31edca51e039741a8b34a7f92a67e4462787c92d95984f6ad954b1abbe1221"
DATE = date(2026, 12, 8)
COUNT = 110419


class Place(NamedTuple):
    id: UUID
    name: str
    region: str
    key: tuple[str, str]
    search: str


def place(uid, name, region):
    key = normal(name), region_key(region)
    label = normal(region)
    return Place(uid, name, region, key, key[0]+" "+label+(" "+key[1] if label!=key[1] else ""))


class Directory:
    def __init__(self, source):
        self.by_id = {}
        self.by_name = {}
        self.regions = set()

        def add(ref, name, region):
            entry = place(UUID(ref.removeprefix("gar:")), name, region)
            if entry.key in self.by_name:
                raise ValueError("ambiguous_label")
            self.by_name[entry.key] = entry
            self.by_id[entry.id] = entry
            self.regions.add(entry.key[1])

        result = import_csv(BytesIO(source), source="gar", license_id="FNS-open-data",
                            release=DATE, sha256=SHA256, collect=add)
        if result["rows"]!=COUNT:
            raise ValueError("unexpected_city_count")
        self.items = sorted(self.by_id.values(), key=lambda item:(item.key,item.id))

    def local(self, db):
        # Existing local identifiers always win, including disabled entries and
        # manual spellings such as Удмуртия. Never cache a user's current choice.
        hidden = set()
        visible = []
        for row in db.execute(text("SELECT id,canonical_name,region_name,active,external_ref FROM cities")):
            entry = place(row.id,row.canonical_name,row.region_name)
            hidden.add(entry.key)
            if row.external_ref.startswith("gar:"):
                try:
                    old = self.by_id.get(UUID(row.external_ref[4:]))
                except ValueError:
                    old = None
                if old:
                    hidden.add(old.key)
            if row.active:
                visible.append(entry)
        return visible, hidden

    def search(self, db, q, cursor):
        visible, hidden = self.local(db)

        def order(row):
            name = row.key[0]
            if not q:
                grade = 0
            elif name == q:
                grade = -1 if row.name==row.region else 0
            else:
                grade = 1 if name.startswith(q) else 2 if q in name else 3
            return grade, row.key, row.id

        after = None
        if cursor:
            marker = next((item for item in visible if item.id==cursor), None)
            if not marker:
                marker = self.by_id.get(cursor)
                if marker and marker.key in hidden:
                    marker = None
            if not marker or q not in marker.search:
                return {"items":[], "next_cursor":None}
            after = order(marker)

        def candidates():
            for row in visible:
                if q in row.search and (not after or order(row)>after):
                    yield row
            emitted = 0
            for row in self.items:
                if q not in row.search or row.key in hidden or (after and order(row)<=after):
                    continue
                yield row
                emitted += 1
                if not q and emitted>=51:
                    break

        page = nsmallest(51,candidates(),key=order)
        return {"items":[dict(id=r.id,canonical_name=r.name,region_name=r.region) for r in page[:50]],
                "next_cursor":page[49].id if len(page)>50 else None}


@lru_cache(maxsize=1)
def directory():
    if find_spec("services.api.gar_20261208") is None:
        return None
    from .gar_20261208 import snapshot
    return Directory(snapshot())
