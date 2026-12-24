import unittest
from unittest.mock import patch

import mev_intelligence as mev


class MEVIntelligenceTests(unittest.TestCase):
    def test_detects_known_swap_selector(self):
        tx = {"to": "0xrouter", "input": "0x38ed1739" + "00" * 32}
        self.assertTrue(mev.classify_transaction(tx))
    
    def test_router_allowlist_restricts_swap_detection(self):
        tx = {"to": "0xrouter", "input": "0x38ed1739" + "00" * 32}
        self.assertEqual(mev.classify_transaction(tx, {"0xother"}), [])

    def test_detects_flashloan_selector(self):
        tx = {"to": "0xaave", "input": "0x42b0b77c" + "00" * 32}
        self.assertIn("Aave V3 flashLoanSimple", mev.classify_transaction(tx)[0])

    def test_ignores_short_or_unknown_calldata(self):
        self.assertEqual(mev.classify_transaction({"input": "0x1234"}), [])
        self.assertEqual(mev.classify_transaction({"input": "0xdeadbeef"}), [])

    def test_estimates_max_fee_cost(self):
        tx = {"gas": "0x5208", "maxFeePerGas": "0x3b9aca00"}
        self.assertAlmostEqual(mev.estimate_gas_cost_native(tx), 0.000021)

    def test_requires_explicit_call_for_simulation(self):
        with self.assertRaises(ValueError):
            mev.simulate_call("https://rpc.example", {})


if __name__ == "__main__":
    unittest.main()
