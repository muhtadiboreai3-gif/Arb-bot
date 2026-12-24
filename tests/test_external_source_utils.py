import unittest

from external_source_utils import contains_disabled_exchange, parse_genesis_rows


class GenesisFeedTests(unittest.TestCase):
    def test_rejects_gate_on_either_side(self):
        self.assertTrue(contains_disabled_exchange({"exchange_buy": "Gate.io", "exchange_sell": "Binance"}))
        self.assertTrue(contains_disabled_exchange({"exchange": "gateio"}))
        self.assertFalse(contains_disabled_exchange({"exchange_buy": "ByBit", "exchange_sell": "OKX"}))

    def test_parses_only_valid_success_envelope_and_filters_gate(self):
        payload = {
            "success": True,
            "meta": {"updated_at": 123},
            "data": [
                {"coin": "PEPE", "exchange_buy": "ByBit", "exchange_sell": "OKX", "spread_pct": 1.2},
                {"coin": "DOGE", "exchange_buy": "Gate", "exchange_sell": "Binance", "spread_pct": 9.0},
                {"coin": "??", "exchange_buy": "Binance", "exchange_sell": "OKX"},
            ],
        }
        symbols, rows, rejected = parse_genesis_rows(payload)
        self.assertEqual(symbols, {"PEPE"})
        self.assertEqual(len(rows), 1)
        self.assertEqual(rejected, 1)
        self.assertEqual(rows[0]["updated_at"], 123)

    def test_rejects_error_or_unexpected_payload(self):
        self.assertEqual(parse_genesis_rows({"success": False, "data": []}), (set(), [], 0))
        self.assertEqual(parse_genesis_rows({"success": True, "data": {}}), (set(), [], 0))


if __name__ == "__main__":
    unittest.main()
