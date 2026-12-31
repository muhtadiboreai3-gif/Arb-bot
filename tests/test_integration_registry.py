import unittest

from integration_registry import (
    DISABLED_EXCHANGES,
    EXCHANGE_COVERAGE,
    INTEGRATIONS,
    integration_report,
    integration_status,
)


class IntegrationRegistryTests(unittest.TestCase):
    def test_report_is_spot_read_only(self):
        report = integration_report({})
        self.assertTrue(report["spot_only"])
        self.assertFalse(report["trade_execution_enabled"])
        self.assertFalse(report["wallet_signing_enabled"])
        self.assertFalse(report["withdrawals_enabled"])

    def test_existing_adapters_are_marked_implemented(self):
        for key in ("ccxt", "bingx_announcements", "coingecko", "dexscreener",
                    "geckoterminal", "goplus", "honeypot", "kyberswap",
                    "openocean", "jupiter", "coincarp"):
            self.assertEqual(integration_status(key, {})["status"], "implemented")

    def test_optional_provider_key_is_not_claimed_connected(self):
        status = integration_status("birdeye", {})
        self.assertEqual(status["status"], "key_required")
        self.assertIn("BIRDEYE_API_KEY", status["missing_env"])
        configured = integration_status("birdeye", {"BIRDEYE_API_KEY": "placeholder"})
        self.assertEqual(configured["status"], "configured_not_connectivity_tested")

    def test_optional_quote_adapters_require_keys_and_are_not_claimed_connected(self):
        for provider, key in (("oneinch", "ONEINCH_API_KEY"), ("zeroex", "ZEROX_API_KEY")):
            status = integration_status(provider, {})
            self.assertEqual(status["status"], "key_required")
            self.assertIn(key, status["missing_env"])
            configured = integration_status(provider, {key: "placeholder"})
            self.assertEqual(configured["status"], "configured_not_connectivity_tested")

    def test_research_projects_are_not_misrepresented_as_integrated(self):
        for key in ("hummingbot", "p2p_army",
                    "spreadscan", "dexcexradar", "voltarb"):
            self.assertEqual(integration_status(key, {})["status"], "research_only")

    def test_odos_and_velora_are_implemented_but_opt_in(self):
        for provider, switch in (("odos", "ODOS_ENABLED"), ("velora", "VELORA_ENABLED")):
            status = integration_status(provider, {})
            self.assertEqual(status["status"], "disabled_by_default")
            self.assertIn(switch, status["missing_env"])
            configured = integration_status(provider, {switch: "1"})
            self.assertEqual(configured["status"], "configured_not_connectivity_tested")

    def test_gate_is_disabled_and_never_reenabled(self):
        self.assertTrue({"gate", "gateio", "gate.io"}.issubset(DISABLED_EXCHANGES))
        self.assertEqual(EXCHANGE_COVERAGE["gate"], "disabled_by_user")
        self.assertEqual(integration_report({})["exchanges"]["gate"], "disabled_by_user")

    def test_unknown_provider_raises(self):
        with self.assertRaises(KeyError):
            integration_status("made_up_provider", {})


if __name__ == "__main__":
    unittest.main()
