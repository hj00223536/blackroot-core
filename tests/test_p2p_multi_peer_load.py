"""Informational concurrent multi-peer P2P load sample over TCP loopback.

This test creates several independent client managers against one local server,
holds receive handlers open to observe simultaneous reservations, and records
Python allocation/task observations. It is a reproducible local sample, not a
production capacity test or a resource-policy approval.
"""
import asyncio
import json
import time
import tracemalloc
import unittest

from src.blackroot_p2p_handshake import VersionMessage
from src.blackroot_p2p_manager import PeerManager
from src.blackroot_p2p_resources import ResourceBudget

MAGIC = bytes.fromhex("b2a1c3d4")
PEER_COUNT = 4
PAYLOAD_SIZE = 4096


def version(nonce):
    return VersionMessage(1, 0, 1_800_000_000, nonce, 0, "/blackroot:multi-peer-loopback/")


class MultiPeerLoopbackLoadSampleTests(unittest.IsolatedAsyncioTestCase):
    async def test_concurrent_peers_hold_and_release_receive_reservations(self):
        handler_release = asyncio.Event()
        all_handlers_started = asyncio.Event()
        received = 0
        receive_peer_budgets = []
        client_send_budgets = []
        receive_node = ResourceBudget(
            max_items=PEER_COUNT + 2,
            max_bytes=200_000,
            name="multi-peer-receive-node",
        )
        send_node_budgets = [
            ResourceBudget(max_items=PEER_COUNT + 2, max_bytes=200_000,
                           name=f"multi-peer-send-node-{index}")
            for index in range(PEER_COUNT)
        ]

        def peer_budget_factory(collection, name):
            def create():
                budget = ResourceBudget(max_items=2, max_bytes=100_000, name=name)
                collection.append(budget)
                return budget
            return create

        async def on_message(command, payload):
            nonlocal received
            self.assertEqual(command, "tx")
            self.assertEqual(len(payload), PAYLOAD_SIZE)
            received += 1
            if received == PEER_COUNT:
                all_handlers_started.set()
            await handler_release.wait()

        rate_settings = {
            "data_messages_per_second": 1_000_000,
            "data_message_burst": 1_000_000,
            "data_bytes_per_second": 1_000_000_000,
            "data_bytes_burst": 1_000_000_000,
        }
        server = PeerManager(
            magic=MAGIC,
            local_version=version(700),
            max_peers=PEER_COUNT,
            loopback_only=True,
            handshake_timeout=2,
            idle_timeout=10,
            on_message=on_message,
            receive_node_budget=receive_node,
            receive_peer_budget_factory=peer_budget_factory(
                receive_peer_budgets, "multi-peer-receive-peer"
            ),
            **rate_settings,
        )
        clients = []
        tracemalloc_was_active = tracemalloc.is_tracing()
        if not tracemalloc_was_active:
            tracemalloc.start()
        allocation_baseline = tracemalloc.get_traced_memory()[0]
        task_count_peak = len(asyncio.all_tasks())
        payload = bytes(index % 251 for index in range(PAYLOAD_SIZE))

        async def wait_for_connections(outbound_peers):
            while not (
                server.peer_count == PEER_COUNT
                and all(peer.connected for peer in outbound_peers)
            ):
                await asyncio.sleep(0.001)

        try:
            host, port, *_ = await server.start_server("127.0.0.1", 0)
            outbound_peers = []
            for index in range(PEER_COUNT):
                send_budget = send_node_budgets[index]
                client = PeerManager(
                    magic=MAGIC,
                    local_version=version(710 + index),
                    max_peers=1,
                    loopback_only=True,
                    handshake_timeout=2,
                    idle_timeout=10,
                    send_node_budget=send_budget,
                    send_peer_budget_factory=peer_budget_factory(
                        client_send_budgets, f"multi-peer-send-peer-{index}"
                    ),
                    **rate_settings,
                )
                clients.append(client)
                outbound_peers.append(await client.connect(host, port))

            await asyncio.wait_for(wait_for_connections(outbound_peers), timeout=5)
            task_count_peak = max(task_count_peak, len(asyncio.all_tasks()))

            started = time.perf_counter()
            await asyncio.gather(
                *(peer.send("tx", payload) for peer in outbound_peers)
            )
            await asyncio.wait_for(all_handlers_started.wait(), timeout=5)
            elapsed_seconds = time.perf_counter() - started
            task_count_peak = max(task_count_peak, len(asyncio.all_tasks()))

            expected_charge = 24 + (3 * PAYLOAD_SIZE)
            self.assertEqual(received, PEER_COUNT)
            self.assertEqual(receive_node.items_in_use, PEER_COUNT)
            self.assertEqual(receive_node.bytes_in_use, PEER_COUNT * expected_charge)
            self.assertEqual(len(receive_peer_budgets), PEER_COUNT)
            self.assertTrue(all(budget.items_in_use == 1 for budget in receive_peer_budgets))
            self.assertTrue(all(budget.bytes_in_use == expected_charge
                                for budget in receive_peer_budgets))
            for budget in send_node_budgets:
                self.assertEqual((budget.items_in_use, budget.bytes_in_use), (0, 0))

            current_bytes, peak_bytes = tracemalloc.get_traced_memory()
            sample = {
                "transport": "TCP loopback 127.0.0.1",
                "peer_count": PEER_COUNT,
                "payload_bytes_per_peer": PAYLOAD_SIZE,
                "messages_received_concurrently": received,
                "receive_reservation_items_peak": receive_node.items_in_use,
                "receive_reservation_bytes_peak": receive_node.bytes_in_use,
                "python_traced_current_bytes": current_bytes,
                "python_traced_peak_bytes": peak_bytes,
                "python_traced_current_delta_bytes": current_bytes - allocation_baseline,
                "asyncio_task_count_observed_peak": task_count_peak,
                "connect_and_send_elapsed_seconds": round(elapsed_seconds, 6),
                "production_limits_inferred": False,
                "performance_thresholds_enforced": False,
            }
            print("P2P_MULTI_PEER_LOOPBACK_LOAD_SAMPLE " +
                  json.dumps(sample, sort_keys=True))

            handler_release.set()
            async def wait_for_reservations_to_clear():
                while receive_node.items_in_use:
                    await asyncio.sleep(0.001)
            await asyncio.wait_for(wait_for_reservations_to_clear(), timeout=5)
            self.assertEqual((receive_node.items_in_use, receive_node.bytes_in_use), (0, 0))
            self.assertTrue(all((budget.items_in_use, budget.bytes_in_use) == (0, 0)
                                for budget in receive_peer_budgets))
        finally:
            handler_release.set()
            await asyncio.gather(*(client.close() for client in clients),
                                 return_exceptions=True)
            await server.close()
            self.assertEqual(server.peer_count, 0)
            self.assertTrue(all(client.peer_count == 0 for client in clients))
            if not tracemalloc_was_active:
                tracemalloc.stop()


if __name__ == "__main__":
    unittest.main()
