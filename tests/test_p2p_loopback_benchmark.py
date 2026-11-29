"""Informational TCP loopback performance sample for the P2P prototype.

This test uses only two local PeerManagers bound to 127.0.0.1. It reports
observed one-way send-to-handler latency, payload throughput, and receive
reservation high-water marks. It intentionally sets generous test-only rate
buckets so the sample measures local transport rather than the default
per-peer throttles. Results are informational: no performance threshold is
asserted and they are not representative of production networks.

The receive reservation high-water marks are sampled inside the application
callback while the receive reservation is still owned by dispatch. Send-side
reservations are verified to return to zero after each send, but are not
reported as a sampled peak.
"""
import asyncio
import json
import time
import unittest

from src.blackroot_p2p_handshake import VersionMessage
from src.blackroot_p2p_manager import PeerManager
from src.blackroot_p2p_resources import ResourceBudget

MAGIC = bytes.fromhex("b2a1c3d4")
SAMPLES_PER_SIZE = 24
PAYLOAD_SIZES = (256, 4096)


def version(nonce):
    return VersionMessage(1, 0, 1_800_000_000, nonce, 0, "/blackroot:loopback-bench/")


def percentile(values, fraction):
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, int((len(ordered) - 1) * fraction)))
    return ordered[index]


class LoopbackPerformanceSampleTests(unittest.IsolatedAsyncioTestCase):
    async def test_loopback_latency_throughput_and_receive_reservation_sample(self):
        received_event = asyncio.Event()
        received_count = 0
        server_receive_peers = []
        client_send_peers = []
        receive_node = ResourceBudget(
            max_items=8, max_bytes=1_000_000, name="benchmark-receive-node"
        )
        send_node = ResourceBudget(
            max_items=8, max_bytes=1_000_000, name="benchmark-send-node"
        )
        peaks = {"peer_items": 0, "peer_bytes": 0, "node_items": 0, "node_bytes": 0}

        def peer_budget_factory(collection, name):
            def create():
                budget = ResourceBudget(
                    max_items=8, max_bytes=1_000_000, name=name
                )
                collection.append(budget)
                return budget
            return create

        def on_message(command, payload):
            nonlocal received_count
            self.assertEqual(command, "tx")
            received_count += 1
            peer_budget = server_receive_peers[0]
            peaks["peer_items"] = max(peaks["peer_items"], peer_budget.items_in_use)
            peaks["peer_bytes"] = max(peaks["peer_bytes"], peer_budget.bytes_in_use)
            peaks["node_items"] = max(peaks["node_items"], receive_node.items_in_use)
            peaks["node_bytes"] = max(peaks["node_bytes"], receive_node.bytes_in_use)
            received_event.set()

        common_rate_settings = {
            "data_messages_per_second": 1_000_000,
            "data_message_burst": 1_000_000,
            "data_bytes_per_second": 1_000_000_000,
            "data_bytes_burst": 1_000_000_000,
        }
        server = PeerManager(
            magic=MAGIC,
            local_version=version(501),
            loopback_only=True,
            handshake_timeout=2,
            idle_timeout=10,
            on_message=on_message,
            receive_node_budget=receive_node,
            receive_peer_budget_factory=peer_budget_factory(
                server_receive_peers, "benchmark-receive-peer"
            ),
            **common_rate_settings,
        )
        client = PeerManager(
            magic=MAGIC,
            local_version=version(502),
            loopback_only=True,
            handshake_timeout=2,
            idle_timeout=10,
            send_node_budget=send_node,
            send_peer_budget_factory=peer_budget_factory(
                client_send_peers, "benchmark-send-peer"
            ),
            **common_rate_settings,
        )

        results = []
        try:
            host, port, *_ = await server.start_server("127.0.0.1", 0)
            outbound = await client.connect(host, port)

            async def wait_connected():
                while not (outbound.connected and server.peer_count == 1):
                    await asyncio.sleep(0.001)

            await asyncio.wait_for(wait_connected(), timeout=3)

            for payload_size in PAYLOAD_SIZES:
                payload = bytes((index % 251 for index in range(payload_size)))
                latencies_ms = []
                total_bytes = 0
                batch_started = time.perf_counter()
                expected_count = received_count + SAMPLES_PER_SIZE

                for _ in range(SAMPLES_PER_SIZE):
                    received_event.clear()
                    started_ns = time.perf_counter_ns()
                    await outbound.send("tx", payload)
                    await asyncio.wait_for(received_event.wait(), timeout=3)
                    latencies_ms.append((time.perf_counter_ns() - started_ns) / 1_000_000)
                    total_bytes += len(payload)
                    self.assertEqual(
                        (send_node.items_in_use, send_node.bytes_in_use), (0, 0)
                    )
                    self.assertEqual(
                        (client_send_peers[0].items_in_use,
                         client_send_peers[0].bytes_in_use),
                        (0, 0),
                    )

                elapsed_seconds = time.perf_counter() - batch_started
                self.assertEqual(received_count, expected_count)
                results.append({
                    "payload_bytes": payload_size,
                    "messages": SAMPLES_PER_SIZE,
                    "payload_mib_per_second": round(
                        total_bytes / elapsed_seconds / (1024 * 1024), 6
                    ),
                    "latency_ms_p50": round(percentile(latencies_ms, 0.50), 6),
                    "latency_ms_p95": round(percentile(latencies_ms, 0.95), 6),
                    "latency_ms_max": round(max(latencies_ms), 6),
                    "elapsed_seconds": round(elapsed_seconds, 6),
                })

            self.assertEqual(received_count, SAMPLES_PER_SIZE * len(PAYLOAD_SIZES))
            self.assertGreater(peaks["peer_bytes"], 0)
            self.assertGreater(peaks["node_bytes"], 0)
            self.assertEqual(
                (receive_node.items_in_use, receive_node.bytes_in_use), (0, 0)
            )
            self.assertEqual(
                (server_receive_peers[0].items_in_use,
                 server_receive_peers[0].bytes_in_use),
                (0, 0),
            )
            print("P2P_LOOPBACK_PERFORMANCE_SAMPLE " + json.dumps({
                "transport": "TCP loopback 127.0.0.1",
                "samples_per_payload_size": SAMPLES_PER_SIZE,
                "results": results,
                "receive_reservation_peak": peaks,
                "performance_thresholds_enforced": False,
                "production_limits_inferred": False,
            }, sort_keys=True))
        finally:
            await client.close()
            await server.close()


if __name__ == "__main__":
    unittest.main()
