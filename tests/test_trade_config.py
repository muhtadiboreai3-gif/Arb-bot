import unittest
from unittest.mock import patch
from trade_config import resolve_trade_mode

class TradeModeTests(unittest.TestCase):
    def test_fixed_five(self):
        self.assertEqual(resolve_trade_mode("FIXED", "5"), ("FIXED", (5.0,)))

    def test_fixed_ten(self):
        self.assertEqual(resolve_trade_mode("FIXED", "10"), ("FIXED", (10.0,)))

    def test_auto_checks_both_sizes(self):
        self.assertEqual(resolve_trade_mode("AUTO"), ("AUTO", (5.0, 10.0)))

    def test_monitor_has_no_simulated_size(self):
        self.assertEqual(resolve_trade_mode("MONITOR"), ("MONITOR", ()))

    def test_rejects_zero_fixed_size(self):
        with self.assertRaises(ValueError):
            resolve_trade_mode("FIXED", "0")

    def test_rejects_unknown_mode(self):
        with self.assertRaises(ValueError):
            resolve_trade_mode("REAL_TRADING", "10")

if __name__ == "__main__":
    unittest.main()
