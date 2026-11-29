import asyncio
import struct
import unittest
from unittest.mock import patch

from src.blackroot_p2p import encode_message
from src.blackroot_p2p_handshake import VersionMessage, encode_version
from src.blackroot_p2p_resources import ResourceBudget, reserve_resources
from src.blackroot_p2p_transport import (
    PeerConnection,
    PeerProtocolError,
    _validate_control_payload_length,
)

MAGIC = bytes.fromhex("b2a1c3d4")


class FakeWriter:
    def __init__(self):
        self.frames = []
        self.closed = False

    def write(self, data):
        self.frames.append(data)

    async def drain(self):
        return None

    def close(self):
        self.closed = True

    async def wait_closed(self):
        return None


class BlockingWriter(FakeWriter):
    def __init__(self):
        super().__init__()
        self.drain_started = asyncio.Event()
        self.release_drain = asyncio.Event()

    async def drain(self):
        self.drain_started.set()
        await self.release_drain.wait()


def version(nonce, protocol=1):
    return VersionMessage(protocol, 0, 1_800_000_000, nonce, 0, "/blackroot:test/")


class FakeClock:
    def __init__(self, now=0.0):
        self.now = now

    def __call__(self):
        return self.now


class PeerConnectionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.writer = FakeWriter()
        self.peer = PeerConnection(
            asyncio.StreamReader(),
            self.writer,
            magic=MAGIC,
            local_version=version(101),
        )

    async def test_receive_dispatch_state_starts_inactive_and_resets_after_error(self):
        self.assertFalse(self.peer._receive_dispatch_active)
        with self.assertRaisesRegex(PeerProtocolError, "before handshake completion"):
            await self.peer.handle_message("headers", b"payload")
        self.assertFalse(self.peer._receive_dispatch_active)

    def test_rejects_boolean_minimum_protocol_version(self):
        with self.assertRaisesRegex(ValueError, "positive integer"):
            PeerConnection(
                asyncio.StreamReader(),
                FakeWriter(),
                magic=MAGIC,
                local_version=version(101),
                min_protocol_version=True,
            )

    def test_rejects_non_finite_or_boolean_timeouts(self):
        for timeout in (float("nan"), float("inf"), float("-inf"), True, 0, -1):
            with self.subTest(timeout=timeout):
                with self.assertRaisesRegex(ValueError, "finite positive"):
                    PeerConnection(
                        asyncio.StreamReader(),
                        FakeWriter(),
                        magic=MAGIC,
                        local_version=version(101),
                        handshake_timeout=timeout,
                    )

    def test_control_message_bucket_enforces_burst_and_refills(self):
        clock = FakeClock()
        peer = PeerConnection(
            asyncio.StreamReader(),
            FakeWriter(),
            magic=MAGIC,
            local_version=version(101),
            control_messages_per_second=1,
            control_message_burst=2,
            monotonic_clock=clock,
        )
        peer._consume_inbound_budget("ping", 8)
        peer._consume_inbound_budget("pong", 8)
        with self.assertRaisesRegex(PeerProtocolError, "control-message rate limit"):
            peer._consume_inbound_budget("ping", 8)
        clock.now += 1
        peer._consume_inbound_budget("ping", 8)

    def test_data_message_and_byte_budgets_are_atomic(self):
        clock = FakeClock()
        peer = PeerConnection(
            asyncio.StreamReader(),
            FakeWriter(),
            magic=MAGIC,
            local_version=version(101),
            data_messages_per_second=1,
            data_message_burst=2,
            data_bytes_per_second=1,
            data_bytes_burst=4,
            monotonic_clock=clock,
        )
        with self.assertRaisesRegex(PeerProtocolError, "data-message rate limit"):
            peer._consume_inbound_budget("block", 5)
        # A byte-budget rejection must not consume the separate message token.
        peer._consume_inbound_budget("block", 4)
        with self.assertRaisesRegex(PeerProtocolError, "data-message rate limit"):
            peer._consume_inbound_budget("headers", 1)
        clock.now += 1
        peer._consume_inbound_budget("headers", 1)

    def test_rate_budgets_are_isolated_per_peer(self):
        clock = FakeClock()
        peers = [
            PeerConnection(
                asyncio.StreamReader(),
                FakeWriter(),
                magic=MAGIC,
                local_version=version(nonce),
                data_messages_per_second=1,
                data_message_burst=1,
                data_bytes_per_second=10,
                data_bytes_burst=10,
                monotonic_clock=clock,
            )
            for nonce in (101, 202)
        ]
        peers[0]._consume_inbound_budget("block", 10)
        with self.assertRaisesRegex(PeerProtocolError, "data-message rate limit"):
            peers[0]._consume_inbound_budget("block", 1)
        peers[1]._consume_inbound_budget("block", 10)

    def test_rejects_invalid_rate_limit_configuration(self):
        for setting in ("control_messages_per_second", "data_message_burst", "data_bytes_burst"):
            with self.subTest(setting=setting):
                with self.assertRaisesRegex(ValueError, "finite positive"):
                    PeerConnection(
                        asyncio.StreamReader(),
                        FakeWriter(),
                        magic=MAGIC,
                        local_version=version(101),
                        **{setting: 0},
                    )
        with self.assertRaisesRegex(ValueError, "monotonic_clock must be callable"):
            PeerConnection(
                asyncio.StreamReader(),
                FakeWriter(),
                magic=MAGIC,
                local_version=version(101),
                monotonic_clock=None,
            )

    async def test_rate_limit_rejects_before_reading_payload_body(self):
        reader = asyncio.StreamReader()
        frame_header = encode_message(MAGIC, "inv", b"x")[:24]
        reader.feed_data(frame_header + b"x" + frame_header)
        peer = PeerConnection(
            reader,
            FakeWriter(),
            magic=MAGIC,
            local_version=version(101),
            data_messages_per_second=1,
            data_message_burst=1,
            data_bytes_per_second=1,
            data_bytes_burst=1,
            monotonic_clock=FakeClock(),
        )
        command, payload = await peer._read_message()
        self.assertEqual((command, payload), ("inv", b"x"))
        with self.assertRaisesRegex(PeerProtocolError, "data-message rate limit"):
            await peer._read_message()
        self.assertEqual(len(reader._buffer), 0)


    async def test_send_reserves_peer_and_node_budgets_until_drain(self):
        writer = BlockingWriter()
        peer_budget = ResourceBudget(max_items=1, max_bytes=64, name="peer-send")
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="node-send")
        peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(303),
            send_resource_budgets=(peer_budget, node_budget),
        )
        task = asyncio.create_task(peer.send("ping", b"12345678"))
        await writer.drain_started.wait()
        self.assertEqual(peer_budget.items_in_use, 1)
        self.assertEqual(peer_budget.bytes_in_use, 32)
        self.assertEqual(node_budget.items_in_use, 1)
        with self.assertRaisesRegex(PeerProtocolError, "resource budget exhausted"):
            await peer.send("pong", b"abcdefgh")
        writer.release_drain.set()
        await task
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))

    async def test_send_cancellation_releases_reserved_capacity(self):
        writer = BlockingWriter()
        peer_budget = ResourceBudget(max_items=1, max_bytes=64, name="peer-send")
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="node-send")
        peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(304),
            send_resource_budgets=(peer_budget, node_budget),
        )
        task = asyncio.create_task(peer.send("ping", b"12345678"))
        await writer.drain_started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(writer.closed)
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))


    async def test_shared_node_budget_bounds_sends_across_peers(self):
        writer = BlockingWriter()
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="shared-node-send")
        first_peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(306),
            send_resource_budgets=(
                ResourceBudget(max_items=1, max_bytes=64, name="first-peer-send"),
                node_budget,
            ),
        )
        second_peer = PeerConnection(
            asyncio.StreamReader(), FakeWriter(), magic=MAGIC, local_version=version(307),
            send_resource_budgets=(
                ResourceBudget(max_items=1, max_bytes=64, name="second-peer-send"),
                node_budget,
            ),
        )
        task = asyncio.create_task(first_peer.send("ping", b"12345678"))
        await writer.drain_started.wait()
        with self.assertRaisesRegex(PeerProtocolError, "resource budget exhausted"):
            await second_peer.send("ping", b"abcdefgh")
        writer.release_drain.set()
        await task
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))

    async def test_send_encoding_failure_releases_reserved_capacity(self):
        peer_budget = ResourceBudget(max_items=1, max_bytes=64, name="peer-send")
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="node-send")
        peer = PeerConnection(
            asyncio.StreamReader(), FakeWriter(), magic=MAGIC, local_version=version(305),
            send_resource_budgets=(peer_budget, node_budget),
        )
        with self.assertRaises(ValueError):
            await peer.send("INVALID COMMAND", b"x")
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))


    async def test_receive_budget_rejects_before_payload_body_read(self):
        reader = asyncio.StreamReader()
        frame = encode_message(MAGIC, "headers", b"abc")
        reader.feed_data(frame[:24] + frame[24:])
        peer_budget = ResourceBudget(max_items=1, max_bytes=64, name="peer-recv")
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="node-recv")
        blocker = reserve_resources(((node_budget, 1, 64),))
        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(401),
            receive_resource_budgets=(peer_budget, node_budget),
        )
        with self.assertRaisesRegex(PeerProtocolError, "inbound resource budget exhausted"):
            await peer._read_message()
        self.assertEqual(len(reader._buffer), 3)
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        blocker.release()

    async def test_receive_reservation_is_held_until_async_handler_finishes(self):
        reader = asyncio.StreamReader()
        payload = b"payload"
        frame = encode_message(MAGIC, "headers", payload)
        reader.feed_data(frame)
        peer_budget = ResourceBudget(max_items=1, max_bytes=64, name="peer-recv")
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="node-recv")
        handler_started = asyncio.Event()
        finish_handler = asyncio.Event()

        async def handler(command, received):
            self.assertEqual((command, received), ("headers", payload))
            handler_started.set()
            await finish_handler.wait()

        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(402),
            on_message=handler,
            receive_resource_budgets=(peer_budget, node_budget),
        )
        peer.handshake.local_version_sent = True
        peer.handshake.remote_version = version(999)
        peer.handshake.local_verack_sent = True
        peer.handshake.remote_verack_received = True
        peer.handshake._refresh_complete()
        command, received = await peer._read_message()
        self.assertEqual((command, received), ("headers", payload))
        task = asyncio.create_task(peer.handle_message(command, received))
        await handler_started.wait()
        expected_bytes = 24 + (3 * len(payload))
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (1, expected_bytes))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (1, expected_bytes))
        await peer.close()
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (1, expected_bytes))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (1, expected_bytes))
        finish_handler.set()
        await task
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))


    async def test_receive_reservation_released_when_async_handler_is_cancelled(self):
        reader = asyncio.StreamReader()
        payload = b"slow-consumer-payload"
        reader.feed_data(encode_message(MAGIC, "headers", payload))
        peer_budget = ResourceBudget(max_items=1, max_bytes=256, name="peer-recv")
        node_budget = ResourceBudget(max_items=1, max_bytes=256, name="node-recv")
        handler_started = asyncio.Event()
        never_release = asyncio.Event()

        async def handler(command, received):
            self.assertEqual((command, received), ("headers", payload))
            handler_started.set()
            await never_release.wait()

        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(407),
            on_message=handler,
            receive_resource_budgets=(peer_budget, node_budget),
        )
        peer.handshake.local_version_sent = True
        peer.handshake.remote_version = version(1002)
        peer.handshake.local_verack_sent = True
        peer.handshake.remote_verack_received = True
        peer.handshake._refresh_complete()

        command, received = await peer._read_message()
        task = asyncio.create_task(peer.handle_message(command, received))
        await handler_started.wait()

        expected_bytes = 24 + (3 * len(payload))
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use),
                         (1, expected_bytes))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use),
                         (1, expected_bytes))

        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

        self.assertFalse(peer._receive_dispatch_active)
        self.assertIsNone(peer._pending_receive_reservation)
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))


    async def test_handler_can_transfer_receive_reservation_to_consumer(self):
        reader = asyncio.StreamReader()
        payload = b"queued-payload"
        reader.feed_data(encode_message(MAGIC, "headers", payload))
        peer_budget = ResourceBudget(max_items=2, max_bytes=256, name="peer-recv")
        node_budget = ResourceBudget(max_items=2, max_bytes=256, name="node-recv")
        transferred = []

        async def handler(command, received):
            self.assertEqual((command, received), ("headers", payload))
            transferred.append(peer.take_receive_reservation())

        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(405),
            on_message=handler,
            receive_resource_budgets=(peer_budget, node_budget),
        )
        peer.handshake.local_version_sent = True
        peer.handshake.remote_version = version(1000)
        peer.handshake.local_verack_sent = True
        peer.handshake.remote_verack_received = True
        peer.handshake._refresh_complete()
        command, received = await peer._read_message()
        expected_bytes = 24 + (3 * len(payload))
        await peer.handle_message(command, received)
        self.assertEqual(len(transferred), 1)
        self.assertIsNotNone(transferred[0])
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (1, expected_bytes))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (1, expected_bytes))
        try:
            # Represents a bounded application queue consumer owning the payload.
            self.assertEqual(received, payload)
        finally:
            transferred[0].release()
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))
        with self.assertRaisesRegex(PeerProtocolError, "during dispatch"):
            peer.take_receive_reservation()

    async def test_transfer_fails_closed_without_receive_accounting(self):
        reader = asyncio.StreamReader()
        reader.feed_data(encode_message(MAGIC, "headers", b"payload"))
        peer = None

        async def handler(command, payload):
            peer.take_receive_reservation()

        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(406),
            on_message=handler,
        )
        peer.handshake.local_version_sent = True
        peer.handshake.remote_version = version(1001)
        peer.handshake.local_verack_sent = True
        peer.handshake.remote_verack_received = True
        peer.handshake._refresh_complete()
        command, payload = await peer._read_message()
        with self.assertRaisesRegex(PeerProtocolError, "no receive reservation"):
            await peer.handle_message(command, payload)

    async def test_close_releases_decoded_message_not_yet_dispatched(self):
        reader = asyncio.StreamReader()
        reader.feed_data(encode_message(MAGIC, "headers", b"payload"))
        peer_budget = ResourceBudget(max_items=1, max_bytes=128, name="peer-recv")
        node_budget = ResourceBudget(max_items=1, max_bytes=128, name="node-recv")
        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(404),
            receive_resource_budgets=(peer_budget, node_budget),
        )
        await peer._read_message()
        self.assertEqual(peer_budget.items_in_use, 1)
        await peer.close()
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))

    async def test_receive_cancellation_during_payload_read_releases_reservation(self):
        reader = asyncio.StreamReader()
        frame = encode_message(MAGIC, "headers", b"payload")
        reader.feed_data(frame[:24])
        peer_budget = ResourceBudget(max_items=1, max_bytes=64, name="peer-recv")
        node_budget = ResourceBudget(max_items=1, max_bytes=64, name="node-recv")
        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(403),
            receive_resource_budgets=(peer_budget, node_budget),
        )
        task = asyncio.create_task(peer._read_message())
        await asyncio.sleep(0)
        self.assertEqual(peer_budget.items_in_use, 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))

    async def test_version_verack_handshake_completes(self):
        await self.peer.send("version", encode_version(version(101)))
        self.peer.handshake.mark_local_version_sent()
        await self.peer.handle_message("version", encode_version(version(202)))
        self.assertEqual(self.peer.remote_version.nonce, 202)
        self.assertEqual(self.peer.handshake.local_verack_sent, True)
        self.assertEqual(len(self.writer.frames), 2)
        self.peer.handshake.receive_verack(b"")
        self.assertTrue(self.peer.connected)

    async def test_rejects_oversized_version_before_reading_payload(self):
        reader = asyncio.StreamReader()
        reader.feed_data(
            MAGIC + b"version" + bytes(5) + struct.pack("<I", 291) + bytes(4)
        )
        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(101)
        )
        with self.assertRaisesRegex(PeerProtocolError, "version payload exceeds"):
            await peer._read_message()
        self.assertEqual(len(reader._buffer), 0)

    async def test_rejects_wrong_control_payload_length_before_reading_body(self):
        for command, length in (("verack", 1), ("ping", 7), ("pong", 9)):
            with self.subTest(command=command, length=length):
                reader = asyncio.StreamReader()
                command_field = command.encode("ascii").ljust(12, b"\x00")
                reader.feed_data(
                    MAGIC + command_field + struct.pack("<I", length) + bytes(4)
                )
                peer = PeerConnection(
                    reader, FakeWriter(), magic=MAGIC, local_version=version(101)
                )
                with self.assertRaisesRegex(PeerProtocolError, "payload must be exactly"):
                    await peer._read_message()
                self.assertEqual(len(reader._buffer), 0)

    async def test_rejects_block_and_headers_over_limits_before_body_read(self):
        cases = (
            ("block", 1_000_001),
            ("headers", 3 + 2_000 * 81 + 1),
        )
        for command, length in cases:
            with self.subTest(command=command, length=length):
                reader = asyncio.StreamReader()
                command_field = command.encode("ascii").ljust(12, b"\x00")
                reader.feed_data(
                    MAGIC + command_field + struct.pack("<I", length) + bytes(4)
                )
                peer = PeerConnection(
                    reader, FakeWriter(), magic=MAGIC, local_version=version(101)
                )
                with self.assertRaisesRegex(PeerProtocolError, "command-specific limit"):
                    await peer._read_message()
                self.assertEqual(len(reader._buffer), 0)

    def test_accepts_exact_inventory_payload_ceiling(self):
        maximum = 3 + 50_000 * 36
        for command in ("inv", "getdata", "notfound"):
            with self.subTest(command=command):
                command_field = command.encode("ascii").ljust(12, b"\x00")
                _validate_control_payload_length(command_field, maximum)

    async def test_rejects_oversized_inventory_before_body_read(self):
        reader = asyncio.StreamReader()
        maximum = 3 + 50_000 * 36
        command_field = b"inv" + bytes(9)
        reader.feed_data(
            MAGIC + command_field + struct.pack("<I", maximum + 1) + bytes(4)
        )
        peer = PeerConnection(
            reader, FakeWriter(), magic=MAGIC, local_version=version(101)
        )
        with self.assertRaisesRegex(PeerProtocolError, "command-specific limit"):
            await peer._read_message()
        self.assertEqual(len(reader._buffer), 0)

    async def test_handshake_timeout_closes_peer_when_header_is_incomplete(self):
        reader = asyncio.StreamReader()
        writer = FakeWriter()
        reader.feed_data(b"\\x01\\x02\\x03")
        peer = PeerConnection(
            reader,
            writer,
            magic=MAGIC,
            local_version=version(101),
            handshake_timeout=0.02,
            idle_timeout=1,
        )

        with self.assertRaisesRegex(TimeoutError, "handshake timeout"):
            await peer.run()

        self.assertTrue(writer.closed)
        self.assertTrue(peer._closed)

    async def test_handshake_timeout_closes_peer_when_payload_is_incomplete(self):
        reader = asyncio.StreamReader()
        writer = FakeWriter()
        frame = encode_message(MAGIC, "version", encode_version(version(202)))
        reader.feed_data(frame[:24] + frame[24:26])
        peer = PeerConnection(
            reader,
            writer,
            magic=MAGIC,
            local_version=version(101),
            handshake_timeout=0.02,
            idle_timeout=1,
        )

        with self.assertRaisesRegex(TimeoutError, "handshake timeout"):
            await peer.run()

        self.assertTrue(writer.closed)
        self.assertTrue(peer._closed)

    async def test_rejects_application_message_before_handshake(self):
        with self.assertRaisesRegex(PeerProtocolError, "before handshake"):
            await self.peer.handle_message("ping", struct.pack("<Q", 7))

    async def test_ping_is_answered_with_same_nonce(self):
        self.peer.handshake.local_version_sent = True
        self.peer.handshake.remote_version = version(202)
        self.peer.handshake.local_verack_sent = True
        self.peer.handshake.remote_verack_received = True
        self.peer.handshake._refresh_complete()
        nonce = struct.pack("<Q", 0x123456789)
        await self.peer.handle_message("ping", nonce)
        self.assertEqual(
            self.writer.frames[-1],
            encode_message(MAGIC, "pong", nonce),
        )

    async def test_rejects_malformed_ping_and_pong(self):
        self.peer.handshake.local_version_sent = True
        self.peer.handshake.remote_version = version(202)
        self.peer.handshake.local_verack_sent = True
        self.peer.handshake.remote_verack_received = True
        self.peer.handshake._refresh_complete()
        with self.assertRaisesRegex(PeerProtocolError, "ping payload"):
            await self.peer.handle_message("ping", b"x")
        with self.assertRaisesRegex(PeerProtocolError, "pong payload"):
            await self.peer.handle_message("pong", b"x")

    async def test_rejects_unsupported_protocol_version(self):
        await self.peer.send("version", encode_version(version(101)))
        self.peer.handshake.mark_local_version_sent()
        self.peer.min_protocol_version = 2
        with self.assertRaisesRegex(PeerProtocolError, "unsupported"):
            await self.peer.handle_message("version", encode_version(version(202, protocol=1)))

    async def test_application_messages_are_forwarded_after_handshake(self):
        received = []
        self.peer.on_message = lambda command, payload: received.append((command, payload))
        self.peer.handshake.local_version_sent = True
        self.peer.handshake.remote_version = version(202)
        self.peer.handshake.local_verack_sent = True
        self.peer.handshake.remote_verack_received = True
        self.peer.handshake._refresh_complete()
        await self.peer.handle_message("headers", b"payload")
        self.assertEqual(received, [("headers", b"payload")])

    async def test_concurrent_close_callers_share_one_writer_teardown(self):
        class SlowCloseWriter(FakeWriter):
            def __init__(self):
                super().__init__()
                self.wait_started = asyncio.Event()
                self.allow_wait = asyncio.Event()
                self.wait_calls = 0

            async def wait_closed(self):
                self.wait_calls += 1
                self.wait_started.set()
                await self.allow_wait.wait()

        writer = SlowCloseWriter()
        peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(901)
        )
        first = asyncio.create_task(peer.close())
        await asyncio.wait_for(writer.wait_started.wait(), timeout=1)
        second = asyncio.create_task(peer.close())
        await asyncio.sleep(0)
        self.assertFalse(first.done())
        self.assertFalse(second.done())
        self.assertEqual(writer.wait_calls, 1)
        writer.allow_wait.set()
        await asyncio.wait_for(asyncio.gather(first, second), timeout=1)
        self.assertEqual(writer.wait_calls, 1)
        self.assertTrue(writer.closed)

    async def test_cancelled_close_caller_does_not_cancel_writer_teardown(self):
        class SlowCloseWriter(FakeWriter):
            def __init__(self):
                super().__init__()
                self.wait_started = asyncio.Event()
                self.allow_wait = asyncio.Event()
                self.wait_calls = 0

            async def wait_closed(self):
                self.wait_calls += 1
                self.wait_started.set()
                await self.allow_wait.wait()

        writer = SlowCloseWriter()
        peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(902)
        )
        first = asyncio.create_task(peer.close())
        await asyncio.wait_for(writer.wait_started.wait(), timeout=1)
        first.cancel()
        result = await asyncio.gather(first, return_exceptions=True)
        self.assertIsInstance(result[0], asyncio.CancelledError)
        self.assertFalse(peer._close_task.done())
        second = asyncio.create_task(peer.close())
        await asyncio.sleep(0)
        self.assertFalse(second.done())
        self.assertEqual(writer.wait_calls, 1)
        writer.allow_wait.set()
        await asyncio.wait_for(second, timeout=1)
        self.assertTrue(peer._close_task.done())
        self.assertEqual(writer.wait_calls, 1)

    async def test_task_creation_failure_does_not_retry_writer_close(self):
        class CountingWriter(FakeWriter):
            def __init__(self):
                super().__init__()
                self.close_calls = 0

            def close(self):
                self.close_calls += 1
                super().close()

        writer = CountingWriter()
        peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(903)
        )
        with patch(
            "src.blackroot_p2p_transport.asyncio.create_task",
            side_effect=RuntimeError("task creation failed"),
        ):
            with self.assertRaisesRegex(RuntimeError, "task creation failed"):
                await peer.close()
        self.assertEqual(writer.close_calls, 1)
        with self.assertRaisesRegex(RuntimeError, "previously failed"):
            await peer.close()
        self.assertEqual(writer.close_calls, 1)

    async def test_close_is_idempotent(self):
        await self.peer.close()
        await self.peer.close()
        self.assertTrue(self.writer.closed)


    async def test_send_cancellation_while_waiting_for_lock_releases_only_its_reservation(self):
        writer = BlockingWriter()
        peer_budget = ResourceBudget(max_items=2, max_bytes=128, name="peer-send")
        node_budget = ResourceBudget(max_items=2, max_bytes=128, name="node-send")
        peer = PeerConnection(
            asyncio.StreamReader(), writer, magic=MAGIC, local_version=version(308),
            send_resource_budgets=(peer_budget, node_budget),
        )

        first = asyncio.create_task(peer.send("ping", b"12345678"))
        await writer.drain_started.wait()
        second = asyncio.create_task(peer.send("ping", b"abcdefgh"))
        await asyncio.sleep(0)

        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (2, 64))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (2, 64))

        second.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await second

        # The first send still owns its reservation while drain is blocked.
        self.assertFalse(writer.closed)
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (1, 32))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (1, 32))

        writer.release_drain.set()
        await first
        self.assertEqual((peer_budget.items_in_use, peer_budget.bytes_in_use), (0, 0))
        self.assertEqual((node_budget.items_in_use, node_budget.bytes_in_use), (0, 0))


if __name__ == "__main__":
    unittest.main()
