"""Synthetic checks for the converter. No network, GAR content or database."""

import csv
import hashlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

from . import download
from .export import build


class GarTest(unittest.TestCase):
    def test_same_region_ambiguity_does_not_hide_another_region(self):
        rows = [
            (str(UUID(int=1)), "Тёплое", "Регион А"),
            (str(UUID(int=2)), "теплое", "Регион А"),
            (str(UUID(int=3)), "Тёплое", "Регион Б"),
            (str(UUID(int=4)), "=test", "Регион Б"),
        ]
        data, counts = build(rows)
        self.assertEqual(counts, dict(ambiguous=2, invalid=1, regions=1, rows=1))
        self.assertEqual(list(csv.reader(io.StringIO(data.decode())))[1:], [list(rows[2])])
        with self.assertRaisesRegex(ValueError, "duplicate"):
            build([rows[0], rows[0]])

    def test_no_fallback_to_full_download(self):
        with (
            tempfile.TemporaryDirectory() as folder,
            patch.object(download.urllib.request, "build_opener") as opener,
        ):
            cache = Path(folder)
            response = opener.return_value.open.return_value.__enter__.return_value
            for status, span in [(200, ""), (206, "bytes 4-7/123")]:
                with self.subTest(status=status):
                    response.status = status
                    response.headers = {"Content-Range": span}
                    with self.assertRaisesRegex(ValueError, "slice"):
                        download.read_range(4, 8, "0" * 64, cache, False)
                    response.read.assert_not_called()
            response.headers = {"Content-Range": f"bytes 4-7/{download.SIZE}"}
            response.read.return_value = b"test"
            digest = hashlib.sha256(b"test").hexdigest()
            self.assertEqual(download.read_range(4, 8, digest, cache, False), b"test")
            opener.reset_mock()
            with self.assertRaisesRegex(ValueError, "unexpected"):
                download.read_range(4, 8, "0" * 64, cache, True)
            with self.assertRaisesRegex(ValueError, "outside pinned"):
                download.Snapshot(offline=True, cache=cache).read()
            opener.assert_not_called()
