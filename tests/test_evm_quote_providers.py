import unittest

from evm_quote_providers import (
    chain_id_for,
    parse_1inch_quote,
    parse_zeroex_price,
)


TOKEN_IN = "0x0000000000000000000000000000000000000001"
TOKEN_OUT = "0x0000000000000000000000000000000000000002"


class EvmQuoteProviderTests(unittest.TestCase):
    def test_chain_ids_are_explicit(self):
        self.assertEqual(chain_id_for("ethereum"), 1)
        self.assertEqual(chain_id_for("base"), 8453)
        with self.assertRaises(ValueError):
            chain_id_for("tron")

    def test_1inch_quote_validates_tokens_and_amount(self):
        payload = {
            "srcToken": {"address": TOKEN_IN},
            "dstToken": {"address": TOKEN_OUT},
            "srcAmount": "1000",
            "dstAmount": "950",
        }
        self.assertEqual(parse_1inch_quote(payload, TOKEN_IN, TOKEN_OUT, 1000), (950, 0.0))
        with self.assertRaises(ValueError):
            parse_1inch_quote(payload, TOKEN_OUT, TOKEN_IN, 1000)
        with self.assertRaises(ValueError):
            parse_1inch_quote(payload, TOKEN_IN, TOKEN_OUT, 1001)

    def test_zeroex_price_validates_tokens_and_amount(self):
        payload = {
            "sellToken": TOKEN_IN,
            "buyToken": TOKEN_OUT,
            "sellAmount": "1000",
            "buyAmount": "975",
            "liquidityAvailable": True,
        }
        self.assertEqual(parse_zeroex_price(payload, TOKEN_IN, TOKEN_OUT, 1000), (975, 0.0))
        with self.assertRaises(ValueError):
            parse_zeroex_price({**payload, "liquidityAvailable": False}, TOKEN_IN, TOKEN_OUT, 1000)
        with self.assertRaises(ValueError):
            parse_zeroex_price(payload, TOKEN_OUT, TOKEN_IN, 1000)


if __name__ == "__main__":
    unittest.main()
