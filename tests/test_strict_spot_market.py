import unittest
from arb_alert_bot import is_spot_market


class StrictSpotMarketTests(unittest.TestCase):
    def test_explicit_spot_market_is_accepted(self):
        self.assertTrue(is_spot_market({"spot": True, "type": "spot", "active": True}, "ABC/USDT"))

    def test_unknown_spot_metadata_is_rejected(self):
        self.assertFalse(is_spot_market({"type": None, "active": True}, "ABC/USDT"))
        self.assertFalse(is_spot_market({"active": True}, "ABC/USDT"))

    def test_explicit_spot_type_without_boolean_flag_is_accepted(self):
        self.assertTrue(is_spot_market({"type": "spot", "active": True}, "ABC/USDT"))

    def test_explicit_false_flag_and_derivative_types_are_rejected(self):
        self.assertFalse(is_spot_market({"spot": False, "type": "spot"}, "ABC/USDT"))
        self.assertFalse(is_spot_market({"spot": True, "type": "swap"}, "ABC/USDT"))
        self.assertFalse(is_spot_market({"type": "future"}, "ABC/USDT"))

    def test_derivatives_and_inactive_markets_are_rejected(self):
        self.assertFalse(is_spot_market({"spot": False, "type": "swap"}, "ABC/USDT:USDT"))
        self.assertFalse(is_spot_market({"spot": True, "type": "spot", "active": False}, "ABC/USDT"))

    def test_colon_symbol_is_rejected_even_if_mislabeled(self):
        self.assertFalse(is_spot_market({"spot": True, "type": "spot"}, "ABC/USDT:USDT"))


if __name__ == "__main__":
    unittest.main()
