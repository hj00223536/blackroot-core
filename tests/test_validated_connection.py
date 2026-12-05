import tempfile
from contextlib import closing
import unittest
from pathlib import Path

from src.blackroot_blocks import Block, COINBASE_INDEX, ZERO_TXID
from src.blackroot_chain import BlockHeader, HeaderChain
from src.blackroot_consensus import block_subsidy, check_proof_of_work, decode_compact_target
from src.blackroot_transactions import OutPoint, Transaction, TxInput, TxOutput, merkle_root
from src.blackroot_utxo_db import UTXOStore
from src.blackroot_sqlite import SQLiteTransactionCoordinator

BITS = 0x207fffff
POW_LIMIT = decode_compact_target(BITS)


def coinbase(height):
    tag = height.to_bytes(2, "little")
    return Transaction(1, (TxInput(OutPoint(ZERO_TXID, COINBASE_INDEX), tag),),
                       (TxOutput(block_subsidy(height), b"miner"),))


def mined_block(transactions, previous, timestamp):
    root = merkle_root([tx.txid for tx in transactions])
    for nonce in range(10000):
        header = BlockHeader(1, previous, root, timestamp, BITS, nonce)
        if check_proof_of_work(header.serialize(), BITS, POW_LIMIT):
            return Block(header, tuple(transactions))
    raise AssertionError("test nonce search exhausted")


class ValidatedConnectionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = UTXOStore(Path(self.tmp.name) / "chain.sqlite", _allow_standalone=True)
        self.genesis = mined_block([coinbase(0)], bytes(32), 1)
        self.headers = HeaderChain(POW_LIMIT, self.genesis.header, adjusted_time_provider=lambda: 1_000_000)

    def test_connects_only_header_selected_by_validated_best_chain(self):
        self.assertEqual(
            self.store.connect_validated_block(self.genesis, 0, self.headers), 0
        )
        child = mined_block([coinbase(1)], self.genesis.header.hash, 2)
        self.headers.add(child.header)
        self.assertEqual(self.store.connect_validated_block(child, 1, self.headers), 0)
        self.assertEqual(self.store.tip(), (1, child.header.hash))

    def test_rejects_coinbase_overpayment_without_mutating_persistent_state(self):
        overpay = Transaction(
            1,
            (TxInput(OutPoint(ZERO_TXID, COINBASE_INDEX), b"\x01\x01"),),
            (TxOutput(block_subsidy(0) + 1, b"miner"),),
        )
        invalid_genesis = mined_block([overpay], bytes(32), 1)
        invalid_headers = HeaderChain(POW_LIMIT, invalid_genesis.header, adjusted_time_provider=lambda: 1_000_000)

        with self.assertRaisesRegex(ValueError, "coinbase reward exceeds subsidy"):
            self.store.connect_validated_block(invalid_genesis, 0, invalid_headers)

        self.assertIsNone(self.store.tip())
        self.assertEqual(self.store.count(), 0)
        self.store.verify_integrity()

    def test_rejects_body_that_does_not_match_selected_header_merkle_root(self):
        malformed = Block(self.genesis.header, (coinbase(0), coinbase(0)))
        with self.assertRaisesRegex(ValueError, "more than one coinbase|duplicate transaction ids|merkle root"):
            self.store.connect_validated_block(malformed, 0, self.headers)
        self.assertIsNone(self.store.tip())
        self.assertEqual(self.store.count(), 0)

    def test_rejects_header_not_in_validated_chain_without_mutation(self):
        impostor = mined_block([coinbase(0)], bytes(32), 3)
        with self.assertRaisesRegex(ValueError, "not the selected validated"):
            self.store.connect_validated_block(impostor, 0, self.headers)
        self.assertIsNone(self.store.tip())
        self.assertEqual(self.store.count(), 0)

    def test_rejects_nonconsecutive_validated_height(self):
        with self.assertRaisesRegex(ValueError, "above validated header-chain tip"):
            self.store.connect_validated_block(self.genesis, 1, self.headers)
        self.assertIsNone(self.store.tip())

    def test_rejects_wrong_header_chain_type(self):
        with self.assertRaisesRegex(TypeError, "header_chain"):
            self.store.connect_validated_block(self.genesis, 0, object())


    def test_owned_connections_are_closed_after_read_and_initialization(self):
        import sqlite3
        from unittest.mock import patch

        original_connect = sqlite3.connect
        opened = []

        def tracking_connect(*args, **kwargs):
            connection = original_connect(*args, **kwargs)
            opened.append(connection)
            return connection

        path = Path(self.tmp.name) / "connection-lifecycle.sqlite"
        with patch("src.blackroot_utxo_db.sqlite3.connect", side_effect=tracking_connect):
            store = UTXOStore(path, _allow_standalone=True)
            self.assertEqual(store.count(), 0)
            self.assertIsNone(store.tip())

        self.assertGreaterEqual(len(opened), 3)
        for connection in opened:
            with self.assertRaises(sqlite3.ProgrammingError):
                connection.execute("SELECT 1")

    def test_connect_block_uses_coordinator_owned_transaction(self):
        shared_path = Path(self.tmp.name) / "shared.sqlite"
        with SQLiteTransactionCoordinator(shared_path) as coordinator:
            with coordinator.transaction() as connection:
                store = UTXOStore(shared_path, connection=connection, _allow_standalone=True)
                self.assertEqual(
                    store.connect_validated_block(self.genesis, 0, self.headers), 0
                )
                self.assertEqual(store.tip(), (0, self.genesis.header.hash))
        reopened = UTXOStore(shared_path, _allow_standalone=True)
        self.assertEqual(reopened.tip(), (0, self.genesis.header.hash))

    def test_store_does_not_close_coordinator_owned_connection(self):
        shared_path = Path(self.tmp.name) / "borrowed-connection.sqlite"
        with SQLiteTransactionCoordinator(shared_path) as coordinator:
            with coordinator.transaction() as connection:
                store = UTXOStore(shared_path, connection=connection, _allow_standalone=True)
                self.assertEqual(store.count(), 0)
                self.assertIsNone(store.tip())
                self.assertTrue(coordinator.is_open)
                self.assertEqual(connection.execute("SELECT 1").fetchone()[0], 1)
                self.assertTrue(connection.in_transaction)

    def test_outer_rollback_reverts_complete_utxo_block_connection(self):
        shared_path = Path(self.tmp.name) / "rollback-block.sqlite"
        with SQLiteTransactionCoordinator(shared_path) as coordinator:
            with self.assertRaisesRegex(RuntimeError, "abort after block connection"):
                with coordinator.transaction() as connection:
                    store = UTXOStore(shared_path, connection=connection, _allow_standalone=True)
                    store.connect_validated_block(self.genesis, 0, self.headers)
                    self.assertEqual(store.tip(), (0, self.genesis.header.hash))
                    raise RuntimeError("abort after block connection")
        with closing(__import__("sqlite3").connect(shared_path)) as db:
            tables = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='blocks'"
            ).fetchall()
        self.assertEqual(tables, [])

    def test_coordinator_mode_requires_active_outer_transaction_for_block_write(self):
        shared_path = Path(self.tmp.name) / "no-outer.sqlite"
        with SQLiteTransactionCoordinator(shared_path) as coordinator:
            with self.assertRaisesRegex(RuntimeError, "active outer transaction"):
                UTXOStore(shared_path, connection=coordinator.connection, _allow_standalone=True)


    def test_persistent_connection_always_supplies_complete_utxo_provenance(self):
        from unittest.mock import patch
        from src import blackroot_utxo_db

        original_validate = blackroot_utxo_db.validate_block_transactions
        observed_provenance = []

        def recording_validate(block, parent_utxos, height, parent_provenance=None, median_time_past=None):
            observed_provenance.append((dict(parent_utxos), parent_provenance))
            return original_validate(
                block, parent_utxos, height, parent_provenance, median_time_past
            )

        with patch(
            "src.blackroot_utxo_db.validate_block_transactions",
            side_effect=recording_validate,
        ):
            self.store.connect_validated_block(self.genesis, 0, self.headers)
            child = mined_block([coinbase(1)], self.genesis.header.hash, 2)
            self.headers.add(child.header)
            self.store.connect_validated_block(child, 1, self.headers)

        self.assertEqual(len(observed_provenance), 2)
        for parent_utxos, provenance in observed_provenance:
            self.assertIsNotNone(provenance)
            self.assertEqual(set(provenance), set(parent_utxos))
        self.assertTrue(observed_provenance[1][0])
        self.assertTrue(all(
            hasattr(item, "created_height")
            and hasattr(item, "is_coinbase")
            and hasattr(item, "created_median_time_past")
            for item in observed_provenance[1][1].values()
        ))

if __name__ == "__main__":
    unittest.main()
