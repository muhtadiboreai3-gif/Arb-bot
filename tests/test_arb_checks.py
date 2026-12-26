import unittest

from arb_checks import (
    coin_is_new, contract_status, mark_sent, normalize_contract, opportunity_key,
    prune_coin_alerts, prune_sent, remember_coin, should_send,
)


class ArbChecksTests(unittest.TestCase):
    def test_evm_address_is_case_insensitive(self):
        a = "0x" + "A" * 40
        b = "0x" + "a" * 40
        self.assertEqual(normalize_contract("bsc", a), b)
        self.assertEqual(contract_status("bsc", a, b), "match")

    def test_mismatch_requires_two_valid_addresses(self):
        a = "0x" + "a" * 40
        b = "0x" + "b" * 40
        self.assertEqual(contract_status("ethereum", a, b), "mismatch")
        self.assertEqual(contract_status("ethereum", a, ""), "unknown")

    def test_solana_address_validation(self):
        valid = "So11111111111111111111111111111111111111112"
        self.assertEqual(normalize_contract("solana", valid), valid)
        self.assertEqual(normalize_contract("solana", "not-a-mint"), "")

    def test_key_ignores_profit_and_price(self):
        args = ("ABC", "bsc", "0x" + "a" * 40, "BingX", "KyberSwap")
        self.assertEqual(opportunity_key(*args), opportunity_key(*args))

    def test_different_routes_have_different_keys(self):
        addr = "0x" + "a" * 40
        a = opportunity_key("ABC", "bsc", addr, "BingX", "KyberSwap")
        b = opportunity_key("ABC", "bsc", addr, "OKX", "KyberSwap")
        self.assertNotEqual(a, b)

    def test_persistent_cooldown(self):
        state = {}
        key = opportunity_key("ABC", "bsc", "0x" + "a" * 40, "BingX", "KyberSwap")
        self.assertTrue(should_send(state, key, 1000, 60))
        mark_sent(state, key, 1000)
        self.assertFalse(should_send(state, key, 1100, 60))
        self.assertTrue(should_send(state, key, 4700, 60))


    def test_coin_alert_suppressed_for_24_hours(self):
        state = {}
        self.assertTrue(coin_is_new(state, "abc", 1000))
        remember_coin(state, "abc", 1000)
        self.assertFalse(coin_is_new(state, "ABC", 1000 + 23 * 3600))
        self.assertTrue(coin_is_new(state, "abc", 1000 + 24 * 3600))

    def test_coin_alert_none_means_never_repeat(self):
        state = {}
        remember_coin(state, "abc", 1000)
        self.assertFalse(coin_is_new(state, "ABC", 1000 + 365 * 86400, None))

    def test_coin_alerts_are_pruned_after_window(self):
        state = {"coin_alerts": {"OLD": 1000, "NEW": 90000}}
        prune_coin_alerts(state, 90000 + 86400, 24)
        self.assertEqual(set(state["coin_alerts"]), {"NEW"})

    def test_prune_old_keys(self):
        state = {"sent_opportunities": {"old": 1, "new": 9000}}
        prune_sent(state, 10000, 1)
        self.assertEqual(set(state["sent_opportunities"]), {"new"})


if __name__ == "__main__":
    unittest.main()
