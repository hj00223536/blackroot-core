import hashlib
import json
import multiprocessing
import os
import src.blackroot_storage_migration as migration_module
import sqlite3
import tempfile
from contextlib import contextmanager
import unittest
from unittest.mock import patch
from pathlib import Path

@contextmanager
def _managed_sqlite(path):
    connection = sqlite3.connect(path)
    try:
        yield connection
        connection.commit()
    except BaseException:
        if connection.in_transaction:
            connection.rollback()
        raise
    finally:
        connection.close()

from src.blackroot_chain import BlockHeader, ZERO_HASH
from src.blackroot_blocks import Block, COINBASE_INDEX, ZERO_TXID
from src.blackroot_transactions import OutPoint, Transaction, TxInput, TxOutput, merkle_root
from src.blackroot_consensus import block_subsidy, block_work, check_proof_of_work, decode_compact_target
from src.blackroot_node_state import PersistentNodeState
from src.blackroot_database_identity import DatabaseIdentityBinding
from src.blackroot_utxo_db import UTXOStore

from src.blackroot_storage_migration import (
    create_consistent_sqlite_snapshot,
    inspect_legacy_node_databases,
    import_snapshot_set_to_coordinated_database,
    inspect_staged_import_artifact,
    plan_coordinated_schema_merge,
    snapshot_legacy_node_databases,
    validate_coordinated_staging_database,
)


def _identity_binding(genesis, pow_limit):
    return DatabaseIdentityBinding(
        schema_version=UTXOStore.SCHEMA_VERSION,
        network_id=bytes.fromhex("42" * 32),
        message_magic=bytes.fromhex("a1b2c3d4"),
        protocol_version=2,
        genesis_hash=genesis.hash,
        pow_limit=pow_limit,
    )


def _default_identity_binding():
    genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
    pow_limit = decode_compact_target(0x207fffff)
    return _identity_binding(genesis, pow_limit)


def _open_locked_state(database, pow_limit, genesis):
    database = Path(database)
    database.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    database.parent.chmod(0o700)
    return PersistentNodeState.open_coordinated(
        database, pow_limit, genesis,
        data_dir=database.parent,
        identity_binding=_identity_binding(genesis, pow_limit),
        adjusted_time_provider=lambda: 1_000_000,
    )


def _crash_import_after_copy(header, utxo, journal, destination):
    original_hash = migration_module._sha256_file
    calls = 0

    def crash_on_first_post_copy_hash(path):
        nonlocal calls
        calls += 1
        if calls == 4:  # Three initial fingerprints, then the post-copy pass.
            os._exit(73)
        return original_hash(path)

    with patch.object(migration_module, "_sha256_file", crash_on_first_post_copy_hash):
        import_snapshot_set_to_coordinated_database(
            header, utxo, journal, destination, batch_size=2,
            identity_binding=_default_identity_binding(),
        )


class LegacyStoragePreflightTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.header = self.root / "headers.sqlite"
        self.utxo = self.root / "utxo.sqlite"
        self.journal = self.root / "journal.sqlite"
        self._make_sources()

    def _make_sources(self):
        with _managed_sqlite(self.header) as db:
            db.execute("CREATE TABLE header_metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO header_metadata VALUES('schema_version', '1')")
            pow_limit = decode_compact_target(0x207fffff)
            db.execute("INSERT INTO header_metadata VALUES('pow_limit', ?)", (str(pow_limit),))
            genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
            db.execute("INSERT INTO header_metadata VALUES('genesis_hash', ?)",
                       (genesis.hash.hex(),))
            db.execute("""CREATE TABLE headers(
                block_hash BLOB PRIMARY KEY, height INTEGER, version INTEGER,
                prev_hash BLOB, merkle_root BLOB, timestamp INTEGER, bits INTEGER,
                nonce INTEGER, chainwork TEXT)""")
            db.execute(
                "INSERT INTO headers VALUES(?, 0, ?, ?, ?, ?, ?, ?, ?)",
                (genesis.hash, genesis.version, genesis.prev_hash,
                 genesis.merkle_root, genesis.timestamp, genesis.bits, genesis.nonce,
                 str(block_work(pow_limit))),
            )

        with _managed_sqlite(self.utxo) as db:
            db.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO metadata VALUES('schema_version', '2')")
            db.execute("""CREATE TABLE blocks(
                height INTEGER PRIMARY KEY, block_hash BLOB, prev_hash BLOB,
                header BLOB, tx_count INTEGER, total_fees INTEGER)""")
            for table in (
                "utxos", "block_bodies", "block_undo_spent", "block_undo_created",
            ):
                db.execute(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY)')
            db.execute(
                "CREATE TABLE block_transactions (id INTEGER PRIMARY KEY, "
                "height INTEGER REFERENCES blocks(height) ON DELETE CASCADE)"
            )

        with _managed_sqlite(self.journal) as db:
            db.execute("""
                CREATE TABLE recovery_intent (
                    singleton INTEGER PRIMARY KEY,
                    old_height INTEGER, old_hash BLOB,
                    new_height INTEGER, new_hash BLOB
                )
            """)

    def test_preflight_reports_clean_sources_without_modifying_them(self):
        before = {p: p.read_bytes() for p in (self.header, self.utxo, self.journal)}
        result = inspect_legacy_node_databases(self.header, self.utxo, self.journal)
        self.assertEqual(result["status"], "preflight_passed")
        self.assertFalse(result["migration_performed"])
        self.assertFalse(result["source_files_modified"])
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_preflight_exposes_schema_ddl_columns_and_foreign_keys(self):
        report = inspect_legacy_node_databases(self.header, self.utxo, self.journal)
        inventory = report["databases"]["utxo"]["schema_inventory"]
        self.assertIn("block_transactions", inventory["tables"])
        columns = inventory["tables"]["block_transactions"]["columns"]
        self.assertEqual([column["name"] for column in columns],
                         ["id", "height"])
        foreign_keys = inventory["tables"]["block_transactions"]["foreign_keys"]
        self.assertEqual(len(foreign_keys), 1)
        self.assertEqual(foreign_keys[0]["referenced_table"], "blocks")
        self.assertEqual(foreign_keys[0]["from_column"], "height")
        self.assertEqual(foreign_keys[0]["on_delete"], "CASCADE")
        self.assertTrue(any(
            item["type"] == "table" and item["name"] == "blocks"
            for item in inventory["objects"]
        ))

    def test_schema_merge_plan_orders_fk_parents_before_children_without_writes(self):
        before = {p: p.read_bytes() for p in (self.header, self.utxo, self.journal)}
        plan = plan_coordinated_schema_merge(self.header, self.utxo, self.journal)
        self.assertEqual(plan["status"], "schema_merge_plan_ready")
        self.assertFalse(plan["migration_performed"])
        self.assertFalse(plan["source_files_modified"])
        self.assertLess(
            plan["table_order"].index("blocks"),
            plan["table_order"].index("block_transactions"),
        )
        self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_schema_merge_plan_rejects_virtual_tables(self):
        with _managed_sqlite(self.journal) as db:
            try:
                db.execute("CREATE VIRTUAL TABLE unsupported_search USING fts5(content)")
            except sqlite3.OperationalError as exc:
                self.skipTest(f"SQLite FTS5 module unavailable: {exc}")
        with self.assertRaisesRegex(RuntimeError, "virtual table"):
            plan_coordinated_schema_merge(self.header, self.utxo, self.journal)

    def test_schema_merge_plan_rejects_global_index_name_collisions(self):
        with _managed_sqlite(self.header) as db:
            db.execute("CREATE INDEX shared_name ON headers(height)")
        with _managed_sqlite(self.journal) as db:
            db.execute("CREATE INDEX shared_name ON recovery_intent(singleton)")
        with self.assertRaisesRegex(RuntimeError, "schema object name collision"):
            plan_coordinated_schema_merge(self.header, self.utxo, self.journal)

    def test_rejects_aliases_before_opening_databases(self):
        with self.assertRaisesRegex(ValueError, "same file"):
            inspect_legacy_node_databases(self.header, self.utxo, self.header)

    def test_rejects_unresolved_recovery_intent(self):
        with _managed_sqlite(self.journal) as db:
            db.execute(
                "INSERT INTO recovery_intent VALUES(1, NULL, NULL, 0, ?)",
                (bytes(32),),
            )
        with self.assertRaisesRegex(RuntimeError, "unresolved intent"):
            inspect_legacy_node_databases(self.header, self.utxo, self.journal)

    def test_accepts_complete_utxo_schema_v5(self):
        with _managed_sqlite(self.utxo) as db:
            db.execute("UPDATE metadata SET value='5' WHERE key='schema_version'")
            db.execute("ALTER TABLE blocks ADD COLUMN subsidy_issued INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE block_transactions ADD COLUMN position INTEGER NOT NULL DEFAULT 0")
            db.execute("ALTER TABLE block_transactions ADD COLUMN txid BLOB")
            db.execute("ALTER TABLE block_transactions ADD COLUMN raw_transaction BLOB")
            db.execute(
                "INSERT INTO metadata(key, value) VALUES('bootstrap_issued_sats', '0')"
            )
        report = inspect_legacy_node_databases(self.header, self.utxo, self.journal)
        self.assertEqual(report["databases"]["utxo"]["schema_version"], "5")

    def test_rejects_incomplete_utxo_schema_v5(self):
        with _managed_sqlite(self.utxo) as db:
            db.execute("UPDATE metadata SET value='5' WHERE key='schema_version'")
            db.execute(
                "INSERT INTO metadata(key, value) VALUES('bootstrap_issued_sats', '0')"
            )
        with self.assertRaisesRegex(RuntimeError, "per-block issuance ledger"):
            inspect_legacy_node_databases(self.header, self.utxo, self.journal)

    def test_rejects_unknown_utxo_schema(self):
        with _managed_sqlite(self.utxo) as db:
            db.execute("UPDATE metadata SET value='99' WHERE key='schema_version'")
        with self.assertRaisesRegex(RuntimeError, "unsupported UTXO schema"):
            inspect_legacy_node_databases(self.header, self.utxo, self.journal)

    def test_rejects_missing_source_file(self):
        self.journal.unlink()
        with self.assertRaises(FileNotFoundError):
            inspect_legacy_node_databases(self.header, self.utxo, self.journal)



class SQLiteSnapshotTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.header = self.root / "headers.sqlite"
        self.utxo = self.root / "utxo.sqlite"
        self.journal = self.root / "journal.sqlite"
        self._make_sources()

    def _make_sources(self):
        with _managed_sqlite(self.header) as db:
            db.execute("CREATE TABLE header_metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO header_metadata VALUES('schema_version', '1')")
            pow_limit = decode_compact_target(0x207fffff)
            db.execute("INSERT INTO header_metadata VALUES('pow_limit', ?)", (str(pow_limit),))
            genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
            db.execute("INSERT INTO header_metadata VALUES('genesis_hash', ?)",
                       (genesis.hash.hex(),))
            db.execute("""CREATE TABLE headers(
                block_hash BLOB PRIMARY KEY, height INTEGER, version INTEGER,
                prev_hash BLOB, merkle_root BLOB, timestamp INTEGER, bits INTEGER,
                nonce INTEGER, chainwork TEXT)""")
            db.execute(
                "INSERT INTO headers VALUES(?, 0, ?, ?, ?, ?, ?, ?, ?)",
                (genesis.hash, genesis.version, genesis.prev_hash,
                 genesis.merkle_root, genesis.timestamp, genesis.bits, genesis.nonce,
                 str(block_work(pow_limit))),
            )
        with _managed_sqlite(self.utxo) as db:
            db.execute("CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("INSERT INTO metadata VALUES('schema_version', '2')")
            db.execute("""CREATE TABLE blocks(
                height INTEGER PRIMARY KEY, block_hash BLOB, prev_hash BLOB,
                header BLOB, tx_count INTEGER, total_fees INTEGER)""")
            for table in ("utxos", "block_bodies", "block_undo_spent",
                          "block_undo_created"):
                db.execute(f'CREATE TABLE "{table}" (id INTEGER PRIMARY KEY)')
            db.execute(
                "CREATE TABLE block_transactions (id INTEGER PRIMARY KEY, "
                "height INTEGER REFERENCES blocks(height) ON DELETE CASCADE)"
            )
        with _managed_sqlite(self.journal) as db:
            db.execute("""CREATE TABLE recovery_intent (
                singleton INTEGER PRIMARY KEY, old_height INTEGER, old_hash BLOB,
                new_height INTEGER, new_hash BLOB)""")

    def test_staging_artifact_inspection_classifies_missing_and_non_sqlite_files(self):
        missing = inspect_staged_import_artifact(self.root / "missing.sqlite")
        self.assertEqual(missing["status"], "missing")
        not_sqlite = self.root / "not-sqlite.sqlite"
        not_sqlite.write_bytes(b"not a database")
        result = inspect_staged_import_artifact(not_sqlite)
        self.assertEqual(result["status"], "not_readable_sqlite")
        self.assertEqual(not_sqlite.read_bytes(), b"not a database")

    def test_staging_artifact_inspection_identifies_interrupted_import_without_mutation(self):
        database = self.root / "partial-import.sqlite"
        with _managed_sqlite(database) as db:
            db.execute("CREATE TABLE copied_rows(value INTEGER)")
            db.execute("INSERT INTO copied_rows VALUES(1)")
        before = database.read_bytes()
        result = inspect_staged_import_artifact(database)
        self.assertEqual(result["status"], "incomplete_import_no_manifest")
        self.assertEqual(result["integrity_result"], "ok")
        self.assertEqual(database.read_bytes(), before)


    def test_individual_snapshot_captures_wal_without_mutating_source(self):
        source = self.root / "wal.sqlite"
        destination = self.root / "wal-snapshot.sqlite"
        writer = sqlite3.connect(source)
        writer.execute("PRAGMA journal_mode=WAL")
        writer.execute("CREATE TABLE records(value TEXT)")
        writer.commit()
        writer.execute("INSERT INTO records VALUES('wal-committed')")
        writer.commit()
        before = source.read_bytes()
        report = create_consistent_sqlite_snapshot(source, destination)
        self.assertEqual(report["status"], "snapshot_created")
        # Snapshot targets are reserved and opened while holding the same
        # private-directory lock used by node storage writers.
        lock_path = self.root / ".blackroot-node.lock"
        self.assertTrue(lock_path.is_file())
        self.assertEqual(lock_path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(
            report["snapshot_sha256"],
            hashlib.sha256(destination.read_bytes()).hexdigest(),
        )
        self.assertEqual(len(report["snapshot_sha256"]), 64)
        self.assertEqual(source.read_bytes(), before)
        with _managed_sqlite(destination) as db:
            self.assertEqual(db.execute("SELECT value FROM records").fetchone()[0],
                             "wal-committed")
        writer.close()

    def test_snapshot_rejects_group_or_world_accessible_destination_directory(self):
        source = self.root / "source-insecure-parent.sqlite"
        with _managed_sqlite(source) as db:
            db.execute("CREATE TABLE records(value INTEGER)")
        insecure_parent = self.root / "insecure-snapshot-parent"
        insecure_parent.mkdir(mode=0o755)
        insecure_parent.chmod(0o755)
        destination = insecure_parent / "snapshot.sqlite"
        with self.assertRaisesRegex(RuntimeError, "permissions must exclude group and other"):
            create_consistent_sqlite_snapshot(source, destination)
        self.assertFalse(destination.exists())
        self.assertFalse((insecure_parent / ".blackroot-node.lock").exists())

    def test_snapshot_refuses_overwrite_and_preserves_existing_file(self):
        source = self.root / "source.sqlite"
        destination = self.root / "existing.sqlite"
        with _managed_sqlite(source) as db:
            db.execute("CREATE TABLE t(value)")
        destination.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            create_consistent_sqlite_snapshot(source, destination)
        self.assertEqual(destination.read_bytes(), b"keep")

    def test_individual_snapshot_rejects_symlink_source_without_creating_output(self):
        source_link = self.root / "individual-source-link.sqlite"
        destination = self.root / "must-not-create-from-symlink.sqlite"
        try:
            source_link.symlink_to(self.header)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

        with self.assertRaisesRegex(ValueError, "regular non-symlink file"):
            create_consistent_sqlite_snapshot(source_link, destination)
        self.assertFalse(destination.exists())
        self.assertFalse((self.root / ".blackroot-node.lock").exists())

    def test_legacy_inspection_rejects_symlink_source_path(self):
        header_link = self.root / "inspect-header-link.sqlite"
        try:
            header_link.symlink_to(self.header)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

        with self.assertRaisesRegex(ValueError, "regular non-symlink file"):
            inspect_legacy_node_databases(
                header_link, self.utxo, self.journal
            )

    def test_snapshot_rejects_symlinked_legacy_source_before_creating_outputs(self):
        out = self.root / "symlink-source-snapshots"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        header_link = self.root / "headers-link.sqlite"
        try:
            header_link.symlink_to(self.header)
        except (OSError, NotImplementedError) as exc:
            self.skipTest(f"symlinks unavailable: {exc}")

        with self.assertRaisesRegex(ValueError, "regular non-symlink file"):
            snapshot_legacy_node_databases(
                header_link, self.utxo, self.journal, out
            )
        self.assertEqual(list(out.glob("*.sqlite")), [])
        self.assertFalse((self.root / ".blackroot-node.lock").exists())

    def test_snapshot_refuses_when_source_data_directory_lock_is_held(self):
        out = self.root / "snapshots-while-node-running"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        lock = migration_module.DataDirectoryLock(self.root).acquire()
        try:
            with self.assertRaisesRegex(RuntimeError, "another BLACKROOT node already holds"):
                snapshot_legacy_node_databases(
                    self.header, self.utxo, self.journal, out
                )
        finally:
            lock.release()
        self.assertFalse((out / "blackroot-header-snapshot.sqlite").exists())
        self.assertFalse((out / "blackroot-utxo-snapshot.sqlite").exists())
        self.assertFalse((out / "blackroot-journal-snapshot.sqlite").exists())

    def test_snapshot_rejects_destination_inside_source_data_directory(self):
        with self.assertRaisesRegex(ValueError, "snapshot directory must differ"):
            snapshot_legacy_node_databases(
                self.header, self.utxo, self.journal, self.root
            )
        self.assertFalse((self.root / "blackroot-header-snapshot.sqlite").exists())
        self.assertFalse((self.root / "blackroot-utxo-snapshot.sqlite").exists())
        self.assertFalse((self.root / "blackroot-journal-snapshot.sqlite").exists())


    def test_all_store_snapshots_are_revalidated_and_sources_unchanged(self):
        before = {p: p.read_bytes() for p in (self.header, self.utxo, self.journal)}
        out = self.root / "snapshots"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        report = snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, out
        )
        self.assertEqual(report["status"], "snapshots_validated")
        self.assertFalse(report["migration_performed"])
        self.assertFalse(report["source_files_modified"])
        self.assertTrue(report["source_lock_files_created_or_updated"])
        self.assertEqual(before, {p: p.read_bytes() for p in before})
        self.assertEqual(report["snapshot_preflight"]["status"], "snapshot_set_consistent")
        self.assertEqual(len(list(out.glob("*.sqlite"))), 3)




    def test_staged_import_preserves_rows_and_never_modifies_snapshots(self):
        snapshot_dir = self.root / "snapshots-for-import"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        snapshots = {
            "header": snapshot_dir / "blackroot-header-snapshot.sqlite",
            "utxo": snapshot_dir / "blackroot-utxo-snapshot.sqlite",
            "journal": snapshot_dir / "blackroot-journal-snapshot.sqlite",
        }
        before = {kind: path.read_bytes() for kind, path in snapshots.items()}
        destination = self.root / "coordinated-staging.sqlite"
        result = import_snapshot_set_to_coordinated_database(
            snapshots["header"], snapshots["utxo"], snapshots["journal"],
            destination, batch_size=2,
            identity_binding=_default_identity_binding(),
        )
        self.assertEqual(result["status"], "coordinated_staging_database_created")
        self.assertTrue(result["migration_performed"])
        self.assertFalse(result["production_cutover_performed"])
        self.assertFalse(result["source_files_modified"])
        self.assertEqual(result["integrity_check"], "ok")
        self.assertEqual(result["foreign_key_check"], "ok")
        self.assertEqual(result["completion_manifest"], "complete")
        with _managed_sqlite(destination) as db:
            marker = db.execute(
                "SELECT format_version, status FROM blackroot_import_manifest WHERE singleton=1"
            ).fetchone()
        self.assertEqual(marker, (1, "complete"))
        self.assertEqual(before, {kind: path.read_bytes() for kind, path in snapshots.items()})
        with _managed_sqlite(destination) as db:
            self.assertEqual(
                db.execute("SELECT value FROM header_metadata WHERE key='schema_version'").fetchone()[0],
                "1",
            )
            self.assertEqual(
                db.execute("SELECT value FROM metadata WHERE key='schema_version'").fetchone()[0],
                "2",
            )
            self.assertEqual(
                db.execute("SELECT COUNT(*) FROM block_transactions").fetchone()[0], 0
            )

    def test_process_interruption_before_manifest_is_rejected_by_strict_validation(self):
        snapshot_dir = self.root / "snapshots-for-crash"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        header = snapshot_dir / "blackroot-header-snapshot.sqlite"
        utxo = snapshot_dir / "blackroot-utxo-snapshot.sqlite"
        journal = snapshot_dir / "blackroot-journal-snapshot.sqlite"
        destination = self.root / "interrupted-staging.sqlite"

        process = multiprocessing.get_context("fork").Process(
            target=_crash_import_after_copy,
            args=(str(header), str(utxo), str(journal), str(destination)),
        )
        process.start()
        process.join(15)
        if process.is_alive():
            process.terminate()
            process.join()
            self.fail("crash-test child did not terminate at the injected interruption")
        self.assertEqual(process.exitcode, 73)
        self.assertTrue(destination.is_file())

        with _managed_sqlite(destination) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            marker = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='blackroot_import_manifest'"
            ).fetchone()
        self.assertIsNone(marker)

        genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
        pow_limit = decode_compact_target(0x207fffff)
        with self.assertRaisesRegex(RuntimeError, "no completed import manifest"):
            validate_coordinated_staging_database(destination, pow_limit=pow_limit, genesis=genesis,
                require_import_manifest=True, adjusted_time_provider=lambda: 1_000_000,
                identity_binding=_identity_binding(genesis, pow_limit))

    def test_real_legacy_stores_snapshot_import_and_reopen_with_active_genesis(self):
        pow_limit = decode_compact_target(0x207fffff)
        coinbase = Transaction(
            1,
            (TxInput(OutPoint(ZERO_TXID, COINBASE_INDEX), script_sig=b"\\x01\\x01"),),
            (TxOutput(block_subsidy(0), b"\\x51"),),
        )
        merkle = merkle_root([coinbase.txid])
        genesis = None
        for nonce in range(10000):
            candidate = BlockHeader(1, ZERO_HASH, merkle, 1, 0x207fffff, nonce)
            if check_proof_of_work(candidate.serialize(), candidate.bits, pow_limit):
                genesis = candidate
                break
        self.assertIsNotNone(genesis)
        block = Block(genesis, (coinbase,))

        header_path = self.root / "legacy-header.sqlite"
        utxo_path = self.root / "legacy-utxo.sqlite"
        journal_path = self.root / "legacy-journal.sqlite"
        state = PersistentNodeState(header_path, utxo_path, pow_limit, genesis,
            recovery_journal_path=journal_path, adjusted_time_provider=lambda: 1_000_000,
            _allow_legacy_standalone=True)
        self.assertEqual(state.connect_best_block(block, 0), 0)

        # Build and activate two descendants so the snapshot/import/reopen
        # exercise a multi-block active history, not just the genesis row.
        parent = genesis
        for height in (1, 2):
            next_coinbase = Transaction(
                1,
                (TxInput(
                    OutPoint(ZERO_TXID, COINBASE_INDEX),
                    script_sig=b"\\x01" + bytes([height]),
                ),),
                (TxOutput(block_subsidy(height), b"\\x51"),),
            )
            next_merkle = merkle_root([next_coinbase.txid])
            next_header = None
            for nonce in range(10000):
                candidate = BlockHeader(
                    1, parent.hash, next_merkle, height + 1,
                    0x207fffff, nonce,
                )
                if check_proof_of_work(candidate.serialize(), candidate.bits, pow_limit):
                    next_header = candidate
                    break
            self.assertIsNotNone(next_header)
            state.add_header(next_header)
            self.assertEqual(
                state.headers.chain.get(height).hash,
                next_header.hash,
            )
            next_block = Block(next_header, (next_coinbase,))
            self.assertEqual(state.connect_best_block(next_block, height), 0)
            parent = next_header

        expected_tip = state.utxos.tip()
        self.assertEqual(expected_tip[0], 2)
        state.close()

        snapshots_dir = self.root / "real-store-snapshots"
        snapshots_dir.mkdir(mode=0o700)
        snapshots_dir.chmod(0o700)
        snapshot_clock_calls = []
        snapshot_report = snapshot_legacy_node_databases(
            header_path, utxo_path, journal_path, snapshots_dir,
            adjusted_time_provider=lambda: snapshot_clock_calls.append(1_000_000) or 1_000_000,
        )
        self.assertEqual(snapshot_clock_calls, [1_000_000])
        self.assertEqual(snapshot_report["status"], "snapshots_validated")
        for kind in ("header", "utxo", "journal"):
            snapshot = snapshots_dir / f"blackroot-{kind}-snapshot.sqlite"
            for suffix in ("-wal", "-shm", "-journal"):
                self.assertFalse(
                    Path(str(snapshot) + suffix).exists(),
                    f"snapshot must be self-contained; found {suffix} for {kind}",
                )

        staged = self.root / "real-store-coordinated.sqlite"
        imported = import_snapshot_set_to_coordinated_database(
            snapshots_dir / "blackroot-header-snapshot.sqlite",
            snapshots_dir / "blackroot-utxo-snapshot.sqlite",
            snapshots_dir / "blackroot-journal-snapshot.sqlite",
            staged,
            batch_size=2,
            adjusted_time_provider=lambda: 1_000_000,
            identity_binding=_identity_binding(genesis, pow_limit),
        )
        self.assertEqual(imported["status"], "coordinated_staging_database_created")
        artifact = inspect_staged_import_artifact(staged)
        self.assertEqual(artifact["status"], "complete_import_manifest_present")
        self.assertFalse(artifact["production_validated"])
        reopened = validate_coordinated_staging_database(staged, pow_limit=pow_limit, genesis=genesis,
            require_import_manifest=True, verify_manifest_counts=True, adjusted_time_provider=lambda: 1_000_000,
            identity_binding=_identity_binding(genesis, pow_limit))
        self.assertEqual(reopened["status"], "coordinated_node_reopen_passed")
        self.assertEqual(reopened["utxo_tip"], (expected_tip[0], expected_tip[1].hex()))
        self.assertEqual(reopened["header_height"], 2)
        self.assertEqual(reopened["header_best_hash"], parent.hash.hex())
        self.assertFalse(reopened["production_cutover_performed"])

        # Prove the imported staging database is operational, not merely
        # readable: connect one further valid block, close, and reopen again.
        resumed = _open_locked_state(staged, pow_limit, genesis)
        height = 3
        resumed_coinbase = Transaction(
            1,
            (TxInput(
                OutPoint(ZERO_TXID, COINBASE_INDEX),
                script_sig=b"\\x01" + bytes([height]),
            ),),
            (TxOutput(block_subsidy(height), b"\\x51"),),
        )
        resumed_merkle = merkle_root([resumed_coinbase.txid])
        resumed_header = None
        for nonce in range(10000):
            candidate = BlockHeader(
                1, parent.hash, resumed_merkle, 4, 0x207fffff, nonce
            )
            if check_proof_of_work(candidate.serialize(), candidate.bits, pow_limit):
                resumed_header = candidate
                break
        self.assertIsNotNone(resumed_header)
        resumed.add_header(resumed_header)
        self.assertEqual(
            resumed.connect_best_block(Block(resumed_header, (resumed_coinbase,)), 3),
            0,
        )
        self.assertEqual(resumed.utxos.tip(), (3, resumed_header.hash))
        resumed.close()

        reopened_again = validate_coordinated_staging_database(staged, pow_limit=pow_limit, genesis=genesis,
            require_import_manifest=True, adjusted_time_provider=lambda: 1_000_000,
            identity_binding=_identity_binding(genesis, pow_limit))
        self.assertEqual(reopened_again["status"], "coordinated_node_reopen_passed")
        self.assertEqual(reopened_again["utxo_tip"], (3, resumed_header.hash.hex()))
        self.assertEqual(reopened_again["header_best_hash"], resumed_header.hash.hex())

        # The marker must agree with the actual imported table inventory and
        # row counts at initial acceptance. Later legitimate node writes do not
        # rewrite this historical import receipt.
        with _managed_sqlite(staged) as db:
            raw_counts = db.execute(
                "SELECT row_counts_json FROM blackroot_import_manifest WHERE singleton=1"
            ).fetchone()[0]
            recorded_counts = json.loads(raw_counts)
            first_table = sorted(recorded_counts)[0]
            recorded_counts[first_table] += 1
            db.execute(
                "UPDATE blackroot_import_manifest SET row_counts_json=? WHERE singleton=1",
                (json.dumps(recorded_counts, sort_keys=True, separators=(",", ":")),),
            )
            db.commit()
        with self.assertRaisesRegex(RuntimeError, "row counts do not match"):
            validate_coordinated_staging_database(staged, pow_limit=pow_limit, genesis=genesis,
                require_import_manifest=True, verify_manifest_counts=True, adjusted_time_provider=lambda: 1_000_000,
                identity_binding=_identity_binding(genesis, pow_limit))
        with _managed_sqlite(staged) as db:
            db.execute(
                "UPDATE blackroot_import_manifest SET row_counts_json=? WHERE singleton=1",
                (raw_counts,),
            )
            db.commit()

    def test_strict_staging_validation_rejects_missing_import_completion_manifest(self):
        genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
        pow_limit = decode_compact_target(0x207fffff)
        database = self.root / "node-without-import-marker.sqlite"
        state = _open_locked_state(database, pow_limit, genesis)
        state.close()
        with self.assertRaisesRegex(RuntimeError, "no completed import manifest"):
            validate_coordinated_staging_database(database, pow_limit=pow_limit, genesis=genesis,
                require_import_manifest=True, adjusted_time_provider=lambda: 1_000_000,
                identity_binding=_identity_binding(genesis, pow_limit))

    def test_schema_v2_coordinated_reopen_refuses_without_mutating_staging_database(self):
        genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
        pow_limit = decode_compact_target(0x207fffff)
        database = self.root / "schema-v2-staging.sqlite"
        state = _open_locked_state(database, pow_limit, genesis)
        state.close()

        with _managed_sqlite(database) as db:
            db.execute("UPDATE metadata SET value='2' WHERE key='schema_version'")

        def snapshot():
            with _managed_sqlite(database) as db:
                tables = [
                    row[0] for row in db.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%' ORDER BY name"
                    )
                ]
                return {
                    table: db.execute(
                        'SELECT * FROM "' + table.replace('"', '""') + '"'
                    ).fetchall()
                    for table in tables
                }

        before = snapshot()
        with self.assertRaisesRegex(
            RuntimeError,
            "schema-v2 migration requires a verified reindex from genesis",
        ):
            validate_coordinated_staging_database(database, pow_limit=pow_limit, genesis=genesis, adjusted_time_provider=lambda: 1_000_000,
            identity_binding=_identity_binding(genesis, pow_limit))

        self.assertEqual(snapshot(), before)
        with _managed_sqlite(database) as db:
            self.assertEqual(
                db.execute(
                    "SELECT value FROM metadata WHERE key='schema_version'"
                ).fetchone(),
                ("2",),
            )

    def test_coordinated_staging_validator_reopens_real_node_stores(self):
        genesis = BlockHeader(1, bytes(32), bytes(32), 1, 0x207fffff, 0)
        pow_limit = decode_compact_target(0x207fffff)
        database = self.root / "node-reopen.sqlite"
        state = _open_locked_state(database, pow_limit, genesis)
        state.close()
        report = validate_coordinated_staging_database(database, pow_limit=pow_limit, genesis=genesis, adjusted_time_provider=lambda: 1_000_000,
            identity_binding=_identity_binding(genesis, pow_limit))
        self.assertEqual(report["status"], "coordinated_node_reopen_passed")
        self.assertTrue(report["coordinated"])
        self.assertEqual(report["header_height"], 0)
        self.assertIsNone(report["utxo_tip"])
        self.assertEqual(report["recovery_intents_pending"], 0)
        self.assertFalse(report["production_cutover_performed"])

    def test_staged_import_rejects_source_snapshot_changed_during_copy(self):
        snapshot_dir = self.root / "snapshots-source-change"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        snapshots = (
            snapshot_dir / "blackroot-header-snapshot.sqlite",
            snapshot_dir / "blackroot-utxo-snapshot.sqlite",
            snapshot_dir / "blackroot-journal-snapshot.sqlite",
        )
        before = tuple(path.read_bytes() for path in snapshots)
        destination = self.root / "must-not-survive-source-change.sqlite"
        real_hash = migration_module._sha256_file
        calls = {"count": 0}

        def changed_hash(path):
            calls["count"] += 1
            digest = real_hash(path)
            # First three calls capture the pre-copy fingerprints; the fourth
            # is the post-copy header fingerprint and simulates source drift.
            if calls["count"] == 4:
                return "0" * 64
            return digest

        with patch.object(migration_module, "_sha256_file", side_effect=changed_hash):
            with self.assertRaisesRegex(RuntimeError, "source snapshot changed"):
                import_snapshot_set_to_coordinated_database(
                    *snapshots, destination, batch_size=2,
                    identity_binding=_default_identity_binding(),
                )

        self.assertFalse(destination.exists())
        self.assertEqual(before, tuple(path.read_bytes() for path in snapshots))

    def test_staged_import_cleans_up_when_later_source_open_fails(self):
        snapshot_dir = self.root / "snapshots-open-failure"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        snapshots = [
            snapshot_dir / f"blackroot-{kind}-snapshot.sqlite"
            for kind in ("header", "utxo", "journal")
        ]
        before = [path.read_bytes() for path in snapshots]
        destination = self.root / "must-not-survive.sqlite"

        from src import blackroot_storage_migration as migration

        original_open = migration._readonly_connection
        opened = []

        def fail_on_second_source(path):
            if opened:
                raise OSError("injected second-source open failure")
            connection = original_open(path)
            opened.append(connection)
            return connection

        with patch(
            "src.blackroot_storage_migration._readonly_connection",
            side_effect=fail_on_second_source,
        ):
            with self.assertRaisesRegex(OSError, "injected second-source"):
                import_snapshot_set_to_coordinated_database(
                    *snapshots, destination,
                    identity_binding=_default_identity_binding(),
                )

        self.assertEqual(len(opened), 1)
        with self.assertRaises(sqlite3.ProgrammingError):
            opened[0].execute("SELECT 1")
        self.assertFalse(destination.exists())
        self.assertFalse(Path(str(destination) + "-wal").exists())
        self.assertFalse(Path(str(destination) + "-shm").exists())
        self.assertEqual(before, [path.read_bytes() for path in snapshots])

    def test_staged_import_refuses_existing_destination_without_overwrite(self):
        snapshot_dir = self.root / "snapshots-existing"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        snapshots = [snapshot_dir / f"blackroot-{kind}-snapshot.sqlite"
                     for kind in ("header", "utxo", "journal")]
        destination = self.root / "keep.sqlite"
        destination.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            import_snapshot_set_to_coordinated_database(
                *snapshots, destination, identity_binding=_default_identity_binding()
            )
        self.assertEqual(destination.read_bytes(), b"keep")

    def test_snapshot_set_rejects_incorrect_genesis_chainwork(self):
        out = self.root / "snapshots"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        with _managed_sqlite(self.header) as db:
            db.execute("UPDATE headers SET chainwork='1' WHERE height=0")
        with self.assertRaisesRegex(RuntimeError, "genesis metadata mismatch during replay"):
            snapshot_legacy_node_databases(
                self.header, self.utxo, self.journal, out
            )
        self.assertEqual(list(out.glob("*.sqlite")), [])
        self.assertTrue((out / ".blackroot-node.lock").is_file())

    def test_snapshot_set_rejects_malformed_genesis_metadata(self):
        out = self.root / "snapshots"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        with _managed_sqlite(self.header) as db:
            db.execute(
                "UPDATE header_metadata SET value='00' WHERE key='genesis_hash'"
            )
        with self.assertRaisesRegex(RuntimeError, "malformed genesis hash"):
            snapshot_legacy_node_databases(
                self.header, self.utxo, self.journal, out
            )
        self.assertEqual(list(out.glob("*.sqlite")), [])
        self.assertTrue((out / ".blackroot-node.lock").is_file())

    def test_snapshot_set_rejects_active_utxo_block_missing_from_header_store(self):
        out = self.root / "snapshots"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        with _managed_sqlite(self.utxo) as db:
            db.execute(
                "INSERT INTO blocks(height, block_hash, prev_hash, header, tx_count, total_fees) "
                "VALUES(0, ?, ?, ?, 1, 0)",
                (bytes.fromhex("11" * 32), bytes(32), bytes(80)),
            )
        with self.assertRaisesRegex(RuntimeError, "missing from the header snapshot"):
            snapshot_legacy_node_databases(
                self.header, self.utxo, self.journal, out
            )
        self.assertEqual(list(out.glob("*.sqlite")), [])
        self.assertTrue((out / ".blackroot-node.lock").is_file())

    def test_all_store_snapshot_refuses_existing_destination_before_any_copy(self):
        out = self.root / "snapshots"
        out.mkdir(mode=0o700)
        out.chmod(0o700)
        existing = out / "blackroot-utxo-snapshot.sqlite"
        existing.write_bytes(b"preserve")
        with self.assertRaises(FileExistsError):
            snapshot_legacy_node_databases(
                self.header, self.utxo, self.journal, out
            )
        self.assertEqual(existing.read_bytes(), b"preserve")
        self.assertEqual(list(out.iterdir()), [existing])

    def test_failed_snapshot_removes_only_its_owned_partial_file(self):
        bad = self.root / "bad.sqlite"
        bad.write_bytes(b"not sqlite")
        destination = self.root / "partial.sqlite"
        with self.assertRaises(sqlite3.DatabaseError):
            create_consistent_sqlite_snapshot(bad, destination)
        self.assertFalse(destination.exists())
        self.assertEqual(bad.read_bytes(), b"not sqlite")


    def test_import_uses_pinned_source_when_original_path_is_swapped_after_pin(self):
        snapshot_dir = self.root / "inode-swap-snapshots"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        header = snapshot_dir / "blackroot-header-snapshot.sqlite"
        utxo = snapshot_dir / "blackroot-utxo-snapshot.sqlite"
        journal = snapshot_dir / "blackroot-journal-snapshot.sqlite"
        replacement = snapshot_dir / "replacement-header.sqlite"
        backup = snapshot_dir / "original-header.sqlite"
        replacement.write_bytes(header.read_bytes())
        with _managed_sqlite(replacement) as db:
            db.execute(
                "INSERT INTO header_metadata(key, value) VALUES('inode_swap_marker', 'replacement')"
            )

        real_open = migration_module._readonly_connection
        swapped = {"done": False}

        def swap_then_open(path):
            if not swapped["done"]:
                # The public importer must already have pinned all source
                # files by the time it opens SQLite. Replace the caller path,
                # then restore it; SQLite must still read the private copy.
                os.replace(header, backup)
                os.replace(replacement, header)
                connection = real_open(path)
                header.unlink()
                os.replace(backup, header)
                swapped["done"] = True
                return connection
            return real_open(path)

        destination = self.root / "inode-swap-staging.sqlite"
        with patch.object(
            migration_module, "_readonly_connection", side_effect=swap_then_open
        ):
            report = import_snapshot_set_to_coordinated_database(
                header, utxo, journal, destination,
                identity_binding=_default_identity_binding(),
            )

        self.assertTrue(swapped["done"])
        self.assertEqual(report["status"], "coordinated_staging_database_created")
        with _managed_sqlite(destination) as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM header_metadata WHERE key='inode_swap_marker'"
            ).fetchone())


    def test_pinning_detects_in_place_source_write_even_if_mtime_is_restored(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.sqlite"
            destination = root / "pinned.sqlite"
            source.write_bytes(b"A" * 4096)
            original = source.stat()
            real_fdopen = os.fdopen
            mutated = {"done": False}

            class MutatingReader:
                def __init__(self, stream):
                    self.stream = stream

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return self.stream.__exit__(*args)

                def read(self, size=-1):
                    chunk = self.stream.read(size)
                    if chunk and not mutated["done"]:
                        with source.open("r+b") as writer:
                            writer.write(b"Z")
                            writer.flush()
                            os.fsync(writer.fileno())
                        os.utime(
                            source,
                            ns=(original.st_atime_ns, original.st_mtime_ns),
                        )
                        mutated["done"] = True
                    return chunk

            with patch.object(
                migration_module.os,
                "fdopen",
                side_effect=lambda fd, mode: MutatingReader(real_fdopen(fd, mode)),
            ):
                with self.assertRaisesRegex(RuntimeError, "changed while pinning"):
                    migration_module._pin_source_snapshot(
                        source, destination, (original.st_dev, original.st_ino)
                    )

            self.assertTrue(mutated["done"])

    def test_pinning_rejects_wal_sidecar_instead_of_dropping_committed_rows(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "wal-source.sqlite"
            destination = root / "pinned.sqlite"
            connection = sqlite3.connect(source)
            try:
                mode = connection.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                self.assertEqual(mode.lower(), "wal")
                connection.execute("CREATE TABLE committed_data(value TEXT)")
                connection.execute("INSERT INTO committed_data VALUES('committed-in-wal')")
                connection.commit()
                self.assertTrue(Path(str(source) + "-wal").exists())
                with self.assertRaisesRegex(RuntimeError, "SQLite sidecar is present"):
                    migration_module._pin_source_snapshot(
                        source, destination,
                        (source.stat().st_dev, source.stat().st_ino),
                    )
                self.assertFalse(destination.exists())
            finally:
                connection.close()


    def test_import_rejects_symlink_source_path(self):
        snapshot_dir = self.root / "symlink-source-snapshots"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        header = snapshot_dir / "blackroot-header-snapshot.sqlite"
        symlink = snapshot_dir / "header-link.sqlite"
        symlink.symlink_to(header)
        utxo = snapshot_dir / "blackroot-utxo-snapshot.sqlite"
        journal = snapshot_dir / "blackroot-journal-snapshot.sqlite"
        destination = self.root / "must-not-import-symlink.sqlite"

        with self.assertRaises((OSError, RuntimeError, ValueError)):
            import_snapshot_set_to_coordinated_database(
                symlink, utxo, journal, destination,
                identity_binding=_default_identity_binding(),
            )
        self.assertFalse(destination.exists())


    def test_import_rejects_source_replaced_after_initial_identity_check(self):
        snapshot_dir = self.root / "preflight-inode-race-snapshots"
        snapshot_dir.mkdir(mode=0o700)
        snapshot_dir.chmod(0o700)
        snapshot_legacy_node_databases(
            self.header, self.utxo, self.journal, snapshot_dir
        )
        header = snapshot_dir / "blackroot-header-snapshot.sqlite"
        utxo = snapshot_dir / "blackroot-utxo-snapshot.sqlite"
        journal = snapshot_dir / "blackroot-journal-snapshot.sqlite"
        replacement = snapshot_dir / "replacement-header.sqlite"
        backup = snapshot_dir / "original-header.sqlite"
        replacement.write_bytes(header.read_bytes())
        real_pin = migration_module._pin_source_snapshot
        swapped = {"done": False}

        def replace_before_open(source, destination, expected_identity):
            if source == header and not swapped["done"]:
                os.replace(header, backup)
                os.replace(replacement, header)
                swapped["done"] = True
            return real_pin(source, destination, expected_identity)

        destination = self.root / "preflight-race-must-not-import.sqlite"
        try:
            with patch.object(
                migration_module, "_pin_source_snapshot",
                side_effect=replace_before_open,
            ):
                with self.assertRaisesRegex(RuntimeError, "identity changed before pinning"):
                    import_snapshot_set_to_coordinated_database(
                        header, utxo, journal, destination,
                        identity_binding=_default_identity_binding(),
                    )
        finally:
            if backup.exists():
                header.unlink(missing_ok=True)
                os.replace(backup, header)

        self.assertTrue(swapped["done"])
        self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()
