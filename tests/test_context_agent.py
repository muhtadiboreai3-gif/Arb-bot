import unittest
from context_agent import record_announcement, symbol_context, format_context


class ContextAgentTests(unittest.TestCase):
    def test_maintenance_or_hack_context_is_high_risk(self):
        record_announcement("okx", "Wallet maintenance for (ABC)", "network upgrade")
        report = symbol_context("ABC")
        self.assertTrue(report["known"])
        self.assertTrue(report["blocked"])
        self.assertIn("network_maintenance", report["kinds"])
        self.assertIn("سياق عالي الخطورة", format_context("ABC"))

    def test_unlock_is_contextual_but_not_automatically_blocked(self):
        record_announcement("bybit", "Token unlock (XYZ)", "vesting schedule")
        report = symbol_context("XYZ")
        self.assertTrue(report["known"])
        self.assertFalse(report["blocked"])
        self.assertIn("token_unlock_or_vesting", report["kinds"])


if __name__ == "__main__":
    unittest.main()
