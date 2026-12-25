"""Regression tests for the local-only node listener boundary."""

import unittest

from src.blackroot_node_config import TestnetConfig


class TestnetConfigLoopbackBoundaryTests(unittest.TestCase):
    def setUp(self):
        # validate_bind_host is intentionally independent of the other
        # configuration fields; construct a minimal instance without inventing
        # a network identity or genesis configuration.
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


if __name__ == "__main__":
    unittest.main()
