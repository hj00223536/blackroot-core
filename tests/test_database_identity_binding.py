import unittest

from src.blackroot_database_identity import DatabaseIdentityBinding


class DatabaseIdentityBindingTests(unittest.TestCase):
    def setUp(self):
        self.binding = DatabaseIdentityBinding(
            schema_version=6,
            network_id=bytes.fromhex("00" * 31 + "01"),
            message_magic=bytes.fromhex("b2a1c3d4"),
            protocol_version=1,
            genesis_hash=bytes.fromhex("11" * 32),
            pow_limit=int("00" * 4 + "ff" * 28, 16),
        )

    def test_metadata_round_trip_is_canonical(self):
        metadata = self.binding.to_metadata()
        self.assertEqual(DatabaseIdentityBinding.from_metadata(metadata), self.binding)

    def test_each_identity_field_mismatch_is_rejected(self):
        changes = {
            "schema_version": 7,
            "network_id": bytes.fromhex("00" * 31 + "02"),
            "message_magic": bytes.fromhex("b2a1c3d5"),
            "protocol_version": 2,
            "genesis_hash": bytes.fromhex("22" * 32),
            "pow_limit": self.binding.pow_limit - 1,
        }
        for field, value in changes.items():
            with self.subTest(field=field):
                actual = DatabaseIdentityBinding(
                    **{**self.binding.__dict__, field: value}
                )
                with self.assertRaisesRegex(RuntimeError, field):
                    self.binding.require_match(actual)

    def test_missing_and_unknown_metadata_are_rejected(self):
        metadata = self.binding.to_metadata()
        with self.assertRaisesRegex(ValueError, "keys mismatch"):
            DatabaseIdentityBinding.from_metadata({k: v for k, v in metadata.items() if k != "genesis_hash"})
        with self.assertRaisesRegex(ValueError, "keys mismatch"):
            DatabaseIdentityBinding.from_metadata({**metadata, "legacy_network_name": "local"})

    def test_noncanonical_hex_and_decimal_are_rejected(self):
        metadata = self.binding.to_metadata()
        bad_hex = dict(metadata, network_id=metadata["network_id"].upper())
        with self.assertRaisesRegex(ValueError, "network_id"):
            DatabaseIdentityBinding.from_metadata(bad_hex)
        bad_decimal = dict(metadata, protocol_version="01")
        with self.assertRaisesRegex(ValueError, "protocol_version"):
            DatabaseIdentityBinding.from_metadata(bad_decimal)

    def test_invalid_ranges_and_types_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "schema_version"):
            DatabaseIdentityBinding(0, bytes(32), bytes(4), 1, bytes(32), 1)
        with self.assertRaisesRegex(ValueError, "network_id"):
            DatabaseIdentityBinding(1, "0" * 32, bytes(4), 1, bytes(32), 1)
        with self.assertRaisesRegex(ValueError, "pow_limit"):
            DatabaseIdentityBinding(1, bytes(32), bytes(4), 1, bytes(32), 0)


if __name__ == "__main__":
    unittest.main()
