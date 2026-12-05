import sqlite3
from contextlib import contextmanager
import tempfile
import unittest
from pathlib import Path

from src.blackroot_blocks import Block, COINBASE_INDEX, ZERO_TXID
from src.blackroot_chain import BlockHeader, ZERO_HASH
from src.blackroot_consensus import block_subsidy, check_proof_of_work, decode_compact_target
from src.blackroot_node_state import PersistentNodeState
from src.blackroot_transactions import OutPoint, Transaction, TxInput, TxOutput, merkle_root
from src.blackroot_utxo_db import UTXOStore
from src.blackroot_database_identity import DatabaseIdentityBinding
from src.blackroot_data_dir_lock import DataDirectoryLock


BITS = 0x207FFFFF
POW_LIMIT = decode_compact_target(BITS)


def mine_header(prev_hash, merkle, timestamp):
    for nonce in range(10_000):
        header = BlockHeader(1, prev_hash, merkle, timestamp, BITS, nonce)
        if check_proof_of_work(header.serialize(), BITS, POW_LIMIT):
            return header
    raise AssertionError("nonce search exhausted")


def coinbase(height):
    return Transaction(
        1,
        (TxInput(OutPoint(ZERO_TXID, COINBASE_INDEX), script_sig=bytes([height + 1, 1])),),
        (TxOutput(block_subsidy(height), b"miner"),),
    )


def make_block(previous, height, timestamp):
    tx = coinbase(height)
    header = mine_header(previous, merkle_root([tx.txid]), timestamp)
    return Block(header, (tx,))



@contextmanager
def managed_sqlite(connection):
    try:
        yield connection
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()

