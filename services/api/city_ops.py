"""Read-only release check. Counts only, via the existing SSH loopback guard."""
from fastapi import Depends, Request
from sqlalchemy import text

from . import cities, city_search
from .city_directory import directory
from .membership_observation import local_operator

QUERIES = ("Ижевск", "Москва", "Казань", "Пычас", "Верхняя Тойма")


def coverage(db):
    totals = db.execute(text("""
        SELECT count(*) FILTER (WHERE active) AS active, count(*) FILTER (WHERE NOT active) AS disabled,
               count(DISTINCT region_name) FILTER (WHERE active) AS labels,
               count(*) FILTER (WHERE external_ref LIKE 'manual:%') AS manual,
               count(*) FILTER (WHERE external_ref LIKE 'gar:%') AS gar,
               count(*) FILTER (WHERE external_ref NOT LIKE 'manual:%' AND external_ref NOT LIKE 'gar:%') AS other
        FROM cities
    """)).mappings().one()
    exact = {}
    for label in QUERIES:
        result = city_search.search(db, label)
        rows = [row for row in result["items"] if cities.normal(row["canonical_name"])==cities.normal(label)]
        exact[label] = {"count":len(rows), "regions":len({cities.region_key(r["region_name"]) for r in rows}),
                        "first_exact":bool(rows and rows[0]==result["items"][0])}
    index = directory()
    return dict(totals) | {"index_size":len(index.items) if index else 0,
                           "index_regions":len(index.regions) if index else 0,"exact":exact, "release":city_search.gar_release(db),
                           "first_page":len(city_search.search(db,"")["items"])}


def attach(app, connection):
    directory()  # Validate once, before the inactive slot can pass readiness.

    @app.get("/_maintenance/city-check", include_in_schema=False)
    def check(request: Request, db=Depends(connection)):
        local_operator(request)
        return coverage(db)
