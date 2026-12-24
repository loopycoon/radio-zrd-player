"""Stream active address objects and the snapshot's own type dictionaries."""

import re
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .download import Snapshot

DATE = "2026-12-08"
STAMP = r"20261207_[a-f0-9-]{36}\.XML"


def dictionary(archive, key):
    paths = [n for n in archive.namelist() if re.fullmatch("AS_" + key + "_" + STAMP, n)]
    if len(paths) != 1:
        raise ValueError("missing or duplicate GAR dictionary")
    return [e for e in ET.fromstring(archive.read(paths[0])) if e.get("ISACTIVE") == "true"]


def region_label(code, kind, name):
    if kind == "респ.":
        return f"{name} Республика" if name.endswith("ая") else f"Республика {name}"
    if code in {"42", "86"} or kind in {"г.", "г.ф.з."}:
        return name
    if code == "21" and kind == "Чувашия":
        return f"{name} {kind}"
    suffix = {
        "обл.": "область",
        "край": "край",
        "а.обл.": "автономная область",
        "а.окр.": "автономный округ",
    }[kind]
    return f"{name} {suffix}"


def candidates(*, offline=False, cache=None):
    with Snapshot(offline=offline, cache=cache) as data, ZipFile(data) as archive:
        levels = {r.attrib["LEVEL"]: r.attrib["NAME"] for r in dictionary(archive, "OBJECT_LEVELS")}
        if levels.get("5") != "Город" or levels.get("6") != "Населенный пункт":
            raise ValueError("unexpected GAR object levels")
        types = {
            (r.attrib["LEVEL"], r.attrib["SHORTNAME"])
            for r in dictionary(archive, "ADDR_OBJ_TYPES")
        }
        files = [
            i
            for i in archive.infolist()
            if re.fullmatch(r"[0-9]{2}/AS_ADDR_OBJ_" + STAMP, i.filename)
        ]
        if len(files) != 96 or len({i.filename[:2] for i in files}) != 96:
            raise ValueError("unexpected set of GAR territories")
        for info in sorted(files, key=lambda item: item.header_offset):
            code = info.filename[:2]
            labels, records = [], []
            with archive.open(info) as xml:
                for _, element in ET.iterparse(xml):
                    if element.tag == "OBJECT":
                        a = element.attrib
                        if (
                            a["ISACTUAL"] == a["ISACTIVE"] == "1"
                            and a["STARTDATE"] <= DATE <= a["ENDDATE"]
                        ):
                            level, kind = a["LEVEL"], a["TYPENAME"]
                            if level == "1":
                                labels.append(
                                    a["NAME"]
                                    if code == "99"
                                    else region_label(code, kind, a["NAME"])
                                )
                            if (
                                (level, kind) in types
                                and kind != "с/с"
                                and (
                                    level in {"5", "6"}
                                    or (level in {"1", "2"} and kind in {"г.", "г.ф.з."})
                                )
                            ):
                                records.append((a["OBJECTGUID"], a["NAME"]))
                    element.clear()
            if code == "99" or (not labels and not records):
                continue
            if len(labels) != 1:
                raise ValueError("missing or ambiguous regional label")
            for uid, name in records:
                yield uid, name, labels[0]
