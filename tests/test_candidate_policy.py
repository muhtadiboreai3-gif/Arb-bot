import unittest
from unittest.mock import patch

import arb_alert_bot as bot


class CandidatePolicyTests(unittest.TestCase):
    def test_zero_discovery_thresholds_keep_low_activity_pool(self):
        pool = {"liq": 0, "vol": 0, "txn": 0, "age_h": 0}
        with patch.multiple(
            bot,
            MEME_MODE=False,
            MIN_LIQ=0,
            MIN_AGE_H=0,
        ):
            self.assertEqual(bot.pool_tier(pool), "normal")

    def test_meme_mode_is_not_required_to_discover_meme_assets(self):
        pool = {"liq": 1, "vol": 0, "txn": 0, "age_h": 1}
        with patch.multiple(
            bot,
            MEME_MODE=False,
            MIN_LIQ=0,
            MIN_AGE_H=0,
        ):
            self.assertEqual(bot.pool_tier(pool), "normal")

    def test_unconfirmed_bingx_network_does_not_allow_known_contract_mismatch(self):
        expected = "0x1111111111111111111111111111111111111111"
        different = "0x2222222222222222222222222222222222222222"
        with patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", False), patch.object(
            bot, "BINGX_NETWORKS",
            {"ABC": {"bsc": {"chain": "bsc", "contract": different, "dep": False, "wd": False}}},
        ):
            self.assertIsNone(
                bot.verify_network("bingx", {}, "ABC", "bsc", "cex2dex", expected, 1.0)
            )

    def test_unavailable_network_flags_are_reported_unconfirmed(self):
        expected = "0x1111111111111111111111111111111111111111"
        with patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", False), patch.object(
            bot, "BINGX_NETWORKS", {}
        ):
            result = bot.verify_network("bingx", {}, "ABC", "bsc", "cex2dex", expected, 1.0)
        self.assertIsNotNone(result)
        self.assertFalse(result["network_confirmed"])
        self.assertFalse(result["match"])


if __name__ == "__main__":
    unittest.main()
