import sqlite3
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
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM utxos").fetchone()[0], 0)
                self.assertEqual(
                    db.execute(
                        "SELECT value FROM metadata WHERE key='bootstrap_issued_sats'"
                    ).fetchone()[0],
                    "0",
                )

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
            with sqlite3.connect(path) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM utxos").fetchone()[0], 0)
                self.assertEqual(
                    db.execute(
                        "SELECT value FROM metadata WHERE key='bootstrap_issued_sats'"
                    ).fetchone()[0],
                    "0",
                )


if __name__ == "__main__":
    unittest.main()
