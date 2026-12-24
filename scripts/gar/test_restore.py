"""Local tests use only synthetic data and no database."""

import base64
import hashlib
import lzma
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from . import restore


class RestoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.module = self.base / "gar_20261208.py"
        self.dest = self.base / ".tmp" / "gar-20261208" / "unique.csv"
        self.data = b"external_id,canonical_name,region_name\n"
        self.enterContext(patch.multiple(
            restore, SIZE=len(self.data), SHA256=hashlib.sha256(self.data).hexdigest(),
            WORK=self.dest.parent,
        ))
        self.packed = lzma.compress(self.data, preset=5)
        self.write(self.packed)

    def write(self, stream):
        self.module.write_bytes(restore.PREFIX + base64.b64encode(stream) + restore.SUFFIX)

    def test_roundtrip_and_idempotency(self):
        self.assertEqual(restore.restore(self.module), "restored")
        self.assertEqual(restore.restore(self.module), "already verified")
        self.assertEqual(self.dest.read_bytes(), self.data)

    def test_rejects_altered_and_oversize_data(self):
        for inp in [self.packed[:-1], self.packed * 2,
                    lzma.compress(b"x" * len(self.data)), lzma.compress(self.data * 100)]:
            self.write(inp)
            with self.assertRaises(ValueError):
                restore.restore(self.module)
            self.assertFalse(self.dest.exists())

    def test_refuses_code_and_bad_encoding(self):
        good = self.module.read_bytes()
        for raw in [b"raise SystemExit(1)\n" + good, good + b"raise SystemExit(1)\n",
                    restore.PREFIX + b"$" + restore.SUFFIX]:
            self.module.write_bytes(raw)
            with self.assertRaises(ValueError):
                restore.restore(self.module)
        self.assertFalse(self.dest.exists())

    def test_size_limit(self):
        with patch.object(restore, "MAX_MODULE", 32), self.assertRaises(ValueError):
            restore.restore(self.module)

    def test_preserves_unrelated_file(self):
        self.dest.parent.mkdir(parents=True)
        other = b"!" * len(self.data)
        self.dest.write_bytes(other)
        with self.assertRaises(ValueError):
            restore.restore(self.module)
        self.assertEqual(self.dest.read_bytes(), other)
        self.assertEqual(list(self.dest.parent.iterdir()), [self.dest])

    def test_rejects_link(self):
        self.dest.parent.mkdir(parents=True)
        try:
            self.dest.symlink_to(self.module)
        except OSError:
            self.skipTest("symlinks unavailable")
        with self.assertRaises(ValueError):
            restore.restore(self.module)
        self.assertTrue(self.dest.is_symlink())


if __name__ == "__main__":
    unittest.main()
