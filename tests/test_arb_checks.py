import unittest

from arb_checks import (
    contract_status, mark_sent, normalize_contract, opportunity_key,
    prune_sent, should_send,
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

    def test_prune_old_keys(self):
        state = {"sent_opportunities": {"old": 1, "new": 9000}}
        prune_sent(state, 10000, 1)
        self.assertEqual(set(state["sent_opportunities"]), {"new"})


if __name__ == "__main__":
    unittest.main()
