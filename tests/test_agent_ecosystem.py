import unittest

from agent_ecosystem import (
    integration_report,
    enabled_exchange_agent_kits,
)


class AgentEcosystemTests(unittest.TestCase):
    def test_native_exchange_kits_are_read_only_and_gate_is_excluded(self):
        kits = enabled_exchange_agent_kits(["okx", "binance", "kraken", "bingx", "gate", "gateio"])
        self.assertEqual(set(kits), {"okx", "binance", "kraken", "bingx"})
        self.assertTrue(all(item["mode"] == "existing_ccxt_market_data" for item in kits.values()))

    def test_report_never_enables_execution_or_withdrawals(self):
        report = integration_report(["okx", "gate"])
        self.assertFalse(report["trade_execution_enabled"])
        self.assertFalse(report["withdrawals_enabled"])
        self.assertEqual(set(report["exchange_agent_kits"]), {"okx"})
        self.assertIn("gate", report["disabled_exchanges"])

    def test_ai_advisory_is_openai_compatible_and_never_executes(self):
        report = integration_report([])
        advisory = report["ai_advisory"]
        self.assertEqual(advisory["mode"], "openai_compatible_advisory_only")
        self.assertEqual(len(advisory["roles"]), 9)
        self.assertFalse(advisory["can_change_profit_or_eligibility"])
        self.assertFalse(advisory["can_execute_trades"])

    def test_frameworks_and_products_are_catalogued_not_claimed_connected(self):
        report = integration_report([])
        self.assertEqual(report["agent_frameworks"]["elizaos"]["mode"], "external_framework_not_embedded")
        self.assertEqual(report["arbitrage_platforms"]["pionex"]["mode"], "external_product_not_connected")
        self.assertTrue(all(value == "reference_only_not_imported" or value == "research_and_backtesting_reference"
                            for value in report["github_projects"].values()))


if __name__ == "__main__":
    unittest.main()
