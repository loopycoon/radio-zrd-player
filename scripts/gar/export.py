"""Rebuild the reviewed Russian place-name CSV. No database or publication actions."""

import argparse
import csv
import hashlib
import io
import json
import re
import tempfile
import unicodedata
from collections import defaultdict
from pathlib import Path
from uuid import UUID

from .download import ROOT, WORK
from .extract import DATE, candidates

EXPECTED = "ec31edca51e039741a8b34a7f92a67e4462787c92d95984f6ad954b1abbe1221"


def normalize(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def key(value):
    return re.sub(r"[\s–—-]+", " ", value.lower().replace("ё", "е")).strip()


def valid(value):
    return (
        0 < len(value) <= 256
        and any(c.isalpha() for c in value)
        and value[0] not in "=+-@"
        and all(c.isalnum() or c in " .,/()'’№«»-–—" for c in value)
    )


def build(rows):
    buckets = defaultdict(list)
    identifiers = set()
    invalid = 0
    for uid, name, region in rows:
        if uid in identifiers or not UUID(uid).int or str(UUID(uid)) != uid:
            raise ValueError("duplicate or invalid GAR UUID")
        identifiers.add(uid)
        name, region = normalize(name), normalize(region)
        if not (valid(name) and valid(region)):
            invalid += 1
            continue
        buckets[key(name), key(region)].append((uid, name, region))

    buffer = io.StringIO(newline="")
    output = csv.writer(buffer, lineterminator="\n")
    output.writerow(("external_id", "canonical_name", "region_name"))
    kept = ambiguous = 0
    regions = set()
    for pair in sorted(buckets):
        matches = buckets[pair]
        if len(matches) != 1:
            ambiguous += len(matches)
            continue
        output.writerow(matches[0])
        regions.add(matches[0][2])
        kept += 1
    return buffer.getvalue().encode("utf8"), dict(
        rows=kept, regions=len(regions), invalid=invalid, ambiguous=ambiguous
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Use only local pinned slices")
    parser.add_argument(
        "--cache", type=Path, help="Existing read-only cache under .tmp (offline only)"
    )
    args = parser.parse_args()
    if args.cache is not None and not (
        args.offline and args.cache.resolve().is_relative_to(ROOT / ".tmp")
    ):
        parser.error("--cache requires --offline and a local path under .tmp")
    if WORK.resolve() != WORK or (WORK / "cache").resolve() != WORK / "cache":
        parser.error("use a regular working directory")
    data, counts = build(candidates(offline=args.offline, cache=args.cache))
    if hashlib.sha256(data).hexdigest() != EXPECTED:
        raise ValueError("unreviewed CSV content")
    WORK.mkdir(parents=True, exist_ok=True)
    dest = WORK / "unique.csv"
    if dest.is_symlink():
        raise ValueError("unexpected output link")
    if dest.exists():
        if dest.read_bytes() != data:
            raise ValueError("refusing to replace another CSV")
    else:
        with tempfile.NamedTemporaryFile(dir=WORK, delete=False) as out:
            out.write(data)
        Path(out.name).replace(dest)
    print(
        json.dumps(
            dict(
                source="gar",
                license="FNS-open-data",
                release=DATE,
                sha256=EXPECTED,
                **counts,
                path=dest.relative_to(ROOT).as_posix(),
                applied=False,
            )
        )
    )


if __name__ == "__main__":
    main()
