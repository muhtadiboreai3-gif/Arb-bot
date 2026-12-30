import unittest

import arb_alert_bot as bot


class CexWatchlistPriorityTests(unittest.TestCase):
    def setUp(self):
        self.old = (
            bot.CEX_CEX_WATCHLIST,
            bot.CEX_CEX_MIN_NET_PCT,
            bot.CEX_CEX_MAX_PAIRS,
            bot.EXTRA_COST,
        )
        bot.CEX_CEX_WATCHLIST = {"ZEC"}
        bot.CEX_CEX_MIN_NET_PCT = 0.0
        bot.CEX_CEX_MAX_PAIRS = 10
        bot.EXTRA_COST = 0.0

    def tearDown(self):
        (
            bot.CEX_CEX_WATCHLIST,
            bot.CEX_CEX_MIN_NET_PCT,
            bot.CEX_CEX_MAX_PAIRS,
            bot.EXTRA_COST,
        ) = self.old

    def test_watchlist_candidates_are_prioritized_without_bypassing_net_filter(self):
        books = {
            "bingx": {
                "ZEC": (9.8, 10.0, 0, 0, "ZEC/USDT"),
                "ALT": (8.0, 10.0, 0, 0, "ALT/USDT"),
            },
            "mexc": {
                "ZEC": (10.5, 10.6, 0, 0, "ZEC/USDT"),
                "ALT": (12.5, 12.6, 0, 0, "ALT/USDT"),
            },
        }
        candidates = bot.cex_cex_candidates(books)
        self.assertGreaterEqual(len(candidates), 2)
        self.assertEqual(candidates[0]["symbol"], "ZEC")
        self.assertEqual(candidates[0]["watchlist_priority"], 1)
        self.assertTrue(all(row["ticker_net_pct"] >= bot.CEX_CEX_MIN_NET_PCT for row in candidates))

    def test_default_watchlist_contains_user_symbols(self):
        expected = {"MAGMA", "CUDIS", "BANANA", "ZEC", "BRETT", "CETUS", "RIVER", "METIS", "ZKP", "DEXDATA", "HEFE", "ZM"}
        self.assertTrue(expected.issubset(bot.DEFAULT_CEX_CEX_WATCHLIST.split()))


if __name__ == "__main__":
    unittest.main()
