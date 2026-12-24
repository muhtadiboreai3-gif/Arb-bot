import unittest
from unittest.mock import patch

# Importing the full scanner has no network side effects.
import arb_alert_bot


class SpotExchangeCoverageTests(unittest.TestCase):
    def test_defaults_include_additional_spot_venues_and_exclude_gate(self):
        self.assertIn("bitget", arb_alert_bot.EXCHANGES)
        self.assertIn("mexc", arb_alert_bot.EXCHANGES)
        self.assertIn("htx", arb_alert_bot.EXCHANGES)
        self.assertNotIn("gate", arb_alert_bot.EXCHANGES)
        self.assertNotIn("gateio", arb_alert_bot.EXCHANGES)

    def test_gate_is_removed_even_when_explicitly_configured(self):
        self.assertEqual(
            arb_alert_bot.configured_exchanges("binance,gate,gateio,bitget"),
            ["binance", "bitget"],
        )


if __name__ == "__main__":
    unittest.main()
