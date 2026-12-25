import unittest

from p2p_army import find_cross_market_spreads, format_p2p_alert


class P2PSpreadTests(unittest.TestCase):
    def test_cross_market_spread_uses_sell_ad_then_buy_ad(self):
        sells = [{"market":"binance","price":49.0,"fiat_capacity":1000,"updated_at":100,"asset":"USDT","fiat":"EGP"}]
        buys = [{"market":"bybit","price":50.0,"fiat_capacity":800,"updated_at":100,"asset":"USDT","fiat":"EGP"}]
        rows = find_cross_market_spreads(sells, buys, 1.0)
        self.assertEqual(len(rows), 1)
        self.assertAlmostEqual(rows[0]["gross_spread_pct"], (50/49-1)*100)
        self.assertEqual(rows[0]["matched_fiat_capacity"], 800)

    def test_same_market_is_not_cross_market(self):
        row = {"market":"binance","price":50,"fiat_capacity":100,"updated_at":100}
        self.assertEqual(find_cross_market_spreads([row], [row], 0), [])

    def test_alert_discloses_non_execution_costs(self):
        msg = format_p2p_alert({"asset":"USDT","fiat":"EGP","buy_market":"binance","sell_market":"bybit","buy_price":49,"sell_price":50,"gross_spread_pct":2.04})
        self.assertIn("PAPER", msg)
        self.assertIn("ليست فرصة Spot", msg)


if __name__ == "__main__":
    unittest.main()