class PersistentNodeStateTests(unittest.TestCase):
    def database_identity_binding(self):
        return DatabaseIdentityBinding(
            schema_version=UTXOStore.SCHEMA_VERSION,
            network_id=bytes.fromhex("42" * 32),
            message_magic=bytes.fromhex("a1b2c3d4"),
            protocol_version=2,
            genesis_hash=self.genesis_block.header.hash,
            pow_limit=POW_LIMIT,
        )
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.genesis_block = make_block(ZERO_HASH, 0, 1)

    def state(self):
        return PersistentNodeState(
            self.root / "headers.sqlite",
            self.root / "utxos.sqlite",
            POW_LIMIT,
            self.genesis_block.header,
            adjusted_time_provider=lambda: 1_000_000,
            _allow_legacy_standalone=True,
        )

    def coordinated_state(self, database=None):
        path = self.root / "coordinated.sqlite" if database is None else database
        return PersistentNodeState.open_coordinated(
            path, POW_LIMIT, self.genesis_block.header,
            data_dir=self.root,
            identity_binding=self.database_identity_binding(),
            adjusted_time_provider=lambda: 1_000_000,
        )

    def test_strict_bootstrap_policy_is_enforced_before_split_state_open(self):
        utxo_path = self.root / "strict-utxos.sqlite"
        UTXOStore(utxo_path, _allow_standalone=True).add_genesis_output(
            OutPoint(bytes.fromhex("55" * 32), 0),
            TxOutput(1, b"unverified-bootstrap"),
        )
        with self.assertRaisesRegex(
            RuntimeError, "authenticated bootstrap manifest verification is unavailable"
        ):
            PersistentNodeState(
                self.root / "strict-headers.sqlite",
                utxo_path,
                POW_LIMIT,
                self.genesis_block.header,
                require_authenticated_bootstrap=True,
                _allow_legacy_standalone=True,
            )

    def test_strict_bootstrap_policy_is_enforced_during_coordinated_open(self):
        database = self.root / "strict-coordinated.sqlite"
        seed_state = self.coordinated_state(database)
        seed_state.close()
        UTXOStore(database, _allow_standalone=True).add_genesis_output(
            OutPoint(bytes.fromhex("66" * 32), 0),
            TxOutput(1, b"unverified-bootstrap"),
        )
        with self.assertRaisesRegex(
            RuntimeError, "authenticated bootstrap manifest verification is unavailable"
        ):
            PersistentNodeState.open_coordinated(
                database,
                POW_LIMIT,
                self.genesis_block.header,
                data_dir=self.root,
                identity_binding=self.database_identity_binding(),
                adjusted_time_provider=lambda: 1_000_000,
                require_authenticated_bootstrap=True,
            )

    def test_coordinated_empty_state_rejects_unauthenticated_bootstrap_by_default(self):
        database = self.root / "empty-bootstrap-coordinated.sqlite"
        seed_state = self.coordinated_state(database)
        seed_state.close()
        UTXOStore(database, _allow_standalone=True).add_genesis_output(
            OutPoint(bytes.fromhex("68" * 32), 0),
            TxOutput(1, b"unverified-empty-chain-bootstrap"),
        )
        # The default coordinated open must not bypass the strict monetary
        # gate merely because no persisted block tip exists yet.
        with self.assertRaisesRegex(
            RuntimeError, "authenticated bootstrap manifest verification is unavailable"
        ):
            PersistentNodeState.open_coordinated(
                database,
                POW_LIMIT,
                self.genesis_block.header,
                data_dir=self.root,
                identity_binding=self.database_identity_binding(),
                adjusted_time_provider=lambda: 1_000_000,
            )

    def test_strict_bootstrap_policy_is_enforced_by_locked_open_and_releases_lock(self):
        data_dir = self.root / "strict-locked"
        data_dir.mkdir(mode=0o700)
        data_dir.chmod(0o700)
        database = data_dir / "node.sqlite"
        seed_state = PersistentNodeState.open_locked(
            data_dir,
            database,
            POW_LIMIT,
            self.genesis_block.header,
            adjusted_time_provider=lambda: 1_000_000,
            identity_binding=self.database_identity_binding(),
        )
        seed_state.close()
        UTXOStore(database, _allow_standalone=True).add_genesis_output(
            OutPoint(bytes.fromhex("77" * 32), 0),
            TxOutput(1, b"unverified-bootstrap"),
        )
        with self.assertRaisesRegex(
            RuntimeError, "authenticated bootstrap manifest verification is unavailable"
        ):
            PersistentNodeState.open_locked(
                data_dir,
                database,
                POW_LIMIT,
                self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
                require_authenticated_bootstrap=True,
            )
        # A failed strict open must not strand the exclusive directory lock.
        # The database remains intentionally invalid, so probe lock ownership
        # directly rather than attempting a second node open.
        probe_lock = DataDirectoryLock(data_dir).acquire()
        self.assertTrue(probe_lock.is_held)
        probe_lock.release()

    def test_strict_bootstrap_policy_accepts_empty_coordinated_state(self):
        state = PersistentNodeState.open_coordinated(
            self.root / "strict-empty.sqlite",
            POW_LIMIT,
            self.genesis_block.header,
            data_dir=self.root,
            identity_binding=self.database_identity_binding(),
            adjusted_time_provider=lambda: 1_000_000,
            require_authenticated_bootstrap=True,
        )
        try:
            self.assertTrue(state.require_authenticated_bootstrap)
            self.assertIsNone(state.utxos.tip())
        finally:
            state.close()

    def test_legacy_standalone_constructor_is_disabled_by_default(self):
        headers = self.root / "legacy-headers.sqlite"
        utxos = self.root / "legacy-utxos.sqlite"
        with self.assertRaisesRegex(RuntimeError, "legacy standalone multi-file node state is disabled"):
            PersistentNodeState(
                headers,
                utxos,
                POW_LIMIT,
                self.genesis_block.header,
            )
        self.assertFalse(headers.exists())
        self.assertFalse(utxos.exists())

    def test_node_state_rejects_non_boolean_bootstrap_policy(self):
        with self.assertRaisesRegex(TypeError, "require_authenticated_bootstrap must be a bool"):
            PersistentNodeState(
                self.root / "invalid-policy-headers.sqlite",
                self.root / "invalid-policy-utxos.sqlite",
                POW_LIMIT,
                self.genesis_block.header,
                require_authenticated_bootstrap=1,
            )

    def test_direct_coordinated_constructor_requires_lock_before_database_creation(self):
        database = self.root / "unlocked-coordinated.sqlite"
        with self.assertRaisesRegex(RuntimeError, "requires a held data-directory lock"):
            PersistentNodeState(
                database,
                database,
                POW_LIMIT,
                self.genesis_block.header,
                database_path=database,
                _database_identity_binding=self.database_identity_binding(),
            )
        self.assertFalse(database.exists())

    def test_open_coordinated_requires_locked_lifecycle_arguments(self):
        database = self.root / "coordinated-without-lock.sqlite"
        with self.assertRaises(TypeError):
            PersistentNodeState.open_coordinated(
                database,
                POW_LIMIT,
                self.genesis_block.header,
            )
        self.assertFalse(database.exists())

    def test_coordinated_mode_uses_one_database_for_all_node_stores(self):
        state = self.coordinated_state()
        try:
            self.assertTrue(state.coordinated)
            self.assertEqual(state.connect_best_block(self.genesis_block, 0), 0)
            self.assertEqual(state.utxos.tip(), (0, self.genesis_block.header.hash))
            self.assertFalse(state.recovery_journal.pending())
        finally:
            state.close()

        with managed_sqlite(sqlite3.connect(self.root / "coordinated.sqlite")) as db:
            tables = {
                row[0] for row in db.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
        self.assertTrue({"headers", "utxos", "blocks", "recovery_intent"} <= tables)

        reopened = self.coordinated_state()
        try:
            self.assertEqual(reopened.utxos.tip(), (0, self.genesis_block.header.hash))
            self.assertEqual(reopened.headers.chain.best_hash, self.genesis_block.header.hash)
            self.assertFalse(reopened.recovery_journal.pending())
        finally:
            reopened.close()


    def test_coordinated_clock_provider_admits_and_replays_non_genesis_headers(self):
        state = self.coordinated_state()
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        try:
            state.add_header(candidate.header)
            self.assertEqual(state.headers.chain.height, 1)
        finally:
            state.close()

        reopened = self.coordinated_state()
        try:
            self.assertEqual(reopened.headers.chain.height, 1)
            self.assertEqual(
                reopened.headers.chain.get(1).hash,
                candidate.header.hash,
            )
        finally:
            reopened.close()

    def test_persistent_node_state_rejects_manual_clock_without_provider(self):
        state = PersistentNodeState(
            self.root / "clockless-headers.sqlite",
            self.root / "clockless-utxos.sqlite",
            POW_LIMIT,
            self.genesis_block.header,
            _allow_legacy_standalone=True,
        )
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        try:
            with self.assertRaisesRegex(
                RuntimeError, "requires its configured adjusted-time provider"
            ):
                state.add_header(candidate.header, adjusted_time=1_000_000)
            self.assertEqual(state.headers.chain.height, 0)
            self.assertIsNone(state.headers.chain.node(candidate.header.hash))
        finally:
            state.close()

    def test_coordinated_header_addition_is_published_after_commit(self):
        state = self.coordinated_state()
        try:
            candidate = make_block(self.genesis_block.header.hash, 1, 2)
            state.add_header(candidate.header)
            self.assertEqual(state.headers.chain.best_hash, candidate.header.hash)
            self.assertEqual(state.utxos.tip(), None)
        finally:
            state.close()

    def test_synced_header_batch_rolls_back_memory_and_database_on_persist_failure(self):
        state = self.coordinated_state()
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        original_persist = state.headers.persist_chain

        def fail_after_durable_write(chain):
            original_persist(chain)
            raise RuntimeError("simulated failure after synced-header write")

        state.headers.persist_chain = fail_after_durable_write
        try:
            with self.assertRaisesRegex(
                RuntimeError, "simulated failure after synced-header write"
            ):
                state.headers.chain.add_batch(
                    [candidate.header],
                    on_commit=state.persist_synced_headers,
                )

            self.assertEqual(state.headers.chain.height, 0)
            self.assertIsNone(state.headers.chain.node(candidate.header.hash))
            self.assertEqual(state.headers.chain.best_hash, self.genesis_block.header.hash)
        finally:
            state.headers.persist_chain = original_persist
            state.close()

        reopened = self.coordinated_state()
        try:
            self.assertEqual(reopened.headers.chain.height, 0)
            self.assertIsNone(reopened.headers.chain.node(candidate.header.hash))
            self.assertEqual(
                reopened.headers.chain.best_hash,
                self.genesis_block.header.hash,
            )
            self.assertFalse(reopened.recovery_journal.pending())
        finally:
            reopened.close()

    def test_coordinated_reorganization_commits_header_utxo_and_journal_state(self):
        state = self.coordinated_state()
        try:
            state.connect_best_block(self.genesis_block, 0)
            candidate = make_block(self.genesis_block.header.hash, 1, 2)
            state.add_header(candidate.header)
            state.archive_block_body(candidate)
            self.assertEqual(
                state.reorganize_best(),
                (1, candidate.header.hash),
            )
            self.assertEqual(state.utxos.tip(), (1, candidate.header.hash))
            self.assertFalse(state.recovery_journal.pending())
        finally:
            state.close()

    def test_coordinated_competing_branch_reorg_survives_close_and_reopen(self):
        state = self.coordinated_state()
        try:
            state.connect_best_block(self.genesis_block, 0)

            def branch_block(parent_hash, height, timestamp, branch_tag):
                tx = Transaction(
                    1,
                    (TxInput(
                        OutPoint(ZERO_TXID, COINBASE_INDEX),
                        script_sig=branch_tag + bytes([height + 1]),
                    ),),
                    (TxOutput(block_subsidy(height), b"miner-" + branch_tag),),
                )
                header = mine_header(parent_hash, merkle_root([tx.txid]), timestamp)
                return Block(header, (tx,))

            # First activate a two-block branch A.
            a1 = branch_block(self.genesis_block.header.hash, 1, 2, b"A")
            a2 = branch_block(a1.header.hash, 2, 3, b"A")
            for block, timestamp in ((a1, 2), (a2, 3)):
                state.add_header(block.header)
                state.archive_block_body(block)
            self.assertEqual(state.reorganize_best(), (2, a2.header.hash))
            self.assertEqual(state.utxos.tip(), (2, a2.header.hash))

            # Build a longer competing branch B from genesis. Its greater
            # cumulative work must disconnect A and connect all three B blocks.
            b1 = branch_block(self.genesis_block.header.hash, 1, 4, b"B")
            b2 = branch_block(b1.header.hash, 2, 5, b"B")
            b3 = branch_block(b2.header.hash, 3, 6, b"B")
            for block, timestamp in ((b1, 4), (b2, 5), (b3, 6)):
                state.add_header(block.header)
                state.archive_block_body(block)

            self.assertEqual(state.headers.chain.best_hash, b3.header.hash)
            self.assertEqual(state.reorganize_best(), (3, b3.header.hash))
            self.assertEqual(state.utxos.tip(), (3, b3.header.hash))
            state.utxos.verify_integrity()
            self.assertFalse(state.recovery_journal.pending())
            expected_utxos = state.utxos.count()
        finally:
            state.close()

        reopened = self.coordinated_state()
        try:
            self.assertEqual(reopened.utxos.tip(), (3, b3.header.hash))
            self.assertEqual(reopened.headers.chain.best_hash, b3.header.hash)
            self.assertEqual(reopened.utxos.count(), expected_utxos)
            reopened.utxos.verify_integrity()
            reopened._verify_persistent_tip()
            self.assertFalse(reopened.recovery_journal.pending())
        finally:
            reopened.close()

    def test_coordinated_multi_block_reorg_failure_rolls_back_entire_branch_switch(self):
        state = self.coordinated_state()
        try:
            state.connect_best_block(self.genesis_block, 0)

            def branch_block(parent_hash, height, timestamp, branch_tag):
                tx = Transaction(
                    1,
                    (TxInput(
                        OutPoint(ZERO_TXID, COINBASE_INDEX),
                        script_sig=branch_tag + bytes([height + 1]),
                    ),),
                    (TxOutput(block_subsidy(height), b"miner-" + branch_tag),),
                )
                header = mine_header(parent_hash, merkle_root([tx.txid]), timestamp)
                return Block(header, (tx,))

            a1 = branch_block(self.genesis_block.header.hash, 1, 2, b"A")
            a2 = branch_block(a1.header.hash, 2, 3, b"A")
            for block, timestamp in ((a1, 2), (a2, 3)):
                state.add_header(block.header)
                state.archive_block_body(block)
            state.reorganize_best()
            original_tip = state.utxos.tip()
            original_count = state.utxos.count()

            b1 = branch_block(self.genesis_block.header.hash, 1, 4, b"B")
            b2 = branch_block(b1.header.hash, 2, 5, b"B")
            b3 = branch_block(b2.header.hash, 3, 6, b"B")
            for block, timestamp in ((b1, 4), (b2, 5), (b3, 6)):
                state.add_header(block.header)
                state.archive_block_body(block)

            original_reorganize = state.utxos._reorganize_unchecked

            def fail_after_full_utxo_switch(disconnect_hashes, connect_blocks, **kwargs):
                result = original_reorganize(disconnect_hashes, connect_blocks, **kwargs)
                raise RuntimeError("injected failure after replacement branch writes")

            # The coordinator's validated reorg path deliberately bypasses the
            # public offline-only reorganize() guard and reaches this internal
            # mutation primitive. Inject the fault at the actual write boundary.
            state.utxos._reorganize_unchecked = fail_after_full_utxo_switch
            with self.assertRaisesRegex(RuntimeError, "after replacement branch writes"):
                state.reorganize_best()
            state.utxos._reorganize_unchecked = original_reorganize

            self.assertEqual(state.utxos.tip(), original_tip)
            self.assertEqual(state.utxos.count(), original_count)
            self.assertFalse(state.recovery_journal.pending())
            state.utxos.verify_integrity()
            state._verify_persistent_tip()

            # The same greater-work branch can be applied cleanly after rollback.
            self.assertEqual(state.reorganize_best(), (3, b3.header.hash))
            self.assertEqual(state.utxos.tip(), (3, b3.header.hash))
            self.assertFalse(state.recovery_journal.pending())
        finally:
            state.close()

    def test_coordinated_reorganization_rolls_back_utxo_and_journal_on_fault(self):
        state = self.coordinated_state()
        try:
            state.connect_best_block(self.genesis_block, 0)
            candidate = make_block(self.genesis_block.header.hash, 1, 2)
            state.add_header(candidate.header)
            state.archive_block_body(candidate)
            original_reconcile = state.recovery_journal.reconcile

            def fail_after_reorg(observed_tip):
                original_reconcile(observed_tip)
                raise RuntimeError("fault after coordinated reorg")

            state.recovery_journal.reconcile = fail_after_reorg
            with self.assertRaisesRegex(RuntimeError, "fault after coordinated reorg"):
                state.reorganize_best()
            state.recovery_journal.reconcile = original_reconcile
            self.assertEqual(
                state.utxos.tip(),
                (0, self.genesis_block.header.hash),
            )
            self.assertFalse(state.recovery_journal.pending())
            self.assertEqual(state.headers.chain.best_hash, candidate.header.hash)
        finally:
            state.close()

    def test_coordinated_block_failure_rolls_back_body_utxo_and_journal_together(self):
        state = self.coordinated_state()
        try:
            original_reconcile = state.recovery_journal.reconcile

            def fail_after_utxo_write(observed_tip):
                original_reconcile(observed_tip)
                raise RuntimeError("fault after UTXO write")

            state.recovery_journal.reconcile = fail_after_utxo_write
            with self.assertRaisesRegex(RuntimeError, "fault after UTXO write"):
                state.connect_best_block(self.genesis_block, 0)
            state.recovery_journal.reconcile = original_reconcile
            self.assertIsNone(state.utxos.tip())
            self.assertIsNone(
                state.utxos.load_block_body(self.genesis_block.header.hash)
            )
            self.assertFalse(state.recovery_journal.pending())
        finally:
            state.close()

    def test_rejects_shared_header_and_utxo_database_path(self):
        shared = self.root / "shared.sqlite"
        with self.assertRaisesRegex(ValueError, "sharing a SQLite file"):
            PersistentNodeState(
                shared,
                shared,
                POW_LIMIT,
                self.genesis_block.header,
                _allow_legacy_standalone=True,
            )
        self.assertFalse(shared.exists())

    def test_rejects_recovery_journal_alias_of_utxo_database(self):
        shared = self.root / "utxos.sqlite"
        with self.assertRaisesRegex(ValueError, "recovery journal databases"):
            PersistentNodeState(
                self.root / "headers.sqlite",
                shared,
                POW_LIMIT,
                self.genesis_block.header,
                recovery_journal_path=shared,
                _allow_legacy_standalone=True,
            )
        self.assertFalse(shared.exists())

    def test_rejects_path_aliases_through_relative_components(self):
        headers = self.root / "headers.sqlite"
        alias = self.root / "nested" / ".." / "headers.sqlite"
        with self.assertRaisesRegex(ValueError, "header and UTXO databases"):
            PersistentNodeState(
                headers,
                alias,
                POW_LIMIT,
                self.genesis_block.header,
                _allow_legacy_standalone=True,
            )
        self.assertFalse(headers.exists())

    def test_rejects_hard_link_aliases_of_existing_database_files(self):
        original = self.root / "original.sqlite"
        alias = self.root / "hard-link.sqlite"
        original.write_bytes(b"existing database placeholder")
        try:
            alias.hardlink_to(original)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"hard links are unsupported on this platform: {exc}")
        with self.assertRaisesRegex(ValueError, "header and UTXO databases"):
            PersistentNodeState(
                original,
                alias,
                POW_LIMIT,
                self.genesis_block.header,
                _allow_legacy_standalone=True,
            )
        self.assertEqual(original.read_bytes(), b"existing database placeholder")

    def test_connects_and_recovers_matching_persistent_tip(self):
        state = self.state()
        self.assertEqual(state.connect_best_block(self.genesis_block, 0), 0)
        point = OutPoint(self.genesis_block.transactions[0].txid, 0)
        self.assertEqual(state.utxos.get(point), TxOutput(block_subsidy(0), b"miner"))

        reopened = self.state()
        self.assertEqual(reopened.utxos.tip(), (0, self.genesis_block.header.hash))
        self.assertEqual(reopened.headers.chain.node(self.genesis_block.header.hash).height, 0)

    def test_connect_best_block_archives_body_automatically(self):
        state = self.state()
        self.assertEqual(state.connect_best_block(self.genesis_block, 0), 0)
        reopened = UTXOStore(self.root / "utxos.sqlite", _allow_standalone=True)
        self.assertEqual(
            reopened.load_block_body(self.genesis_block.header.hash),
            self.genesis_block,
        )

    def test_archive_detects_merkle_corruption_after_storage(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute(
                "UPDATE block_bodies SET raw_block=? WHERE block_hash=?",
                (self.genesis_block.serialize()[:-1] + bytes([self.genesis_block.serialize()[-1] ^ 1]),
                 self.genesis_block.header.hash),
            )
        with self.assertRaisesRegex(RuntimeError, "merkle root is corrupt"):
            state.utxos.load_block_body(self.genesis_block.header.hash)

    def test_recovers_when_persisted_headers_are_ahead_of_utxo_tip(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)

        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(candidate.header)

        # Simulate a crash after the header DB commit but before body/UTXO commit.
        reopened = self.state()
        self.assertEqual(
            reopened.utxos.tip(),
            (0, self.genesis_block.header.hash),
        )
        self.assertEqual(
            reopened.headers.chain.best_hash,
            candidate.header.hash,
        )

        # Recovery is explicit: supply the body, then let normal validation/reorg run.
        reopened.archive_block_body(candidate)
        self.assertEqual(
            reopened.reorganize_best(),
            (1, candidate.header.hash),
        )
        self.assertEqual(
            reopened.utxos.tip(),
            (1, candidate.header.hash),
        )

    def test_recovery_journal_discards_intent_when_utxo_commit_never_happened(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(candidate.header)
        old_tip = state.utxos.tip()
        new_tip = (1, candidate.header.hash)
        state.recovery_journal.prepare(old_tip, new_tip)

        reopened = self.state()
        self.assertEqual(reopened.utxos.tip(), old_tip)
        self.assertFalse(reopened.recovery_journal.pending())
        reopened.archive_block_body(candidate)
        self.assertEqual(reopened.reorganize_best(), new_tip)

    def test_recovery_journal_recognizes_utxo_commit_before_restart(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(candidate.header)
        old_tip = state.utxos.tip()
        new_tip = (1, candidate.header.hash)
        state.recovery_journal.prepare(old_tip, new_tip)

        # Simulate process death after the UTXO transaction committed but before
        # the journal intent could be cleared.
        state.utxos.store_block_body(candidate)
        state.utxos.connect_validated_block(candidate, 1, state.headers.chain)
        reopened = self.state()
        self.assertEqual(reopened.utxos.tip(), new_tip)
        self.assertFalse(reopened.recovery_journal.pending())

    def test_recovery_journal_fails_closed_on_unexpected_utxo_tip(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        first = make_block(self.genesis_block.header.hash, 1, 2)
        second = make_block(first.header.hash, 2, 3)
        state.add_header(first.header)
        state.add_header(second.header)
        state.recovery_journal.prepare(
            state.utxos.tip(), (1, first.header.hash)
        )
        state.utxos.store_block_body(first)
        state.utxos.connect_validated_block(first, 1, state.headers.chain)
        state.utxos.store_block_body(second)
        state.utxos.connect_validated_block(second, 2, state.headers.chain)

        with self.assertRaisesRegex(
            RuntimeError, "neither endpoint of pending recovery intent"
        ):
            self.state()

    def test_reorganizes_to_archived_best_branch_after_reopen(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)

        first = make_block(self.genesis_block.header.hash, 1, 2)
        second = make_block(first.header.hash, 2, 3)
        state.add_header(first.header)
        state.add_header(second.header)
        state.archive_block_body(first)
        state.archive_block_body(second)

        reopened = self.state()
        self.assertEqual(reopened.reorganize_best(), (2, second.header.hash))
        self.assertEqual(reopened.utxos.tip(), (2, second.header.hash))
        self.assertEqual(reopened.utxos.load_block_body(first.header.hash), first)
        self.assertEqual(reopened.utxos.load_block_body(second.header.hash), second)

    def test_split_store_competing_branch_reorg_survives_restart(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)

        def branch_block(parent_hash, height, timestamp, branch_tag):
            tx = Transaction(
                1,
                (TxInput(
                    OutPoint(ZERO_TXID, COINBASE_INDEX),
                    script_sig=branch_tag + bytes([height + 1]),
                ),),
                (TxOutput(block_subsidy(height), b"miner-" + branch_tag),),
            )
            header = mine_header(parent_hash, merkle_root([tx.txid]), timestamp)
            return Block(header, (tx,))

        # Activate branch A first, then persist a longer competing branch B.
        a1 = branch_block(self.genesis_block.header.hash, 1, 2, b"A")
        a2 = branch_block(a1.header.hash, 2, 3, b"A")
        for block, timestamp in ((a1, 2), (a2, 3)):
            state.add_header(block.header)
            state.archive_block_body(block)
        self.assertEqual(state.reorganize_best(), (2, a2.header.hash))

        b1 = branch_block(self.genesis_block.header.hash, 1, 4, b"B")
        b2 = branch_block(b1.header.hash, 2, 5, b"B")
        b3 = branch_block(b2.header.hash, 3, 6, b"B")
        for block, timestamp in ((b1, 4), (b2, 5), (b3, 6)):
            state.add_header(block.header)
            state.archive_block_body(block)

        # Simulate shutdown before switching the UTXO state to branch B.
        reopened = self.state()
        self.assertEqual(reopened.headers.chain.best_hash, b3.header.hash)
        self.assertEqual(reopened.utxos.tip(), (2, a2.header.hash))
        self.assertEqual(reopened.reorganize_best(), (3, b3.header.hash))
        self.assertEqual(reopened.utxos.tip(), (3, b3.header.hash))
        self.assertEqual(reopened.utxos.count(), 4)
        reopened.utxos.verify_integrity()
        reopened._verify_persistent_tip()
        self.assertFalse(reopened.recovery_journal.pending())

    def test_reorganization_revalidates_archived_candidate_body(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)

        bad_coinbase = Transaction(
            1,
            (TxInput(OutPoint(ZERO_HASH, 0xFFFFFFFF), script_sig=b"\\x02\\x01"),),
            (TxOutput(block_subsidy(1) + 1, b"miner"),),
        )
        bad_header = mine_header(
            self.genesis_block.header.hash,
            merkle_root([bad_coinbase.txid]),
            2,
        )
        bad_block = Block(bad_header, (bad_coinbase,))
        state.add_header(bad_header)
        state.archive_block_body(bad_block)

        reopened = self.state()
        with self.assertRaisesRegex(ValueError, "coinbase reward exceeds"):
            reopened.reorganize_best()
        self.assertEqual(
            reopened.utxos.tip(),
            (0, self.genesis_block.header.hash),
        )

    def test_reorganization_fails_closed_on_corrupt_archived_body(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(candidate.header)
        state.archive_block_body(candidate)

        raw = candidate.serialize()
        corrupted = raw[:-1] + bytes([raw[-1] ^ 1])
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute(
                "UPDATE block_bodies SET raw_block=? WHERE block_hash=?",
                (corrupted, candidate.header.hash),
            )

        with self.assertRaisesRegex(RuntimeError, "merkle root is corrupt"):
            self.state()
        self.assertEqual(
            UTXOStore(self.root / "utxos.sqlite", _allow_standalone=True).tip(),
            (0, self.genesis_block.header.hash),
        )

    def test_refuses_to_archive_body_with_merkle_root_mismatch(self):
        state = self.state()
        candidate = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(candidate.header)
        wrong_tx = Transaction(
            1,
            (TxInput(
                OutPoint(ZERO_TXID, COINBASE_INDEX),
                script_sig=bytes([2, 1]),
            ),),
            (TxOutput(block_subsidy(1), b"wrong-body"),),
        )
        mismatched = Block(candidate.header, (wrong_tx,))

        with self.assertRaisesRegex(ValueError, "transactions do not match"):
            state.archive_block_body(mismatched)
        self.assertIsNone(state.utxos.load_block_body(candidate.header.hash))

    def test_refuses_to_archive_body_for_unknown_header(self):
        state = self.state()
        unknown = make_block(ZERO_HASH, 0, 2)
        with self.assertRaisesRegex(ValueError, "unknown header"):
            state.archive_block_body(unknown)

    def test_rejects_invalid_height_before_header_chain_comparison(self):
        state = self.state()
        for invalid_height in (True, -1, "0", 0.5):
            with self.subTest(height=invalid_height):
                with self.assertRaisesRegex(ValueError, "non-negative integer"):
                    state.connect_best_block(self.genesis_block, invalid_height)
        self.assertIsNone(state.utxos.tip())

    def test_refuses_body_not_selected_by_persistent_headers(self):
        state = self.state()
        other = make_block(ZERO_HASH, 0, 2)
        with self.assertRaisesRegex(ValueError, "not selected"):
            state.connect_best_block(other, 0)
        self.assertIsNone(state.utxos.tip())

    def test_startup_fails_closed_when_persisted_body_header_is_corrupt(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute("UPDATE blocks SET header=? WHERE height=0", (b"corrupt",))
        with self.assertRaisesRegex(RuntimeError, "block header does not match"):
            self.state()

    def test_startup_fails_closed_when_active_block_sequence_has_a_gap(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        second = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(second.header)
        state.connect_best_block(second, 1)
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute("DELETE FROM blocks WHERE height=0")
        with self.assertRaisesRegex(RuntimeError, "heights are not contiguous"):
            self.state()

    def test_startup_fails_closed_when_active_parent_link_is_corrupt(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        second = make_block(self.genesis_block.header.hash, 1, 2)
        state.add_header(second.header)
        state.connect_best_block(second, 1)
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute("UPDATE blocks SET prev_hash=? WHERE height=1", (bytes([0x11]) * 32,))
        with self.assertRaisesRegex(RuntimeError, "parent linkage is corrupt"):
            self.state()

    def test_startup_fails_closed_when_utxo_tip_is_not_in_header_dag(self):
        other = make_block(ZERO_HASH, 0, 2)
        UTXOStore(self.root / "utxos.sqlite", _allow_standalone=True).connect_block(other, 0)
        with self.assertRaisesRegex(RuntimeError, "absent or inconsistent"):
            self.state()


    def test_startup_fails_closed_when_active_transaction_record_is_corrupt(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute(
                "UPDATE block_transactions SET raw_transaction=? WHERE height=0 AND position=0",
                (b"corrupt",),
            )
        with self.assertRaisesRegex(RuntimeError, "stored active transaction is malformed"):
            self.state()

    def test_archived_body_corruption_is_detected_when_body_is_loaded(self):
        state = self.state()
        state.connect_best_block(self.genesis_block, 0)
        raw = self.genesis_block.serialize()
        with managed_sqlite(sqlite3.connect(self.root / "utxos.sqlite")) as db:
            db.execute(
                "UPDATE block_bodies SET raw_block=? WHERE block_hash=?",
                (raw[:-1] + bytes([raw[-1] ^ 1]), self.genesis_block.header.hash),
            )
        with self.assertRaisesRegex(RuntimeError, "archived block body merkle root is corrupt"):
            self.state()


    def test_locked_lifecycle_excludes_second_owner_and_releases_on_close(self):
        data_dir = self.root / "locked-node"
        database = data_dir / "node.sqlite"
        state = PersistentNodeState.open_locked(
            data_dir,
            database,
            POW_LIMIT,
            self.genesis_block.header,
            adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
        )
        self.assertTrue(state.coordinated)
        self.assertTrue(state._data_directory_lock.is_held)
        with self.assertRaisesRegex(RuntimeError, "another BLACKROOT node"):
            PersistentNodeState.open_locked(
                data_dir,
                database,
                POW_LIMIT,
                self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        state.close()
        state.close()  # idempotent release
        self.assertIsNone(state._data_directory_lock)

        reopened = PersistentNodeState.open_locked(
            data_dir,
            database,
            POW_LIMIT,
            self.genesis_block.header,
            adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
        )
        try:
            self.assertTrue(reopened._data_directory_lock.is_held)
            self.assertIsNone(reopened.utxos.tip())
        finally:
            reopened.close()

    def test_locked_lifecycle_rejects_database_symlink(self):
        data_dir = self.root / "locked-node"
        data_dir.mkdir(mode=0o700)
        target = self.root / "outside.sqlite"
        target.write_bytes(b"must remain untouched")
        database = data_dir / "node.sqlite"
        try:
            database.symlink_to(target)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"symbolic links are unsupported: {exc}")
        with self.assertRaisesRegex(RuntimeError, "regular non-symlink file"):
            PersistentNodeState.open_locked(
                data_dir, database, POW_LIMIT, self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        self.assertEqual(target.read_bytes(), b"must remain untouched")

    def test_locked_lifecycle_rejects_wal_sidecar_symlink(self):
        data_dir = self.root / "locked-node"
        data_dir.mkdir(mode=0o700)
        target = self.root / "outside-wal"
        target.write_bytes(b"must remain untouched")
        database = data_dir / "node.sqlite"
        wal = Path(str(database) + "-wal")
        try:
            wal.symlink_to(target)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"symbolic links are unsupported: {exc}")
        with self.assertRaisesRegex(RuntimeError, "regular non-symlink file"):
            PersistentNodeState.open_locked(
                data_dir, database, POW_LIMIT, self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        self.assertEqual(target.read_bytes(), b"must remain untouched")

    def test_locked_lifecycle_rejects_symlinked_data_directory(self):
        real_dir = self.root / "real-node"
        real_dir.mkdir(mode=0o700)
        alias = self.root / "node-alias"
        try:
            alias.symlink_to(real_dir, target_is_directory=True)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"directory symbolic links are unsupported: {exc}")
        with self.assertRaisesRegex(RuntimeError, "real directory"):
            PersistentNodeState.open_locked(
                alias, alias / "node.sqlite", POW_LIMIT, self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        self.assertEqual(list(real_dir.iterdir()), [])

    def test_locked_lifecycle_rejects_database_hard_link(self):
        data_dir = self.root / "locked-node"
        data_dir.mkdir(mode=0o700)
        target = self.root / "outside.sqlite"
        target.write_bytes(b"must remain untouched")
        database = data_dir / "node.sqlite"
        try:
            database.hardlink_to(target)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"hard links are unsupported: {exc}")
        with self.assertRaisesRegex(RuntimeError, "hard-link aliases"):
            PersistentNodeState.open_locked(
                data_dir, database, POW_LIMIT, self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        self.assertEqual(target.read_bytes(), b"must remain untouched")

    def test_locked_lifecycle_rejects_wal_hard_link(self):
        data_dir = self.root / "locked-node"
        data_dir.mkdir(mode=0o700)
        target = self.root / "outside-wal"
        target.write_bytes(b"must remain untouched")
        database = data_dir / "node.sqlite"
        wal = Path(str(database) + "-wal")
        try:
            wal.hardlink_to(target)
        except (NotImplementedError, OSError) as exc:
            self.skipTest(f"hard links are unsupported: {exc}")
        with self.assertRaisesRegex(RuntimeError, "hard-link aliases"):
            PersistentNodeState.open_locked(
                data_dir, database, POW_LIMIT, self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        self.assertEqual(target.read_bytes(), b"must remain untouched")

    def test_locked_lifecycle_rejects_database_outside_locked_directory(self):
        data_dir = self.root / "locked-node"
        outside = self.root / "outside.sqlite"
        with self.assertRaisesRegex(ValueError, "directly inside the data directory"):
            PersistentNodeState.open_locked(
                data_dir,
                outside,
                POW_LIMIT,
                self.genesis_block.header,
                adjusted_time_provider=lambda: 1_000_000,
                identity_binding=self.database_identity_binding(),
            )
        self.assertFalse(data_dir.exists())
        self.assertFalse(outside.exists())



if __name__ == "__main__":
    unittest.main()
