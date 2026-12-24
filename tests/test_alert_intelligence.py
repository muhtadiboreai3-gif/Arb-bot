import unittest

from alert_intelligence import format_scan_diagnostic, select_triangular_alerts


class AlertIntelligenceTests(unittest.TestCase):
    def test_triangular_lead_is_explicitly_unconfirmed_and_cooldown_applies(self):
        leads = [{
            "exchange": "binance",
            "route": ["ETH/USDT", "BTC/ETH", "BTC/USDT"],
            "net_pct_ticker_estimate": 0.42,
        }]
        selected = select_triangular_alerts(leads, {}, 1000, cooldown_minutes=30)
        self.assertEqual(len(selected), 1)
        self.assertIn("غير مؤكد", selected[0]["message"])
        self.assertIn("0.420%", selected[0]["message"])
        state = {selected[0]["key"]: 1000}
        self.assertEqual(select_triangular_alerts(leads, state, 1100, cooldown_minutes=30), [])
        self.assertEqual(len(select_triangular_alerts(leads, state, 3000, cooldown_minutes=30)), 1)

    def test_diagnostic_reports_scan_and_rejection_counts(self):
        message = format_scan_diagnostic({
            "symbols": 250, "dex_results_processed": 90, "dex_queries_planned": 100,
            "dex_queries_deferred": 10, "dex_lookup_failures": 2, "pools": 12,
            "checked": 8, "orderbooks_succeeded": 7, "orderbooks_requested": 9,
            "candidates": 2, "quote_confirmed": 0, "cex_cex_candidates": 4,
            "cex_cex_confirmed": 0, "triangular_ticker_leads": 3,
            "pool_filter_rejected": 5, "identity_rejected": 1, "depth_rejected": 2,
            "spread_rejected": 1, "network_rejected": 0,
        })
        self.assertIn("250", message)
        self.assertIn("90/100", message)
        self.assertIn("لا توجد حالياً فرصة مؤكدة", message)


if __name__ == "__main__":
    unittest.main()
