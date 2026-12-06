"""Three locked persistent nodes exercise TCP fork-body reorganization.

This test deliberately sends the selected fork's child body before its parent.
All nodes use independent data directories/SQLite databases and the same
network identity binding. The two receiving nodes use BlackrootNodeRuntime's
locked-state lifecycle adapter.
"""
import asyncio
import tempfile
import unittest
from pathlib import Path

from src.blackroot_blocks import Block, COINBASE_INDEX, ZERO_TXID
from src.blackroot_chain import BlockHeader, ZERO_HASH
from src.blackroot_consensus import (
    block_subsidy,
    check_proof_of_work,
    decode_compact_target,
)
from src.blackroot_database_identity import DatabaseIdentityBinding
from src.blackroot_node_runtime import BlackrootNodeRuntime
from src.blackroot_node_state import PersistentNodeState
from src.blackroot_p2p_handshake import VersionMessage
from src.blackroot_p2p_header_sync import PeerHeaderSync
from src.blackroot_p2p_inventory import (
    decode_inventory, encode_inventory, InventoryVector, INV_TYPE_BLOCK,
)
from src.blackroot_p2p_manager import PeerManager
from src.blackroot_transactions import (
    OutPoint, Transaction, TxInput, TxOutput, merkle_root,
)
from src.blackroot_utxo_db import UTXOStore

BITS = 0x207FFFFF
POW_LIMIT = decode_compact_target(BITS)
MAGIC = bytes.fromhex("a1b2c3d4")
NETWORK_ID = bytes.fromhex("42" * 32)
PROTOCOL_VERSION = 2


def mined_block(height, previous, timestamp):
    tx = Transaction(
        1,
        (TxInput(
            OutPoint(ZERO_TXID, COINBASE_INDEX),
            bytes((height + 1, timestamp & 0xff)),
        ),),
        (TxOutput(block_subsidy(height), b"miner"),),
    )
    root = merkle_root([tx.txid])
    for nonce in range(10000):
        header = BlockHeader(1, previous, root, timestamp, BITS, nonce)
        if check_proof_of_work(header.serialize(), BITS, POW_LIMIT):
            return Block(header, (tx,))
    raise AssertionError("proof-of-work nonce search exhausted")


def identity_binding(genesis):
    return DatabaseIdentityBinding(
        schema_version=UTXOStore.SCHEMA_VERSION,
        network_id=NETWORK_ID,
        message_magic=MAGIC,
        protocol_version=PROTOCOL_VERSION,
        genesis_hash=genesis.header.hash,
        pow_limit=POW_LIMIT,
    )


def utxo_snapshot(state):
    with state.utxos._connection_scope() as db:
        return db.execute(
            "SELECT txid, output_index, value, script_pubkey, created_height, "
            "is_coinbase, created_mtp FROM utxos ORDER BY txid, output_index"
        ).fetchall()


