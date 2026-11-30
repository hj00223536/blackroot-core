import sqlite3
import tempfile
import unittest
from pathlib import Path

from src.blackroot_network_binding import PersistentNetworkBinding
from src.blackroot_sqlite import SQLiteTransactionCoordinator


def binding():
    return PersistentNetworkBinding(
        network_id=bytes.fromhex("01" * 32),
        message_magic=bytes.fromhex("b2a1c3d4"),
        protocol_version=1,
        genesis_hash=bytes.fromhex("02" * 32),
        pow_limit_be=(123456).to_bytes(32, "big"),
    )


def snapshot(path):
    result = {}
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm"), Path(str(path) + "-journal")):
        result[candidate.name] = candidate.read_bytes() if candidate.exists() else None
    return result


class PersistentNetworkBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "node.sqlite"

    def test_empty_database_binding_is_atomic_and_idempotent(self):
        expected = binding()
        self.path.touch()
        expected.preflight_read_only(self.path)
        with SQLiteTransactionCoordinator(self.path) as coordinator:
            with coordinator.transaction() as db:
                expected.bind_startup_transaction(db)
        expected.preflight_read_only(self.path)
        with SQLiteTransactionCoordinator(self.path) as coordinator:
            with coordinator.transaction() as db:
                expected.bind_startup_transaction(db)
        expected.preflight_read_only(self.path)

    def test_each_identity_mismatch_is_rejected_without_file_mutation(self):
        expected = binding()
        with SQLiteTransactionCoordinator(self.path) as coordinator:
            with coordinator.transaction() as db:
                expected.bind_startup_transaction(db)
        variants = (
            PersistentNetworkBinding(bytes.fromhex("03" * 32), expected.message_magic,
                expected.protocol_version, expected.genesis_hash, expected.pow_limit_be),
            PersistentNetworkBinding(expected.network_id, bytes.fromhex("01020304"),
                expected.protocol_version, expected.genesis_hash, expected.pow_limit_be),
            PersistentNetworkBinding(expected.network_id, expected.message_magic, 2,
                expected.genesis_hash, expected.pow_limit_be),
            PersistentNetworkBinding(expected.network_id, expected.message_magic,
                expected.protocol_version, bytes.fromhex("04" * 32), expected.pow_limit_be),
            PersistentNetworkBinding(expected.network_id, expected.message_magic,
                expected.protocol_version, expected.genesis_hash, (123457).to_bytes(32, "big")),
        )
        for mismatch in variants:
            before = snapshot(self.path)
            with self.subTest(binding=mismatch), self.assertRaisesRegex(
                RuntimeError, "does not match configured identity"
            ):
                mismatch.preflight_read_only(self.path)
            self.assertEqual(snapshot(self.path), before)

    def test_nonempty_legacy_database_is_rejected_unchanged(self):
        with sqlite3.connect(self.path) as db:
            db.execute("CREATE TABLE legacy_state(value INTEGER)")
            db.execute("INSERT INTO legacy_state VALUES(7)")
        before = snapshot(self.path)
        with self.assertRaisesRegex(RuntimeError, "no complete network identity binding"):
            binding().preflight_read_only(self.path)
        self.assertEqual(snapshot(self.path), before)

    def test_malformed_binding_table_with_unknown_column_fails_closed(self):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE blackroot_network_binding("
                "singleton INTEGER PRIMARY KEY, schema_version INTEGER, network_id BLOB, "
                "message_magic BLOB, protocol_version INTEGER, genesis_hash BLOB, "
                "pow_limit_be BLOB, unexpected TEXT)"
            )
        before = snapshot(self.path)
        with self.assertRaisesRegex(RuntimeError, "malformed or has unknown fields"):
            binding().preflight_read_only(self.path)
        self.assertEqual(snapshot(self.path), before)

    def test_duplicate_binding_rows_fail_closed(self):
        with sqlite3.connect(self.path) as db:
            db.execute(
                "CREATE TABLE blackroot_network_binding("
                "singleton INTEGER, schema_version INTEGER NOT NULL, network_id BLOB NOT NULL, "
                "message_magic BLOB NOT NULL, protocol_version INTEGER NOT NULL, "
                "genesis_hash BLOB NOT NULL, pow_limit_be BLOB NOT NULL)"
            )
            row = binding()._expected_row()
            db.execute(
                "INSERT INTO blackroot_network_binding VALUES(?,?,?,?,?,?,?)", row
            )
            db.execute(
                "INSERT INTO blackroot_network_binding VALUES(?,?,?,?,?,?,?)", row
            )
        with self.assertRaisesRegex(RuntimeError, "malformed or has unknown fields"):
            binding().preflight_read_only(self.path)


if __name__ == "__main__":
    unittest.main()
