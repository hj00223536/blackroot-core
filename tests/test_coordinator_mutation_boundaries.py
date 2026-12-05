import tempfile
import unittest
from pathlib import Path

from src.blackroot_sqlite import SQLiteTransactionCoordinator
from src.blackroot_transactions import OutPoint, Transaction, TxInput, TxOutput
from src.blackroot_utxo_db import UTXOStore


class CoordinatorMutationBoundaryTests(unittest.TestCase):
    def test_pre_activation_bootstrap_issuance_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coordinator.sqlite"
            with SQLiteTransactionCoordinator(path) as coordinator:
                with coordinator.transaction() as connection:
                    store = UTXOStore(path, connection=connection, _allow_standalone=True)
                    with self.assertRaisesRegex(RuntimeError, "bootstrap issuance.*not yet"):
                        store.add_genesis_output(
                            OutPoint(bytes.fromhex("11" * 32), 0),
                            TxOutput(100, b"bootstrap"),
                        )
                    self.assertEqual(store.count(), 0)
                    self.assertEqual(store.issued_total(), 0)

    def test_pre_activation_accounting_only_apply_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "coordinator.sqlite"
            with SQLiteTransactionCoordinator(path) as coordinator:
                with coordinator.transaction() as connection:
                    store = UTXOStore(path, connection=connection, _allow_standalone=True)
                    with self.assertRaisesRegex(RuntimeError, "apply.*not yet"):
                        store.apply(Transaction(1, (TxInput(OutPoint(bytes.fromhex("22" * 32), 0)),), (TxOutput(1, b"x"),)))
                    self.assertEqual(store.count(), 0)
                    self.assertEqual(store.issued_total(), 0)


if __name__ == "__main__":
    unittest.main()