class ThreeLockedNodeOutOfOrderReorgTests(unittest.IsolatedAsyncioTestCase):
    async def test_three_locked_nodes_reorganize_after_child_body_arrives_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 1_000_000
            genesis = mined_block(0, ZERO_HASH, 100)
            old = mined_block(1, genesis.header.hash, 110)
            fork_one = mined_block(1, genesis.header.hash, 120)
            fork_two = mined_block(2, fork_one.header.hash, 130)
            binding = identity_binding(genesis)

            states = []
            managers = []
            runtimes = []
            receiver_peers = []
            source_manager = None
            try:
                for name in ("source", "receiver-a", "receiver-b"):
                    data_dir = root / name
                    data_dir.mkdir(mode=0o700)
                    # mkdir(mode=...) is filtered by the process umask; enforce
                    # the private-directory invariant explicitly for CI runners.
                    data_dir.chmod(0o700)
                    state = PersistentNodeState.open_locked(
                        data_dir,
                        data_dir / "node.sqlite",
                        POW_LIMIT,
                        genesis.header,
                        adjusted_time_provider=lambda: now,
                        identity_binding=binding,
                    )
                    state.connect_best_block(genesis, 0)
                    state.add_header(old.header)
                    state.connect_best_block(old, 1)
                    states.append(state)

                source_state, receiver_a, receiver_b = states
                source_state.add_header(fork_one.header)
                source_state.add_header(fork_two.header)
                # The source is also a fully initialized locked node. Archive
                # the fork bodies and activate its selected branch before it
                # serves the receivers.
                source_state.archive_block_body(fork_two)
                source_state.archive_block_body(fork_one)
                source_state.reorganize_best()

                served_order = {}
                source_header_sync = PeerHeaderSync(
                    source_state.headers.chain,
                    protocol_version=PROTOCOL_VERSION,
                    adjusted_time=source_state.headers.adjusted_time_provider,
                )
                bodies = {
                    fork_one.header.hash: fork_one,
                    fork_two.header.hash: fork_two,
                }

                def source_handler_factory(peer):
                    async def dispatch(command, payload):
                        if command == "getheaders":
                            await source_header_sync.handle_message(
                                peer, command, payload
                            )
                        elif command == "getdata":
                            requested = [
                                item.item_hash
                                for item in decode_inventory(payload)
                                if item.kind == INV_TYPE_BLOCK
                            ]
                            # Deliberately reverse dependency order: child first.
                            for block_hash in sorted(
                                requested,
                                key=lambda item: 0 if item == fork_two.header.hash else 1,
                            ):
                                block = bodies.get(block_hash)
                                if block is not None:
                                    served_order.setdefault(peer, []).append(block_hash)
                                    await peer.send("block", block.serialize())
                    return dispatch

                source_manager = PeerManager(
                    magic=MAGIC,
                    local_version=VersionMessage(
                        PROTOCOL_VERSION, 0, now, 1001, 1,
                        "/blackroot:locked-source/",
                    ),
                    max_peers=4,
                    handshake_timeout=3,
                    idle_timeout=15,
                    network_id=NETWORK_ID,
                    genesis_hash=genesis.header.hash,
                    on_peer_message_factory=source_handler_factory,
                )
                host, port = await source_manager.start_server("127.0.0.1", 0)

                for index, state in enumerate((receiver_a, receiver_b), start=1):
                    manager = PeerManager(
                        magic=MAGIC,
                        local_version=VersionMessage(
                            PROTOCOL_VERSION, 0, now, 2000 + index, 0,
                            f"/blackroot:locked-receiver-{index}/",
                        ),
                        max_peers=2,
                        handshake_timeout=3,
                        idle_timeout=15,
                        network_id=NETWORK_ID,
                        genesis_hash=genesis.header.hash,
                    )
                    managers.append(manager)
                    runtime = BlackrootNodeRuntime(
                        state,
                        manager,
                        protocol_version=PROTOCOL_VERSION,
                        request_timeout=3,
                        require_locked_state=True,
                    )
                    runtimes.append(runtime)
                    peer = await runtime.connect(host, port)
                    deadline = asyncio.get_running_loop().time() + 5
                    while not peer.connected:
                        if asyncio.get_running_loop().time() >= deadline:
                            self.fail("locked node TCP handshake did not complete")
                        await asyncio.sleep(0.01)
                    receiver_peers.append(peer)
                    # Reserve both validated-fork body requests before header
                    # sync can schedule ancestor-first downloads. The test then
                    # drives the real assigned-request path in child-first order.
                    runtime.sync.reorg.pool.assign(fork_two.header.hash, [peer])
                    runtime.sync.reorg.pool.assign(fork_one.header.hash, [peer])

                await asyncio.gather(*(runtime.synchronize() for runtime in runtimes))
                deadline = asyncio.get_running_loop().time() + 8
                while any(state.headers.chain.best_hash != fork_two.header.hash
                          for state in states[1:]):
                    if asyncio.get_running_loop().time() >= deadline:
                        self.fail("receivers did not validate the announced fork headers")
                    await asyncio.sleep(0.01)

                for peer in receiver_peers:
                    await peer.send(
                        "getdata",
                        encode_inventory([InventoryVector(INV_TYPE_BLOCK, fork_two.header.hash)]),
                    )
                    await peer.send(
                        "getdata",
                        encode_inventory([InventoryVector(INV_TYPE_BLOCK, fork_one.header.hash)]),
                    )

                async def wait_for_convergence():
                    expected = (2, fork_two.header.hash)
                    while any(state.utxos.tip() != expected for state in states):
                        if asyncio.get_running_loop().time() >= deadline + 8:
                            self.fail(
                                "locked nodes did not converge; "
                                f"tips={[state.utxos.tip() for state in states]}"
                            )
                        await asyncio.sleep(0.01)

                await asyncio.wait_for(wait_for_convergence(), timeout=9)
                self.assertTrue(
                    all(state.data_directory_locked for state in states)
                )
                self.assertEqual(
                    len(served_order), 2,
                    "the source must serve both independent receiving peers",
                )
                for delivered in served_order.values():
                    self.assertEqual(
                        delivered[:2],
                        [fork_two.header.hash, fork_one.header.hash],
                        "the child body must be delivered before its parent",
                    )
                self.assertEqual(
                    receiver_a.headers.chain.best_hash, fork_two.header.hash
                )
                self.assertEqual(
                    receiver_b.headers.chain.best_hash, fork_two.header.hash
                )
                expected_snapshot = utxo_snapshot(source_state)
                self.assertEqual(utxo_snapshot(receiver_a), expected_snapshot)
                self.assertEqual(utxo_snapshot(receiver_b), expected_snapshot)
                for state in states:
                    state.utxos.verify_integrity()
                    self.assertIsNotNone(
                        state.utxos.load_block_body(fork_one.header.hash)
                    )
                    self.assertIsNotNone(
                        state.utxos.load_block_body(fork_two.header.hash)
                    )

                # Restart one receiving node through the same locked lifecycle.
                receiver_b.close()
                states[2] = PersistentNodeState.open_locked(
                    root / "receiver-b",
                    root / "receiver-b" / "node.sqlite",
                    POW_LIMIT,
                    genesis.header,
                    adjusted_time_provider=lambda: now,
                    identity_binding=binding,
                )
                reopened = states[2]
                self.assertEqual(reopened.utxos.tip(), (2, fork_two.header.hash))
                self.assertEqual(
                    reopened.headers.chain.best_hash, fork_two.header.hash
                )
                self.assertEqual(
                    reopened.utxos.load_block_body(fork_two.header.hash).serialize(),
                    fork_two.serialize(),
                )
                self.assertEqual(utxo_snapshot(reopened), expected_snapshot)
                self.assertFalse(reopened.recovery_journal.pending())
                reopened.utxos.verify_integrity()

                # Deterministically simulate process failure after the UTXO
                # reorganization has performed its SQL mutations but before the
                # coordinator commits the enclosing SQLite transaction. The
                # raised exception forces SQLite rollback at the transaction
                # boundary; this is a fault-injection test, not a hard-kill test.
                crash_candidate = mined_block(
                    3, fork_two.header.hash, 140
                )
                reopened.add_header(crash_candidate.header)
                reopened.archive_block_body(crash_candidate)
                original_reorganize = reopened.utxos.reorganize_to_best

                def fail_before_commit(chain, replacement_blocks=None):
                    original_reorganize(chain, replacement_blocks)
                    raise RuntimeError("injected failure before coordinated commit")

                reopened.utxos.reorganize_to_best = fail_before_commit
                try:
                    with self.assertRaisesRegex(
                        RuntimeError, "injected failure before coordinated commit"
                    ):
                        reopened.reorganize_best()
                finally:
                    reopened.utxos.reorganize_to_best = original_reorganize

                self.assertEqual(reopened.utxos.tip(), (2, fork_two.header.hash))
                self.assertFalse(reopened.recovery_journal.pending())
                reopened.close()
                states[2] = PersistentNodeState.open_locked(
                    root / "receiver-b",
                    root / "receiver-b" / "node.sqlite",
                    POW_LIMIT,
                    genesis.header,
                    adjusted_time_provider=lambda: now,
                    identity_binding=binding,
                )
                recovered = states[2]
                self.assertEqual(
                    recovered.utxos.tip(), (2, fork_two.header.hash)
                )
                self.assertEqual(
                    recovered.headers.chain.best_hash, crash_candidate.header.hash
                )
                self.assertFalse(recovered.recovery_journal.pending())
                self.assertEqual(utxo_snapshot(recovered), expected_snapshot)
                recovered.utxos.verify_integrity()
            finally:
                for runtime in runtimes:
                    await runtime.close()
                if source_manager is not None:
                    await source_manager.close()
                for manager in managers:
                    if manager.listening or manager.peer_count:
                        await manager.close()
                for state in states:
                    state.close()


if __name__ == "__main__":
    unittest.main()
