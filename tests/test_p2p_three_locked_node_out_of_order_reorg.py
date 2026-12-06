"""Three locked persistent nodes exercise TCP fork-body reorganization.

This test deliberately sends the selected fork's child body before its parent.
All nodes use independent data directories/SQLite databases and the same
network identity binding. The two receiving nodes use BlackrootNodeRuntime's
locked-state lifecycle adapter.
"""
import asyncio
import multiprocessing
import signal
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
from src.blackroot_p2p_headers import encode_headers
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


def _hard_kill_during_reorg_child(data_dir, database_path, genesis, candidate,
                                  binding, now, mutation_applied):
    """Child process pauses after UTXO SQL changes, before outer COMMIT."""
    state = PersistentNodeState.open_locked(
        data_dir,
        database_path,
        POW_LIMIT,
        genesis.header,
        adjusted_time_provider=lambda: now,
        identity_binding=binding,
    )
    state.add_header(candidate.header)
    state.archive_block_body(candidate)
    original_reorganize = state.utxos.reorganize_to_best

    def pause_after_sql(chain, replacement_blocks=None):
        result = original_reorganize(chain, replacement_blocks)
        mutation_applied.set()
        # The parent terminates this process while the coordinator's outer
        # SQLite transaction is still open and before it can COMMIT.
        multiprocessing.Event().wait(60)
        return result

    state.utxos.reorganize_to_best = pause_after_sql
    state.reorganize_best()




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


    async def test_invalid_body_over_tcp_releases_request_and_retries_other_peer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 1_000_000
            genesis = mined_block(0, ZERO_HASH, 100)
            old = mined_block(1, genesis.header.hash, 110)
            candidate = mined_block(2, old.header.hash, 150)
            binding = identity_binding(genesis)
            data_dir = root / "receiver"
            data_dir.mkdir(mode=0o700)
            data_dir.chmod(0o700)
            state = PersistentNodeState.open_locked(
                data_dir,
                data_dir / "node.sqlite",
                POW_LIMIT,
                genesis.header,
                adjusted_time_provider=lambda: now,
                identity_binding=binding,
            )
            bad_source = good_source = receiver_manager = None
            runtime = None
            try:
                state.connect_best_block(genesis, 0)
                state.add_header(old.header)
                state.connect_best_block(old, 1)
                state.add_header(candidate.header)
                original_tip = state.utxos.tip()
                original_snapshot = utxo_snapshot(state)

                invalid_tx = Transaction(
                    1,
                    (TxInput(
                        OutPoint(ZERO_TXID, COINBASE_INDEX), b"invalid-merkle-body"
                    ),),
                    (TxOutput(block_subsidy(2), b"miner"),),
                )
                invalid_block = Block(candidate.header, (invalid_tx,))
                self.assertNotEqual(
                    merkle_root(tx.txid for tx in invalid_block.transactions),
                    candidate.header.merkle_root,
                )

                good_requested = asyncio.Event()
                allow_good_response = asyncio.Event()

                def source_manager(block_to_serve, *, gate=None, requested=None, nonce):
                    def factory(peer):
                        async def dispatch(command, payload):
                            if command != "getdata":
                                return
                            requested_items = [
                                item for item in decode_inventory(payload)
                                if item.kind == INV_TYPE_BLOCK
                            ]
                            if any(item.item_hash == candidate.header.hash for item in requested_items):
                                if requested is not None:
                                    requested.set()
                                if gate is not None:
                                    await gate.wait()
                                await peer.send("block", block_to_serve.serialize())
                        return dispatch

                    return PeerManager(
                        magic=MAGIC,
                        local_version=VersionMessage(
                            PROTOCOL_VERSION, 0, now, nonce, 1,
                            f"/blackroot:body-source-{nonce}/",
                        ),
                        max_peers=2,
                        handshake_timeout=3,
                        idle_timeout=15,
                        network_id=NETWORK_ID,
                        genesis_hash=genesis.header.hash,
                        on_peer_message_factory=factory,
                    )

                bad_source = source_manager(invalid_block, nonce=3001)
                good_source = source_manager(
                    candidate, gate=allow_good_response,
                    requested=good_requested, nonce=3002,
                )
                bad_host, bad_port = await bad_source.start_server("127.0.0.1", 0)
                good_host, good_port = await good_source.start_server("127.0.0.1", 0)

                receiver_manager = PeerManager(
                    magic=MAGIC,
                    local_version=VersionMessage(
                        PROTOCOL_VERSION, 0, now, 3003, 0,
                        "/blackroot:invalid-body-receiver/",
                    ),
                    max_peers=2,
                    handshake_timeout=3,
                    idle_timeout=15,
                    network_id=NETWORK_ID,
                    genesis_hash=genesis.header.hash,
                )
                runtime = BlackrootNodeRuntime(
                    state, receiver_manager,
                    protocol_version=PROTOCOL_VERSION,
                    request_timeout=3,
                    require_locked_state=True,
                )
                bad_peer = await runtime.connect(bad_host, bad_port)
                good_peer = await runtime.connect(good_host, good_port)
                deadline = asyncio.get_running_loop().time() + 5
                while not (bad_peer.connected and good_peer.connected):
                    if asyncio.get_running_loop().time() >= deadline:
                        self.fail("both TCP body sources must complete handshake")
                    await asyncio.sleep(0.01)

                runtime.sync.reorg.pool.assign(candidate.header.hash, [bad_peer])
                await bad_peer.send(
                    "getdata",
                    encode_inventory([
                        InventoryVector(INV_TYPE_BLOCK, candidate.header.hash)
                    ]),
                )

                await asyncio.wait_for(good_requested.wait(), timeout=5)
                self.assertFalse(bad_peer.connected)
                self.assertIs(
                    runtime.sync.reorg.pool.assigned_peer(candidate.header.hash),
                    good_peer,
                    "disconnect must reassign the released body request to the alternate peer",
                )
                self.assertEqual(state.utxos.tip(), original_tip)
                self.assertEqual(utxo_snapshot(state), original_snapshot)
                self.assertIsNone(state.utxos.load_block_body(candidate.header.hash))

                allow_good_response.set()
                deadline = asyncio.get_running_loop().time() + 5
                while state.utxos.tip() != (2, candidate.header.hash):
                    if asyncio.get_running_loop().time() >= deadline:
                        self.fail("valid alternate-peer body did not activate the candidate")
                    await asyncio.sleep(0.01)

                self.assertEqual(
                    state.utxos.load_block_body(candidate.header.hash).serialize(),
                    candidate.serialize(),
                )
                self.assertEqual(runtime.sync.reorg.pool.pending_hashes, ())
                self.assertTrue(
                    any("Merkle root mismatch" in str(error)
                        for error in receiver_manager.background_errors),
                    "receiver must record the rejected invalid TCP body",
                )
                state.utxos.verify_integrity()
            finally:
                if runtime is not None:
                    await runtime.close()
                for manager in (bad_source, good_source):
                    if manager is not None:
                        await manager.close()
                if state is not None:
                    state.close()


    async def test_assigned_source_disconnects_before_body_and_retries_over_tcp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 1_000_000
            genesis = mined_block(0, ZERO_HASH, 100)
            old = mined_block(1, genesis.header.hash, 110)
            candidate = mined_block(2, old.header.hash, 150)
            binding = identity_binding(genesis)
            data_dir = root / "receiver"
            data_dir.mkdir(mode=0o700)
            data_dir.chmod(0o700)
            state = PersistentNodeState.open_locked(
                data_dir,
                data_dir / "node.sqlite",
                POW_LIMIT,
                genesis.header,
                adjusted_time_provider=lambda: now,
                identity_binding=binding,
            )
            failing_source = alternate_source = receiver_manager = None
            runtime = None
            try:
                state.connect_best_block(genesis, 0)
                state.add_header(old.header)
                state.connect_best_block(old, 1)
                state.add_header(candidate.header)
                original_tip = state.utxos.tip()
                original_snapshot = utxo_snapshot(state)
                failing_requested = asyncio.Event()
                alternate_requested = asyncio.Event()
                allow_alternate_body = asyncio.Event()

                def make_source(*, disconnect_before_body=False, serve=False):
                    def factory(peer):
                        async def dispatch(command, payload):
                            if command != "getdata":
                                return
                            requested = [
                                item for item in decode_inventory(payload)
                                if item.kind == INV_TYPE_BLOCK
                                and item.item_hash == candidate.header.hash
                            ]
                            if not requested:
                                return
                            if disconnect_before_body:
                                failing_requested.set()
                                # Close the actual TCP session after receiving
                                # getdata, without sending any block payload.
                                await peer.close()
                                return
                            if serve:
                                alternate_requested.set()
                                await allow_alternate_body.wait()
                                await peer.send("block", candidate.serialize())
                        return dispatch

                    nonce = 4101 if disconnect_before_body else 4102
                    return PeerManager(
                        magic=MAGIC,
                        local_version=VersionMessage(
                            PROTOCOL_VERSION, 0, now, nonce, 1,
                            f"/blackroot:disconnect-source-{nonce}/",
                        ),
                        max_peers=2,
                        handshake_timeout=3,
                        idle_timeout=15,
                        network_id=NETWORK_ID,
                        genesis_hash=genesis.header.hash,
                        on_peer_message_factory=factory,
                    )

                failing_source = make_source(disconnect_before_body=True)
                alternate_source = make_source(serve=True)
                failing_host, failing_port = await failing_source.start_server(
                    "127.0.0.1", 0
                )
                alternate_host, alternate_port = await alternate_source.start_server(
                    "127.0.0.1", 0
                )
                receiver_manager = PeerManager(
                    magic=MAGIC,
                    local_version=VersionMessage(
                        PROTOCOL_VERSION, 0, now, 4103, 0,
                        "/blackroot:disconnect-retry-receiver/",
                    ),
                    max_peers=2,
                    handshake_timeout=3,
                    idle_timeout=15,
                    network_id=NETWORK_ID,
                    genesis_hash=genesis.header.hash,
                )
                runtime = BlackrootNodeRuntime(
                    state,
                    receiver_manager,
                    protocol_version=PROTOCOL_VERSION,
                    request_timeout=3,
                    require_locked_state=True,
                )
                failing_peer = await runtime.connect(failing_host, failing_port)
                alternate_peer = await runtime.connect(alternate_host, alternate_port)
                deadline = asyncio.get_running_loop().time() + 5
                while not (failing_peer.connected and alternate_peer.connected):
                    if asyncio.get_running_loop().time() >= deadline:
                        self.fail("both TCP sources must complete handshake")
                    await asyncio.sleep(0.01)

                runtime.sync.reorg.pool.assign(candidate.header.hash, [failing_peer])
                await failing_peer.send(
                    "getdata",
                    encode_inventory([
                        InventoryVector(INV_TYPE_BLOCK, candidate.header.hash)
                    ]),
                )
                await asyncio.wait_for(failing_requested.wait(), timeout=5)
                await asyncio.wait_for(alternate_requested.wait(), timeout=5)

                self.assertFalse(
                    failing_peer.connected,
                    "the initially assigned source must really disconnect",
                )
                self.assertIs(
                    runtime.sync.reorg.pool.assigned_peer(candidate.header.hash),
                    alternate_peer,
                    "disconnect callback must release and reassign the body request",
                )
                self.assertEqual(state.utxos.tip(), original_tip)
                self.assertEqual(utxo_snapshot(state), original_snapshot)
                self.assertIsNone(state.utxos.load_block_body(candidate.header.hash))

                allow_alternate_body.set()
                deadline = asyncio.get_running_loop().time() + 5
                while state.utxos.tip() != (2, candidate.header.hash):
                    if asyncio.get_running_loop().time() >= deadline:
                        self.fail("alternate peer body did not activate after disconnect")
                    await asyncio.sleep(0.01)

                self.assertEqual(
                    state.utxos.load_block_body(candidate.header.hash).serialize(),
                    candidate.serialize(),
                )
                self.assertEqual(runtime.sync.reorg.pool.pending_hashes, ())
                state.utxos.verify_integrity()
            finally:
                if runtime is not None:
                    await runtime.close()
                for manager in (failing_source, alternate_source):
                    if manager is not None:
                        await manager.close()
                if state is not None:
                    state.close()


    async def test_locked_nodes_converge_on_equal_work_forks_in_opposite_arrival_orders(self):
        """Persistent locked nodes apply the deterministic equal-work tie-break.

        This is deliberately a persistent-state convergence test, not a TCP
        announcement test; peer-delivery convergence remains a separate gate.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 1_000_000
            genesis = mined_block(0, ZERO_HASH, 100)
            old = mined_block(1, genesis.header.hash, 110)
            fork_a = mined_block(2, old.header.hash, 120)
            fork_b = mined_block(2, old.header.hash, 121)
            binding = identity_binding(genesis)
            winner_hash = min(fork_a.header.hash, fork_b.header.hash)
            blocks = {
                fork_a.header.hash: fork_a,
                fork_b.header.hash: fork_b,
            }
            states = []
            try:
                for index, name in enumerate(("node-a", "node-b", "node-c")):
                    data_dir = root / name
                    data_dir.mkdir(mode=0o700)
                    data_dir.chmod(0o700)
                    state = PersistentNodeState.open_locked(
                        data_dir,
                        data_dir / "node.sqlite",
                        POW_LIMIT,
                        genesis.header,
                        adjusted_time_provider=lambda: now,
                        identity_binding=binding,
                    )
                    states.append(state)
                    state.connect_best_block(genesis, 0)
                    state.add_header(old.header)
                    state.connect_best_block(old, 1)
                    ordered = (fork_a, fork_b) if index != 1 else (fork_b, fork_a)
                    for candidate in ordered:
                        state.add_header(candidate.header)
                    for candidate in (fork_a, fork_b):
                        state.archive_block_body(candidate)
                    self.assertEqual(state.headers.chain.best_hash, winner_hash)
                    self.assertEqual(state.reorganize_best(), (2, winner_hash))
                    self.assertEqual(state.utxos.tip(), (2, winner_hash))
                    state.utxos.verify_integrity()

                expected = utxo_snapshot(states[0])
                for state in states[1:]:
                    self.assertEqual(state.headers.chain.best_hash, winner_hash)
                    self.assertEqual(state.utxos.tip(), (2, winner_hash))
                    self.assertEqual(utxo_snapshot(state), expected)
                    self.assertFalse(state.recovery_journal.pending())
                    state.utxos.verify_integrity()
            finally:
                for state in states:
                    state.close()


    async def test_hard_process_kill_during_coordinated_reorg_rolls_back_on_reopen(self):
        """SIGKILL after SQL mutation but before COMMIT leaves the old tip intact."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 1_000_000
            genesis = mined_block(0, ZERO_HASH, 100)
            old = mined_block(1, genesis.header.hash, 110)
            candidate = mined_block(2, old.header.hash, 150)
            binding = identity_binding(genesis)
            data_dir = root / "crash-node"
            data_dir.mkdir(mode=0o700)
            data_dir.chmod(0o700)
            database_path = data_dir / "node.sqlite"

            initial = PersistentNodeState.open_locked(
                data_dir, database_path, POW_LIMIT, genesis.header,
                adjusted_time_provider=lambda: now, identity_binding=binding,
            )
            initial.connect_best_block(genesis, 0)
            initial.add_header(old.header)
            initial.connect_best_block(old, 1)
            expected_snapshot = utxo_snapshot(initial)
            initial.close()

            context = multiprocessing.get_context("fork")
            mutation_applied = context.Event()
            child = context.Process(
                target=_hard_kill_during_reorg_child,
                args=(
                    data_dir, database_path, genesis, candidate, binding,
                    now, mutation_applied,
                ),
            )
            child.start()
            try:
                self.assertTrue(
                    mutation_applied.wait(15),
                    "child did not reach the in-transaction SQL mutation boundary",
                )
                child.kill()
                child.join(15)
                self.assertFalse(child.is_alive(), "SIGKILL child did not exit")
                self.assertEqual(child.exitcode, -signal.SIGKILL)
            finally:
                if child.is_alive():
                    child.kill()
                    child.join(15)

            recovered = PersistentNodeState.open_locked(
                data_dir, database_path, POW_LIMIT, genesis.header,
                adjusted_time_provider=lambda: now, identity_binding=binding,
            )
            try:
                self.assertEqual(recovered.utxos.tip(), (1, old.header.hash))
                self.assertEqual(
                    recovered.headers.chain.best_hash, candidate.header.hash
                )
                self.assertEqual(
                    recovered.utxos.load_block_body(candidate.header.hash).serialize(),
                    candidate.serialize(),
                )
                self.assertEqual(utxo_snapshot(recovered), expected_snapshot)
                self.assertFalse(recovered.recovery_journal.pending())
                recovered.utxos.verify_integrity()
                recovered.utxos.verify_monetary_integrity(
                    recovered.headers.chain,
                    expected_genesis_hash=genesis.header.hash,
                )
            finally:
                recovered.close()


    async def test_locked_tcp_receivers_converge_when_competing_forks_arrive_in_opposite_orders(self):
        """Two locked receivers learn equal-work forks from real TCP peers in opposite orders."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            now = 1_000_000
            genesis = mined_block(0, ZERO_HASH, 100)
            old = mined_block(1, genesis.header.hash, 110)
            fork_a = mined_block(2, old.header.hash, 120)
            fork_b = mined_block(2, old.header.hash, 121)
            winner_hash = min(fork_a.header.hash, fork_b.header.hash)
            binding = identity_binding(genesis)
            bodies = {
                fork_a.header.hash: fork_a,
                fork_b.header.hash: fork_b,
            }

            def make_announcement_source(candidate, nonce):
                def factory(peer):
                    async def dispatch(command, payload):
                        if command == "getheaders":
                            await peer.send("headers", encode_headers([candidate.header]))
                        elif command == "getdata":
                            for item in decode_inventory(payload):
                                if item.kind == INV_TYPE_BLOCK and item.item_hash in bodies:
                                    await peer.send("block", bodies[item.item_hash].serialize())
                    return dispatch
                return PeerManager(
                    magic=MAGIC,
                    local_version=VersionMessage(
                        PROTOCOL_VERSION, 0, now, nonce, 1,
                        f"/blackroot:fork-announcer-{nonce}/",
                    ),
                    max_peers=4,
                    handshake_timeout=3,
                    idle_timeout=15,
                    network_id=NETWORK_ID,
                    genesis_hash=genesis.header.hash,
                    on_peer_message_factory=factory,
                )

            source_a = make_announcement_source(fork_a, 5101)
            source_b = make_announcement_source(fork_b, 5102)
            receivers = []
            runtimes = []
            states = []
            try:
                host_a, port_a = await source_a.start_server("127.0.0.1", 0)
                host_b, port_b = await source_b.start_server("127.0.0.1", 0)

                for index in (1, 2):
                    data_dir = root / f"receiver-{index}"
                    data_dir.mkdir(mode=0o700)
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

                    manager = PeerManager(
                        magic=MAGIC,
                        local_version=VersionMessage(
                            PROTOCOL_VERSION, 0, now, 5200 + index, 0,
                            f"/blackroot:tcp-fork-receiver-{index}/",
                        ),
                        max_peers=2,
                        handshake_timeout=3,
                        idle_timeout=15,
                        network_id=NETWORK_ID,
                        genesis_hash=genesis.header.hash,
                    )
                    runtime = BlackrootNodeRuntime(
                        state, manager,
                        protocol_version=PROTOCOL_VERSION,
                        request_timeout=3,
                        require_locked_state=True,
                    )
                    runtimes.append(runtime)
                    peer_a = await runtime.connect(host_a, port_a)
                    peer_b = await runtime.connect(host_b, port_b)
                    deadline = asyncio.get_running_loop().time() + 5
                    while not (peer_a.connected and peer_b.connected):
                        if asyncio.get_running_loop().time() >= deadline:
                            self.fail("competing-fork TCP peers did not complete handshake")
                        await asyncio.sleep(0.01)
                    receivers.append((peer_a, peer_b))

                async def announce_and_wait(runtime, state, peer, block, *, wait_for_activation):
                    await runtime.synchronize(peer)
                    deadline = asyncio.get_running_loop().time() + 8
                    while state.headers.chain.node(block.header.hash) is None:
                        if asyncio.get_running_loop().time() >= deadline:
                            self.fail("receiver did not accept the announced competing header")
                        await asyncio.sleep(0.01)
                    if wait_for_activation:
                        while state.utxos.tip() != (2, block.header.hash):
                            if asyncio.get_running_loop().time() >= deadline:
                                self.fail(
                                    "receiver did not activate the first announced fork body; "
                                    f"tip={state.utxos.tip()}"
                                )
                            await asyncio.sleep(0.01)

                # Receiver 1 learns A then B; receiver 2 learns B then A.
                await announce_and_wait(runtimes[0], states[0], receivers[0][0], fork_a, wait_for_activation=True)
                await announce_and_wait(runtimes[0], states[0], receivers[0][1], fork_b, wait_for_activation=False)
                await announce_and_wait(runtimes[1], states[1], receivers[1][1], fork_b, wait_for_activation=True)
                await announce_and_wait(runtimes[1], states[1], receivers[1][0], fork_a, wait_for_activation=False)

                for state in states:
                    deadline = asyncio.get_running_loop().time() + 8
                    while state.utxos.tip() != (2, winner_hash):
                        if asyncio.get_running_loop().time() >= deadline:
                            self.fail("locked TCP receiver did not converge on the deterministic winning fork")
                        await asyncio.sleep(0.01)
                    self.assertEqual(state.headers.chain.best_hash, winner_hash)
                    self.assertEqual(state.utxos.tip(), (2, winner_hash))
                    self.assertFalse(state.recovery_journal.pending())
                    state.utxos.verify_integrity()
                    self.assertIsNotNone(state.utxos.load_block_body(fork_a.header.hash))
                    self.assertIsNotNone(state.utxos.load_block_body(fork_b.header.hash))
                self.assertEqual(utxo_snapshot(states[0]), utxo_snapshot(states[1]))
            finally:
                for runtime in runtimes:
                    await runtime.close()
                for source in (source_a, source_b):
                    await source.close()
                for state in states:
                    state.close()


if __name__ == "__main__":
    unittest.main()
