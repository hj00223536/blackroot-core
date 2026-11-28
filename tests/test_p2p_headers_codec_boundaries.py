import unittest

from src.blackroot_chain import BlockHeader
from src.blackroot_p2p_headers import (
    MAX_HEADERS_PER_MESSAGE,
    decode_headers,
    encode_headers,
)


class HeadersCodecBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.header = BlockHeader(
            version=1,
            prev_hash=bytes.fromhex("11" * 32),
            merkle_root=bytes.fromhex("22" * 32),
            timestamp=1_800_000_000,
            bits=0x207FFFFF,
            nonce=7,
        )

    def test_round_trip_one_header(self):
        payload = encode_headers([self.header])
        self.assertEqual(decode_headers(payload), [self.header])

    def test_rejects_truncated_header_entry(self):
        payload = encode_headers([self.header])
        with self.assertRaisesRegex(ValueError, "truncated"):
            decode_headers(payload[:-1])

    def test_rejects_nonzero_transaction_count(self):
        payload = bytearray(encode_headers([self.header]))
        payload[-1] = 1
        with self.assertRaisesRegex(ValueError, "transaction count"):
            decode_headers(bytes(payload))

    def test_rejects_trailing_bytes(self):
        payload = encode_headers([self.header])
        with self.assertRaisesRegex(ValueError, "trailing"):
            decode_headers(payload + b"\\x00")

    def test_rejects_noncanonical_count(self):
        # One is encoded using the forbidden three-byte CompactSize form.
        payload = b"\\xfd\\x01\\x00"
        with self.assertRaisesRegex(ValueError, "non-canonical"):
            decode_headers(payload)

    def test_rejects_count_above_protocol_limit_before_entries(self):
        count = MAX_HEADERS_PER_MESSAGE + 1
        payload = b"\\xfd" + count.to_bytes(2, "little")
        with self.assertRaisesRegex(ValueError, "configured header limit"):
            decode_headers(payload)

    def test_rejects_encoder_over_limit(self):
        with self.assertRaisesRegex(ValueError, "configured header limit"):
            encode_headers([self.header] * (MAX_HEADERS_PER_MESSAGE + 1))


if __name__ == "__main__":
    unittest.main()
