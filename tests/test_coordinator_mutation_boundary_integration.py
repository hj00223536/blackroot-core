import sqlite3
from contextlib import closing
import tempfile
import unittest
from pathlib import Path

from src.blackroot_sqlite import SQLiteTransactionCoordinator
from src.blackroot_transactions import OutPoint, Transaction, TxInput, TxOutput
from src.blackroot_utxo_db import UTXOStore


class CoordinatorMutationBoundaryIntegrationTests(unittest.TestCase):
    def test_coordinator_store_rejects_unverified_bootstrap_issuance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coordinator.sqlite"
            with SQLiteTransactionCoordinator(path) as coordinator:
                with self.assertRaisesRegex(RuntimeError, "bootstrap issuance.*not yet"):
                    with coordinator.transaction() as connection:
                        store = UTXOStore(
                            path, connection=connection, _allow_standalone=True
                        )
                        store.add_genesis_output(
                            OutPoint(bytes.fromhex("11" * 32), 0),
                            TxOutput(100, b"bootstrap"),
                        )
            with closing(sqlite3.connect(path)) as db:
                tables = db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            self.assertEqual(tables, [])

    def test_coordinator_store_rejects_direct_block_connection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coordinator.sqlite"
            with SQLiteTransactionCoordinator(path) as coordinator:
                with coordinator.transaction() as connection:
                    store = UTXOStore(
                        path, connection=connection, _allow_standalone=True
                    )
                    with self.assertRaisesRegex(RuntimeError, "direct connect_block is disabled"):
                        store.connect_block(None, 0)

    def test_coordinator_store_rejects_direct_reorganization(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coordinator.sqlite"
            with SQLiteTransactionCoordinator(path) as coordinator:
                with coordinator.transaction() as connection:
                    store = UTXOStore(
                        path, connection=connection, _allow_standalone=True
                    )
                    with self.assertRaisesRegex(RuntimeError, "direct reorganize is disabled"):
                        store.reorganize((), ())

    def test_coordinator_store_rejects_accounting_only_apply(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coordinator.sqlite"
            tx = Transaction(
                1,
                (TxInput(OutPoint(bytes.fromhex("22" * 32), 0)),),
                (TxOutput(1, b"recipient"),),
            )
            with SQLiteTransactionCoordinator(path) as coordinator:
                with self.assertRaisesRegex(RuntimeError, "apply.*not yet"):
                    with coordinator.transaction() as connection:
                        store = UTXOStore(
                            path, connection=connection, _allow_standalone=True
                        )
                        store.apply(tx)
            with closing(sqlite3.connect(path)) as db:
                tables = db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name NOT LIKE 'sqlite_%'"
                ).fetchall()
            self.assertEqual(tables, [])


if __name__ == "__main__":
    unittest.main()
