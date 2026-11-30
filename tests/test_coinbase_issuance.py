import unittest

from src.blackroot_monetary import actual_coinbase_issuance


class ActualCoinbaseIssuanceTests(unittest.TestCase):
    def test_full_subsidy_claim_with_fees(self):
        self.assertEqual(actual_coinbase_issuance(1_010, 10, 1_000), 1_000)

    def test_partial_subsidy_claim(self):
        self.assertEqual(actual_coinbase_issuance(760, 10, 1_000), 750)

    def test_zero_coinbase_outputs_with_fees(self):
        self.assertEqual(actual_coinbase_issuance(0, 10, 1_000), 0)

    def test_coinbase_claim_equal_to_fees_has_zero_new_issuance(self):
        self.assertEqual(actual_coinbase_issuance(10, 10, 1_000), 0)

    def test_coinbase_claim_below_fees_has_zero_net_issuance(self):
        self.assertEqual(actual_coinbase_issuance(7, 10, 1_000), 0)

    def test_zero_subsidy_height_can_claim_fees_only(self):
        self.assertEqual(actual_coinbase_issuance(25, 25, 0), 0)

    def test_zero_subsidy_height_rejects_new_issuance(self):
        with self.assertRaisesRegex(ValueError, "exceed"):
            actual_coinbase_issuance(26, 25, 0)

    def test_coinbase_over_budget_plus_fees_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "exceed"):
            actual_coinbase_issuance(1_011, 10, 1_000)

    def test_rejects_negative_or_non_integer_inputs(self):
        invalid_cases = (
            (-1, 0, 0),
            (0, -1, 0),
            (0, 0, -1),
            (True, 0, 0),
            (0, False, 0),
            (0, 0, 1.5),
            ("1", 0, 0),
        )
        for values in invalid_cases:
            with self.subTest(values=values):
                with self.assertRaisesRegex(ValueError, "non-negative integers"):
                    actual_coinbase_issuance(*values)


if __name__ == "__main__":
    unittest.main()
