import unittest
from types import SimpleNamespace
from unittest.mock import Mock
import scan

def exchange(name, markets):
    return SimpleNamespace(id=name, markets=markets)

class CexCexPaperTests(unittest.TestCase):
    def setUp(self):
        self.old = (scan.MIN_CEX_QUOTE_VOL, scan.MIN_CEX_ARB_PCT, scan.CEX_CEX_SIZE_USD)
        scan.MIN_CEX_QUOTE_VOL, scan.MIN_CEX_ARB_PCT, scan.CEX_CEX_SIZE_USD = 0, 0.1, 100

    def tearDown(self):
        scan.MIN_CEX_QUOTE_VOL, scan.MIN_CEX_ARB_PCT, scan.CEX_CEX_SIZE_USD = self.old

    def test_missing_and_zero_volume_are_not_filtered(self):
        markets = {"X/USDT": {"spot": True, "active": True, "taker": 0.001}}
        ex = {"a": exchange("a", markets), "b": exchange("b", markets)}
        prices = {"a": {"X/USDT": {"bid": 9.8, "ask": 10, "quoteVolume": None}},
                  "b": {"X/USDT": {"bid": 10.5, "ask": 10.6, "quoteVolume": 0}}}
        self.assertTrue(scan.cex_cex_candidates(ex, prices))

    def test_derivative_market_is_excluded(self):
        ex = {"a": exchange("a", {"X/USDT": {"spot": False, "type": "swap"}}),
              "b": exchange("b", {"X/USDT": {"spot": True, "active": True}})}
        prices = {"a": {"X/USDT": {"bid": 11, "ask": 11.1}},
                  "b": {"X/USDT": {"bid": 10, "ask": 10.1}}}
        self.assertEqual(scan.cex_cex_candidates(ex, prices), [])

    def test_all_cross_exchange_directions_are_considered(self):
        markets = {"X/USDT": {"spot": True, "active": True, "taker": 0.001}}
        ex = {name: exchange(name, markets) for name in ("a", "b", "c")}
        prices = {"a": {"X/USDT": {"bid": 9.8, "ask": 10}},
                  "b": {"X/USDT": {"bid": 10.5, "ask": 10.6}},
                  "c": {"X/USDT": {"bid": 10.2, "ask": 10.3}}}
        pairs = {(x["buy_ex"], x["sell_ex"]) for x in scan.cex_cex_candidates(ex, prices)}
        self.assertIn(("a", "b"), pairs)
        self.assertIn(("a", "c"), pairs)

    def test_depth_requires_full_buy_budget_and_same_sell_quantity(self):
        self.assertIsNone(scan._buy_book_fill([[10, 1]], 100))
        self.assertIsNone(scan._sell_book_fill([[10, 1]], 2))
        bought = scan._buy_book_fill([[10, 20]], 100)
        self.assertAlmostEqual(bought[0], 10)
        self.assertAlmostEqual(scan._sell_book_fill([[11, 10]], bought[0]), 110)

    def test_taker_fees_reduce_net_profit(self):
        ma = {"X/USDT": {"spot": True, "active": True, "taker": 0.001}}
        mb = {"X/USDT": {"spot": True, "active": True, "taker": 0.002}}
        ex = {"a": exchange("a", ma), "b": exchange("b", mb)}
        stamp = int(__import__("time").time() * 1000)
        ex["a"].fetch_order_book = Mock(return_value={"timestamp": stamp, "asks": [[10, 20]], "bids": [[9.9, 20]]})
        ex["b"].fetch_order_book = Mock(return_value={"timestamp": stamp, "asks": [[10.6, 20]], "bids": [[10.5, 20]]})
        prices = {"a": {"X/USDT": {"bid": 9.9, "ask": 10}},
                  "b": {"X/USDT": {"bid": 10.5, "ask": 10.6}}}
        rows = scan.confirm_cex_cex(ex, prices)
        self.assertTrue(rows)
        self.assertLess(rows[0]["net_pct"], rows[0]["gross_pct"])

    def test_asset_dedup_key_is_shared_across_route_types(self):
        self.assertEqual(scan.asset_alert_key("ZIL/USDT"), scan.asset_alert_key("zil"))
        self.assertEqual(scan.asset_alert_key("ZIL"), "ASSET|ZIL")
        self.assertFalse(scan.FUNDING_ENABLED)

    def test_cex_cex_keeps_only_highest_net_usd_route_per_asset(self):
        rows = [
            {"symbol": "ZIL/USDT", "net_usd": 1.0, "net_pct": 1.0, "buy_ex": "a", "sell_ex": "b", "min_volume": None, "suspicious": False},
            {"symbol": "ZIL/USDT", "net_usd": 2.0, "net_pct": 2.0, "buy_ex": "c", "sell_ex": "d", "min_volume": None, "suspicious": False},
        ]
        message, pending = scan.format_cex_sections(rows, [], {}, 1000)
        self.assertEqual(len(pending), 1)
        self.assertIn("شراء c", message)
        self.assertIn("حداثة الدفتر: شراء=unknown، بيع=unknown", message)
        self.assertNotIn("شراء a", message)

    def test_global_best_net_usd_route_wins_across_dex_and_cex(self):
        dex_rows = [
            ["t", "a", "bsc", "ZIL", "DEX->CEX", 3.0, "0xabc"],
            ["t", "b", "base", "ZIL", "CEX->DEX", 2.0, "0xdef"],
        ]
        cex_rows = [
            {"symbol": "ZIL/USDT", "net_usd": 4.0, "net_pct": 4.0, "buy_ex": "a", "sell_ex": "b", "min_volume": None, "suspicious": False},
        ]
        dex_best, cex_best, suppressed, dust = scan.select_best_routes_per_asset(dex_rows, cex_rows)
        self.assertEqual(dex_best, [])
        self.assertEqual(len(cex_best), 1)
        self.assertEqual(cex_best[0]["net_usd"], 4.0)
        self.assertEqual(suppressed, 2)  # one losing DEX route plus the DEX winner beaten by CEX
        self.assertEqual(dust, 0)


    def test_symbol_normalization_and_cross_strategy_deduplication(self):
        self.assertEqual(scan.normalize_asset_symbol(" zil/usdt "), "ZIL")
        self.assertEqual(scan.normalize_asset_symbol("ZIL/USDT:USDT"), "ZIL")
        dex_rows = [
            ["t", "a", "bsc", "ZIL", "DEX->CEX", 2.0, "0xabc"],
            ["t", "b", "base", " zil ", "CEX->DEX", 3.0, "0xdef"],
        ]
        cex_rows = [
            {"symbol": "ZIL/USDT", "net_usd": 4.0, "net_pct": 4.0, "buy_ex": "a", "sell_ex": "b", "min_volume": None, "suspicious": False},
            {"symbol": "ZIL/USDT", "net_usd": 3.0, "net_pct": 3.0, "buy_ex": "c", "sell_ex": "d", "min_volume": None, "suspicious": False},
        ]
        dex_best, cex_best, suppressed, _ = scan.select_best_routes_per_asset(dex_rows, cex_rows)
        self.assertEqual(dex_best, [])
        self.assertEqual(len(cex_best), 1)
        self.assertEqual(cex_best[0]["net_usd"], 4.0)
        self.assertEqual(suppressed, 3)

    def test_unusually_large_cex_profit_is_flagged_for_manual_review(self):
        self.assertGreater(scan.MAX_PLAUSIBLE_CEX_NET_PCT, scan.MIN_CEX_ARB_PCT)
        self.assertEqual(scan.MAX_PLAUSIBLE_CEX_NET_PCT, 10.0)

    def test_gate_is_not_in_default_exchange_allowlist(self):
        import agent
        self.assertNotIn("gate", agent.CEXES)
        self.assertNotIn("gateio", agent.CEXES)

if __name__ == "__main__":
    unittest.main()
