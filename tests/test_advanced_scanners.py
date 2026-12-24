import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from advanced_scanners import triangular_ticker_leads


class TriangularDiscoveryTests(unittest.TestCase):
    def test_finds_three_leg_cycle_and_accounts_for_fees(self):
        books = {
            "alpha": {
                "AAA": (2.0, 2.01, 100000, 1.0, "AAA/USDT"),
                "BBB": (1.0, 1.01, 100000, 1.0, "BBB/AAA"),
                "BBBQ": (2.131605, 2.14, 100000, 1.0, "BBB/USDT"),
            }
        }
        leads = triangular_ticker_leads(
            books, {"USDT"}, {"alpha": 0.0}, minimum_net_pct=0.0
        )
        self.assertTrue(leads)
        self.assertEqual(leads[0]["classification"], "ticker_lead_unconfirmed")
        self.assertAlmostEqual(leads[0]["net_pct_ticker_estimate"], 5.0, places=6)

    def test_does_not_mix_exchanges_or_accept_derivative_pairs(self):
        books = {
            "alpha": {
                "AAA": (2.0, 2.01, 1, 1, "AAA/USDT"),
                "BBB": (1.0, 1.01, 1, 1, "BBB/AAA"),
            },
            "beta": {
                "BBB": (4.2, 4.21, 1, 1, "BBB/USDT:USDT"),
            },
        }
        self.assertEqual(triangular_ticker_leads(books, {"USDT"}), [])

    def test_minimum_threshold_filters_unprofitable_cycles(self):
        books = {"alpha": {
            "AAA": (2.0, 2.01, 1, 1, "AAA/USDT"),
            "BBB": (1.0, 1.01, 1, 1, "BBB/AAA"),
            # The ask must be high enough to make both cycle directions
            # unprofitable; 1.91 accidentally created a reverse 4.7% lead.
            "BBBQ": (1.8, 2.2, 1, 1, "BBB/USDT"),
        }}
        self.assertEqual(
            triangular_ticker_leads(books, {"USDT"}, {"alpha": 0}, minimum_net_pct=1),
            [],
        )


if __name__ == "__main__":
    unittest.main()
