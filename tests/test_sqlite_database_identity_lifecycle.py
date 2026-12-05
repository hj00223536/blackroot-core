"""Fail-closed tests for the locked SQLite database identity lifecycle."""
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from src.blackroot_data_dir_lock import DataDirectoryLock
from src.blackroot_database_identity import DatabaseIdentityBinding
from src.blackroot_sqlite import SQLiteTransactionCoordinator


def binding(*, network_byte=1):
    return DatabaseIdentityBinding(
        schema_version=6,
        network_id=bytes([network_byte]) * 32,
        message_magic=bytes.fromhex("a1b2c3d4"),
        protocol_version=2,
        genesis_hash=bytes.fromhex("23" * 32),
        pow_limit=(1 << 240) - 1,
    )


def database_snapshot(path):
    """Capture database and SQLite sidecars byte-for-byte."""
    result = {}
    for candidate in (
        path,
        Path(str(path) + "-wal"),
        Path(str(path) + "-shm"),
        Path(str(path) + "-journal"),
    ):
        result[candidate.name] = candidate.read_bytes() if candidate.exists() else None
    return result


class SQLiteDatabaseIdentityLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.directory.chmod(0o700)
        self.database = self.directory / "node.sqlite"

    def tearDown(self):
        self.temp.cleanup()

    def held_lock(self):
        return DataDirectoryLock(self.directory)

    def test_new_database_is_bound_atomically_in_first_transaction(self):
        expected = binding()
        with self.held_lock() as lock:
            with SQLiteTransactionCoordinator(
                self.database, identity_binding=expected, data_directory_lock=lock
            ) as coordinator:
                with coordinator.transaction():
                    pass

        connection = sqlite3.connect(f"file:{self.database}?mode=ro", uri=True)
        try:
            rows = dict(connection.execute(
                "SELECT key, value FROM blackroot_database_identity"
            ).fetchall())
        finally:
            connection.close()
        self.assertEqual(DatabaseIdentityBinding.from_metadata(rows), expected)

    def test_wal_is_enabled_only_after_identity_transaction_commits(self):
        expected = binding()
        with self.held_lock() as lock:
            with SQLiteTransactionCoordinator(
                self.database, identity_binding=expected, data_directory_lock=lock
            ) as coordinator:
                before = coordinator._connection.execute(
                    "PRAGMA journal_mode"
                ).fetchone()[0].lower()
                self.assertNotEqual(before, "wal")
                with coordinator.transaction():
                    pass
                after = coordinator._connection.execute(
                    "PRAGMA journal_mode"
                ).fetchone()[0].lower()
                self.assertEqual(after, "wal")

    def test_legacy_unbound_database_is_rejected_without_mutation(self):
        connection = sqlite3.connect(self.database)
        try:
            connection.execute("CREATE TABLE legacy_state(value TEXT)")
            connection.execute("INSERT INTO legacy_state VALUES('preserve-me')")
            connection.commit()
        finally:
            connection.close()
        before = database_snapshot(self.database)

        with self.held_lock() as lock:
            with self.assertRaisesRegex(RuntimeError, "no BLACKROOT identity"):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(),
                    data_directory_lock=lock,
                ):
                    self.fail("unbound database must not open")

        self.assertEqual(database_snapshot(self.database), before)

    def test_malformed_identity_metadata_is_rejected_without_mutation(self):
        connection = sqlite3.connect(self.database)
        try:
            connection.execute(
                "CREATE TABLE blackroot_database_identity "
                "(key TEXT PRIMARY KEY, value TEXT NOT NULL) WITHOUT ROWID"
            )
            connection.execute(
                "INSERT INTO blackroot_database_identity(key, value) VALUES('network_id', '00')"
            )
            connection.commit()
        finally:
            connection.close()
        before = database_snapshot(self.database)

        with self.held_lock() as lock:
            with self.assertRaises(ValueError):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(),
                    data_directory_lock=lock,
                ):
                    self.fail("malformed identity metadata must not open")

        self.assertEqual(database_snapshot(self.database), before)

    def test_mismatched_identity_is_rejected_without_mutation(self):
        with self.held_lock() as lock:
            with SQLiteTransactionCoordinator(
                self.database, identity_binding=binding(),
                data_directory_lock=lock,
            ) as coordinator:
                with coordinator.transaction():
                    pass
        before = database_snapshot(self.database)

        with self.held_lock() as lock:
            with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(network_byte=2),
                    data_directory_lock=lock,
                ):
                    self.fail("mismatched database must not open")

        self.assertEqual(database_snapshot(self.database), before)

    def test_orphan_wal_sidecar_is_rejected_without_creating_database(self):
        wal = Path(str(self.database) + "-wal")
        wal.write_bytes(b"orphan wal")
        before = database_snapshot(self.database)
        with self.held_lock() as lock:
            with self.assertRaisesRegex(RuntimeError, "sidecars exist without the main database"):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(),
                    data_directory_lock=lock,
                ):
                    self.fail("orphan WAL must not initialize a database")
        self.assertEqual(database_snapshot(self.database), before)

    def test_empty_database_with_sidecar_is_rejected_without_mutation(self):
        self.database.write_bytes(b"")
        wal = Path(str(self.database) + "-wal")
        wal.write_bytes(b"orphan wal")
        Path(str(self.database) + "-shm").write_bytes(b"orphan shm")
        before = database_snapshot(self.database)
        with self.held_lock() as lock:
            with self.assertRaisesRegex(RuntimeError, "empty database has SQLite sidecars"):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(),
                    data_directory_lock=lock,
                ):
                    self.fail("empty database with sidecars must not initialize")
        self.assertEqual(database_snapshot(self.database), before)

    def test_wal_without_shared_memory_is_rejected_without_mutation(self):
        with self.held_lock() as lock:
            with SQLiteTransactionCoordinator(
                self.database, identity_binding=binding(),
                data_directory_lock=lock,
            ) as coordinator:
                with coordinator.transaction():
                    pass
        wal = Path(str(self.database) + "-wal")
        shm = Path(str(self.database) + "-shm")
        wal.write_bytes(b"orphan wal")
        if shm.exists():
            shm.unlink()
        before = database_snapshot(self.database)
        with self.held_lock() as lock:
            with self.assertRaisesRegex(RuntimeError, "WAL without its shared-memory sidecar"):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(),
                    data_directory_lock=lock,
                ):
                    self.fail("WAL without SHM must fail closed")
        self.assertEqual(database_snapshot(self.database), before)

    def test_rollback_journal_is_rejected_without_mutation(self):
        with self.held_lock() as lock:
            with SQLiteTransactionCoordinator(
                self.database, identity_binding=binding(),
                data_directory_lock=lock,
            ) as coordinator:
                with coordinator.transaction():
                    pass
        journal = Path(str(self.database) + "-journal")
        journal.write_bytes(b"unrecovered journal")
        before = database_snapshot(self.database)
        with self.held_lock() as lock:
            with self.assertRaisesRegex(RuntimeError, "rollback journal"):
                with SQLiteTransactionCoordinator(
                    self.database, identity_binding=binding(),
                    data_directory_lock=lock,
                ):
                    self.fail("rollback journal must fail closed")
        self.assertEqual(database_snapshot(self.database), before)

    def test_concurrent_process_initialization_serializes_and_binds_once(self):
        script = r"""
import sys
from pathlib import Path
from src.blackroot_data_dir_lock import DataDirectoryLock
from src.blackroot_database_identity import DatabaseIdentityBinding
from src.blackroot_sqlite import SQLiteTransactionCoordinator

directory = Path(sys.argv[1])
database = directory / "node.sqlite"
expected = DatabaseIdentityBinding(
    schema_version=6,
    network_id=bytes([1]) * 32,
    message_magic=bytes.fromhex("a1b2c3d4"),
    protocol_version=2,
    genesis_hash=bytes.fromhex("23" * 32),
    pow_limit=(1 << 240) - 1,
)
with DataDirectoryLock(directory) as lock:
    with SQLiteTransactionCoordinator(
        database, identity_binding=expected, data_directory_lock=lock
    ) as coordinator:
        with coordinator.transaction():
            pass
"""
        repository_root = Path(__file__).resolve().parents[1]
        processes = [
            subprocess.Popen(
                [sys.executable, "-c", script, str(self.directory)],
                cwd=repository_root,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            for _ in range(2)
        ]
        results = [process.communicate(timeout=20) for process in processes]
        returncodes = [process.returncode for process in processes]
        self.assertIn(0, returncodes)
        self.assertTrue(
            all(code in (0, 1) for code in returncodes),
            msg="\n".join(
                f"exit={process.returncode}\nstdout={stdout}\nstderr={stderr}"
                for process, (stdout, stderr) in zip(processes, results)
            ),
        )
        for process, (stdout, stderr) in zip(processes, results):
            if process.returncode == 1:
                self.assertIn(
                    "another BLACKROOT node already holds data directory",
                    stderr,
                )

        # The non-blocking directory lock intentionally rejects a concurrent
        # opener. Once the first process exits, retrying must validate and
        # reuse the identity-bound database rather than initialize it again.
        retry = subprocess.run(
            [sys.executable, "-c", script, str(self.directory)],
            cwd=repository_root,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(
            retry.returncode, 0,
            msg=f"stdout={retry.stdout}\nstderr={retry.stderr}",
        )

        connection = sqlite3.connect(f"file:{self.database}?mode=ro", uri=True)
        try:
            rows = dict(connection.execute(
                "SELECT key, value FROM blackroot_database_identity"
            ).fetchall())
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM blackroot_database_identity"
                ).fetchone()[0],
                6,
            )
        finally:
            connection.close()
        self.assertEqual(
            DatabaseIdentityBinding.from_metadata(rows), binding()
        )

    def test_identity_enforcement_requires_held_directory_lock(self):
        with self.assertRaisesRegex(RuntimeError, "held data-directory lock"):
            with SQLiteTransactionCoordinator(
                self.database, identity_binding=binding()
            ):
                self.fail("database must not open without lock")
        self.assertFalse(self.database.exists())


if __name__ == "__main__":
    unittest.main()
