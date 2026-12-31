import unittest
import arb_alert_bot


class RouteNetworkGateTests(unittest.TestCase):
    def test_dex_to_cex_requires_confirmed_deposit(self):
        base = {"network_confirmed": True, "deposit_open": True, "withdrawal_open": None}
        self.assertTrue(arb_alert_bot.network_is_confirmed_for_direction(base, "dex2cex"))
        base["deposit_open"] = None
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction(base, "dex2cex"))
        base["deposit_open"] = False
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction(base, "dex2cex"))

    def test_cex_to_dex_requires_confirmed_withdrawal(self):
        base = {"network_confirmed": True, "deposit_open": None, "withdrawal_open": True}
        self.assertTrue(arb_alert_bot.network_is_confirmed_for_direction(base, "cex2dex"))
        base["withdrawal_open"] = None
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction(base, "cex2dex"))
        base["withdrawal_open"] = False
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction(base, "cex2dex"))

    def test_unknown_or_unconfirmed_network_never_passes(self):
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction({}, "dex2cex"))
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction(
            {"network_confirmed": False, "deposit_open": True}, "dex2cex"
        ))
        self.assertFalse(arb_alert_bot.network_is_confirmed_for_direction(None, "cex2dex"))


if __name__ == "__main__":
    unittest.main()
