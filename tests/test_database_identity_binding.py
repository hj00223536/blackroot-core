"""Tests for canonical persistent database identity metadata."""
import unittest

from src.blackroot_database_identity import DatabaseIdentityBinding


class DatabaseIdentityBindingTests(unittest.TestCase):
    def setUp(self):
        self.binding = DatabaseIdentityBinding(
            schema_version=6,
            network_id=bytes.fromhex("01" * 32),
            message_magic=bytes.fromhex("a1b2c3d4"),
            protocol_version=2,
            genesis_hash=bytes.fromhex("23" * 32),
            pow_limit=(1 << 240) - 1,
        )

    def test_metadata_round_trip_is_exact(self):
        self.assertEqual(
            DatabaseIdentityBinding.from_metadata(self.binding.to_metadata()),
            self.binding,
        )

    def test_each_identity_field_mismatch_is_reported(self):
        variants = (
            DatabaseIdentityBinding(7, self.binding.network_id, self.binding.message_magic,
                                    self.binding.protocol_version, self.binding.genesis_hash,
                                    self.binding.pow_limit),
            DatabaseIdentityBinding(6, bytes.fromhex("02" * 32), self.binding.message_magic,
                                    2, self.binding.genesis_hash, self.binding.pow_limit),
            DatabaseIdentityBinding(6, self.binding.network_id, b"diff", 2,
                                    self.binding.genesis_hash, self.binding.pow_limit),
            DatabaseIdentityBinding(6, self.binding.network_id, self.binding.message_magic,
                                    3, self.binding.genesis_hash, self.binding.pow_limit),
            DatabaseIdentityBinding(6, self.binding.network_id, self.binding.message_magic,
                                    2, bytes.fromhex("24" * 32), self.binding.pow_limit),
            DatabaseIdentityBinding(6, self.binding.network_id, self.binding.message_magic,
                                    2, self.binding.genesis_hash, self.binding.pow_limit - 1),
        )
        for candidate in variants:
            with self.subTest(candidate=candidate):
                with self.assertRaisesRegex(RuntimeError, "identity mismatch"):
                    self.binding.require_match(candidate)

    def test_missing_or_unknown_metadata_keys_rejected(self):
        metadata = self.binding.to_metadata()
        with self.assertRaisesRegex(ValueError, "keys mismatch"):
            DatabaseIdentityBinding.from_metadata({k: v for k, v in metadata.items()
                                                   if k != "network_id"})
        with self.assertRaisesRegex(ValueError, "keys mismatch"):
            DatabaseIdentityBinding.from_metadata({**metadata, "alias": "x"})

    def test_noncanonical_hex_and_decimal_rejected(self):
        for field, value in (("network_id", "AA" * 32),
                             ("message_magic", "A1B2C3D4"),
                             ("genesis_hash", "0x" + "23" * 32),
                             ("pow_limit_be", "ff"),
                             ("schema_version", "06"),
                             ("protocol_version", "+2")):
            metadata = self.binding.to_metadata()
            metadata[field] = value
            with self.subTest(field=field):
                with self.assertRaises(ValueError):
                    DatabaseIdentityBinding.from_metadata(metadata)

    def test_invalid_ranges_and_types_rejected(self):
        invalid = (
            {"schema_version": 0},
            {"schema_version": True},
            {"network_id": bytearray(32)},
            {"message_magic": b"123"},
            {"protocol_version": 0},
            {"genesis_hash": bytes(31)},
            {"pow_limit": 0},
            {"pow_limit": 1 << 256},
        )
        values = {
            "schema_version": 6, "network_id": bytes(32), "message_magic": b"1234",
            "protocol_version": 2, "genesis_hash": bytes(32), "pow_limit": 1,
        }
        for change in invalid:
            with self.subTest(change=change):
                with self.assertRaises((TypeError, ValueError)):
                    DatabaseIdentityBinding(**(values | change))


if __name__ == "__main__":
    unittest.main()
