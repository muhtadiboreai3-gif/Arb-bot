from __future__ import annotations

from decimal import Decimal
import unittest

from openocean_quotes import parse_openocean_quote, supported_openocean_chain


class OpenOceanQuoteTests(unittest.TestCase):
    def test_parses_quote_only_response(self):
        payload = {"code": 200, "data": {"inAmount": "1000000", "outAmount": "987654", "estimatedGas": "180000"}}
        self.assertEqual(parse_openocean_quote(payload, 1000000), (987654, 0.0))

    def test_rejects_mismatched_amount_and_empty_quote(self):
        with self.assertRaises(ValueError):
            parse_openocean_quote({"code": 200, "data": {"inAmount": "5", "outAmount": "9"}}, 6)
        with self.assertRaises(ValueError):
            parse_openocean_quote({"code": 200, "data": {"inAmount": "5", "outAmount": "0"}}, 5)

    def test_only_explicitly_supported_chain_codes(self):
        self.assertEqual(supported_openocean_chain("bsc"), "bsc")
        self.assertEqual(supported_openocean_chain("arbitrum"), "arbitrum")
        self.assertIsNone(supported_openocean_chain("unknown"))


if __name__ == "__main__":
    unittest.main()
