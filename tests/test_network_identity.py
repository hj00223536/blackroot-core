import unittest

from src.blackroot_network_identity import NetworkIdentity


class NetworkIdentityTests(unittest.TestCase):
    def test_round_trip_exactly_32_bytes(self):
        raw = bytes(range(32))
        identity = NetworkIdentity(raw)
        self.assertEqual(identity.value, raw)
        self.assertEqual(identity.to_hex(), raw.hex())
        self.assertEqual(NetworkIdentity.from_hex(raw.hex()), identity)

    def test_rejects_wrong_byte_lengths_and_types(self):
        for invalid in (b"", bytes(31), bytes(33), bytearray(32), "00" * 32, None):
            with self.subTest(value=repr(invalid)), self.assertRaises(ValueError):
                NetworkIdentity(invalid)

    def test_hex_parser_rejects_noncanonical_encodings(self):
        valid = "ab" * 32
        invalid = (
            "ab" * 31,
            "ab" * 33,
            "AB" * 32,
            "0x" + valid,
            " " + valid,
            valid + "\n",
            "g" + valid[1:],
        )
        for encoded in invalid:
            with self.subTest(encoded=repr(encoded)), self.assertRaises(ValueError):
                NetworkIdentity.from_hex(encoded)

    def test_identity_is_immutable(self):
        identity = NetworkIdentity(bytes(32))
        with self.assertRaises(AttributeError):
            identity.value = bytes([1]) * 32


if __name__ == "__main__":
    unittest.main()
