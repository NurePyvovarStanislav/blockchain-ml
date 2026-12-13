"""Off-chain checks. No RPC server, wallets or third-party Python packages needed."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from offchain.storage import file_hash, get, open_store, put, sha256
from offchain.verify import verify_file


class StorageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.db = Path(temp.name) / "objects.db"
        self.file = Path(temp.name) / "download.bin"

    def test_exact_binary_round_trip_after_reopening(self):
        raw = bytes(range(256)) * 512 + b"\x00\r\n\xff"
        with open_store(self.db) as db:
            key = put(db, raw)
            row = db.execute("SELECT typeof(sha256), length(sha256), typeof(payload) "
                             "FROM objects").fetchone()
            self.assertEqual(row, ("blob", 32, "blob"))
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone()[0], "wal")
        with open_store(self.db) as db:
            self.file.write_bytes(get(db, key))
        self.assertEqual(self.file.read_bytes(), raw)
        self.assertEqual(file_hash(self.file), "0x" + hashlib.sha256(raw).hexdigest())

    def test_duplicate_bytes_use_one_row(self):
        with open_store(self.db) as db:
            self.assertEqual(put(db, b"stub-model-artifact"), put(db, b"stub-model-artifact"))
            self.assertEqual(db.execute("SELECT COUNT(*) FROM objects").fetchone()[0], 1)

    def test_semantically_equal_json_has_distinct_keys(self):
        first, second = b'{"weight":"400"}\n', b'{"weight": "400"}\r\n'
        self.assertEqual(json.loads(first), json.loads(second))
        with open_store(self.db) as db:
            self.assertNotEqual(put(db, first), put(db, second))

    def test_unknown_or_malformed_key(self):
        with open_store(self.db) as db:
            with self.assertRaises(KeyError):
                get(db, sha256(b"missing"))
            with self.assertRaises(ValueError):
                get(db, "0xbeef")

    def test_corruption_blocks_export_and_silent_replacement(self):
        with open_store(self.db) as db:
            digest = put(db, b"original")
            db.execute("UPDATE objects SET payload = ?", (b"modified",))
            with self.assertRaises(ValueError):
                get(db, digest)
            with self.assertRaises(ValueError):
                put(db, b"original")

    def test_rejects_one_byte_change_and_wrong_reference(self):
        original = b'{"weight":"400"}'
        reference = sha256(original)
        with redirect_stdout(io.StringIO()):
            self.file.write_bytes(original)
            self.assertTrue(verify_file(self.file, reference))
            self.assertFalse(verify_file(self.file, sha256(b"other proposal")))
            self.file.write_bytes(b'{"weight":"900"}')
            self.assertFalse(verify_file(self.file, reference))


if __name__ == "__main__":
    unittest.main()
