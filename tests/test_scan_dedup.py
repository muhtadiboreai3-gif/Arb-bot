import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import scan


class ScanDeduplicationTests(unittest.TestCase):
    def test_dex_identity_uses_chain_and_contract_not_ticker(self):
        first = ["t", "kucoin", "base", "ABC", "CEX->DEX", 0.20,
                 "0x" + "1" * 40, 5.0]
        same_contract_better_route = ["t", "bingx", "base", "ABC", "CEX->DEX", 0.35,
                                      "0x" + "1" * 40, 5.0]
        different_contract_same_ticker = ["t", "kucoin", "base", "ABC", "CEX->DEX", 0.25,
                                          "0x" + "2" * 40, 5.0]
        same_contract_other_chain = ["t", "kucoin", "bsc", "ABC", "CEX->DEX", 0.22,
                                     "0x" + "1" * 40, 5.0]

        dex, cex, suppressed, dust = scan.select_best_routes_per_asset(
            [first, same_contract_better_route, different_contract_same_ticker,
             same_contract_other_chain], []
        )

        self.assertEqual(len(dex), 3)
        self.assertEqual({row[6] for row in dex}, {
            "0x" + "1" * 40, "0x" + "2" * 40
        })
        self.assertEqual({row[2] for row in dex}, {"base", "bsc"})
        self.assertEqual(cex, [])
        self.assertGreaterEqual(suppressed, 1)
        self.assertEqual(dust, 0)

    def test_same_ticker_cex_routes_keep_only_best_route(self):
        rows = [
            {"symbol": "ABC/USDT", "net_usd": 0.10},
            {"symbol": "ABC/USDT", "net_usd": 0.20},
        ]
        dex, cex, suppressed, _ = scan.select_best_routes_per_asset([], rows)
        self.assertEqual(dex, [])
        self.assertEqual(len(cex), 1)
        self.assertEqual(cex[0]["net_usd"], 0.20)
        self.assertEqual(suppressed, 1)

    def test_contract_key_is_stable_and_normalizes_network_and_address(self):
        address = "0x" + "a" * 40
        self.assertEqual(
            scan.asset_alert_key("ABC", "BASE", address.upper()),
            "TOKEN|base|" + address
        )

    def test_contract_key_cooldown_survives_route_changes(self):
        key = scan.asset_alert_key("ABC", "base", "0x" + "a" * 40)
        sent = {key: {"ts": 1000, "net": 0.20}}
        with patch.object(scan, "ALERT_COOLDOWN_SEC", 14400), patch.object(
            scan, "ALERT_CHANGE_PCT", 0.25
        ):
            self.assertFalse(scan.should_notify(key, 0.21, sent, 2000))
            self.assertTrue(scan.should_notify(key, 0.30, sent, 2000))

    def test_contract_alert_state_survives_save_and_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            state_path = Path(directory) / "alerts_state.json"
            first = scan.asset_alert_key("ABC", "base", "0x" + "a" * 40)
            second = scan.asset_alert_key("ABC", "bsc", "0x" + "a" * 40)
            now = scan.time.time()
            state = {
                "sent": {
                    first: {"ts": now, "net": 0.20, "symbol": "ABC"},
                    second: {"ts": now + 1, "net": 0.25, "symbol": "ABC"},
                },
                "cursor": 7,
            }
            with patch.object(scan, "STATE", state_path):
                scan.save_state(state)
                loaded = scan.load_state()
            self.assertIn(first, loaded["sent"])
            self.assertIn(second, loaded["sent"])
            self.assertEqual(loaded["cursor"], 7)

    def test_legacy_ticker_state_is_used_only_as_migration_fallback(self):
        key = scan.asset_alert_key("ABC", "base", "0x" + "a" * 40)
        sent = {"ASSET|ABC": {"ts": 1000, "net": 0.20}}
        with patch.object(scan, "ALERT_COOLDOWN_SEC", 14400), patch.object(
            scan, "ALERT_CHANGE_PCT", 0.25
        ):
            self.assertFalse(scan.should_notify(
                key, 0.21, sent, 2000, legacy_key="ASSET|ABC"
            ))


if __name__ == "__main__":
    unittest.main()
