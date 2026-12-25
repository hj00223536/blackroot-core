import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.blackroot_chain import ZERO_HASH
from src.blackroot_consensus import decode_compact_target
from src.blackroot_data_dir_lock import DataDirectoryLock
from src.blackroot_database_identity import DatabaseIdentityBinding
from src.blackroot_node_state import PersistentNodeState
from src.blackroot_utxo_db import UTXOStore
from tests.test_reorg_atomicity import mined_block


BITS = 0x207FFFFF
POW_LIMIT = decode_compact_target(BITS)


class OpenLockedFailureCleanupTests(unittest.TestCase):
    def test_coordinator_enter_failure_releases_data_directory_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "node-data"
            data_dir.mkdir(mode=0o700)
            data_dir.chmod(0o700)
            database = data_dir / "node.sqlite"
            genesis = mined_block(0, ZERO_HASH, 1)
            identity = DatabaseIdentityBinding(
                schema_version=UTXOStore.SCHEMA_VERSION,
                network_id=bytes.fromhex("42" * 32),
                message_magic=bytes.fromhex("a1b2c3d4"),
                protocol_version=2,
                genesis_hash=genesis.header.hash,
                pow_limit=POW_LIMIT,
            )

            # Failure occurs after open_locked acquires its directory lock,
            # but before the coordinator has entered and node state exists.
            with patch(
                "src.blackroot_node_state.SQLiteTransactionCoordinator.__enter__",
                side_effect=RuntimeError("simulated coordinator enter failure"),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "simulated coordinator enter failure"
                ):
                    PersistentNodeState.open_locked(
                        data_dir,
                        database,
                        POW_LIMIT,
                        genesis.header,
                        identity_binding=identity,
                    )

            # A fresh owner must be able to acquire the same lock immediately.
            probe = DataDirectoryLock(data_dir).acquire()
            try:
                self.assertTrue(probe.is_held)
            finally:
                probe.release()

    def test_node_state_initialization_failure_closes_coordinator_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "node-data"
            data_dir.mkdir(mode=0o700)
            data_dir.chmod(0o700)
            database = data_dir / "node.sqlite"
            genesis = mined_block(0, ZERO_HASH, 1)
            identity = DatabaseIdentityBinding(
                schema_version=UTXOStore.SCHEMA_VERSION,
                network_id=bytes.fromhex("42" * 32),
                message_magic=bytes.fromhex("a1b2c3d4"),
                protocol_version=2,
                genesis_hash=genesis.header.hash,
                pow_limit=POW_LIMIT,
            )

            # Fail after SQLite __enter__ succeeds and initialization begins.
            with patch(
                "src.blackroot_node_state.PersistentNodeState._verify_persistent_tip",
                side_effect=RuntimeError("simulated state initialization failure"),
            ):
                with self.assertRaisesRegex(
                    RuntimeError, "simulated state initialization failure"
                ):
                    PersistentNodeState.open_locked(
                        data_dir,
                        database,
                        POW_LIMIT,
                        genesis.header,
                        identity_binding=identity,
                    )

            # open_locked must release ownership after coordinator cleanup.
            probe = DataDirectoryLock(data_dir).acquire()
            try:
                self.assertTrue(probe.is_held)
            finally:
                probe.release()


if __name__ == "__main__":
    unittest.main()
