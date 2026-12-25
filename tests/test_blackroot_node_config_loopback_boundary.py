"""Regression tests for the local-only node listener and peer boundaries."""

import unittest

from src.blackroot_node import parse_connect_endpoint
from src.blackroot_node_config import TestnetConfig


class TestnetConfigLoopbackBoundaryTests(unittest.TestCase):
    def setUp(self):
        # These methods depend only on the explicit address policy, not on
        # genesis or network identity fields.
        self.config = object.__new__(TestnetConfig)

    def test_accepts_ipv4_loopback(self):
        self.assertEqual(self.config.validate_bind_host("127.0.0.1"), "127.0.0.1")
        self.assertEqual(self.config.validate_bind_host("127.255.255.254"), "127.255.255.254")

    def test_accepts_ipv6_loopback(self):
        self.assertEqual(self.config.validate_bind_host("::1"), "::1")

    def test_rejects_public_and_non_loopback_addresses(self):
        for host in ("0.0.0.0", "192.0.2.1", "8.8.8.8", "::", "2001:4860:4860::8888"):
            with self.subTest(host=host):
                with self.assertRaisesRegex(ValueError, "loopback"):
                    self.config.validate_bind_host(host)

    def test_rejects_hostnames_including_localhost_alias(self):
        for host in ("localhost", "example.com", "127.0.0.1.example"):
            with self.subTest(host=host):
                with self.assertRaisesRegex(ValueError, "literal loopback IP"):
                    self.config.validate_bind_host(host)

    def test_rejects_empty_or_non_text_hosts(self):
        for host in ("", None, 127001):
            with self.subTest(host=host):
                with self.assertRaisesRegex(ValueError, "non-empty text"):
                    self.config.validate_bind_host(host)

    def test_peer_endpoint_accepts_ipv4_and_bracketed_ipv6_loopback(self):
        self.assertEqual(
            parse_connect_endpoint("127.0.0.1:18444", self.config),
            ("127.0.0.1", 18444),
        )
        self.assertEqual(
            parse_connect_endpoint("[::1]:18445", self.config),
            ("::1", 18445),
        )

    def test_peer_endpoint_rejects_non_loopback_hosts(self):
        for endpoint in ("8.8.8.8:8333", "0.0.0.0:18444", "example.com:18444"):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    parse_connect_endpoint(endpoint, self.config)

    def test_peer_endpoint_rejects_malformed_ports_and_ipv6_syntax(self):
        for endpoint in (
            "127.0.0.1:0",
            "127.0.0.1:65536",
            "127.0.0.1:not-a-port",
            "127.0.0.1",
            "::1:18444",
            "[::1]18444",
            "[::1]:",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    parse_connect_endpoint(endpoint, self.config)


if __name__ == "__main__":
    unittest.main()
