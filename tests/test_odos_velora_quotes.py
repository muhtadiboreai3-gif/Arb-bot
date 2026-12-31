import unittest

from odos_velora_quotes import chain_id_for, parse_odos_quote, parse_velora_price

TOKEN_IN = "0x0000000000000000000000000000000000000001"
TOKEN_OUT = "0x0000000000000000000000000000000000000002"


class OdosVeloraQuoteTests(unittest.TestCase):
    def test_chain_ids(self):
        self.assertEqual(chain_id_for("ethereum"), 1)
        self.assertEqual(chain_id_for("base"), 8453)
        with self.assertRaises(ValueError):
            chain_id_for("tron")

    def test_odos_quote_validates_amount_tokens_and_gas(self):
        payload = {
            "inTokens": [{"tokenAddress": TOKEN_IN}],
            "outTokens": [{"tokenAddress": TOKEN_OUT}],
            "inAmounts": ["1000"],
            "outAmounts": ["950"],
            "gasEstimateValue": 0.12,
        }
        self.assertEqual(parse_odos_quote(payload, 1000, TOKEN_IN, TOKEN_OUT), (950, 0.12))
        with self.assertRaises(ValueError):
            parse_odos_quote(payload, 1001, TOKEN_IN, TOKEN_OUT)
        with self.assertRaises(ValueError):
            parse_odos_quote(payload, 1000, TOKEN_OUT, TOKEN_IN)

    def test_velora_price_validates_amount_and_token_metadata(self):
        payload = {"priceRoute": {
            "srcAmount": "1000", "destAmount": "970",
            "srcToken": TOKEN_IN, "destToken": TOKEN_OUT, "gasCostUSD": "0.08",
        }}
        self.assertEqual(parse_velora_price(payload, 1000, TOKEN_IN, TOKEN_OUT), (970, 0.08))
        with self.assertRaises(ValueError):
            parse_velora_price(payload, 1001, TOKEN_IN, TOKEN_OUT)
        with self.assertRaises(ValueError):
            parse_velora_price(payload, 1000, TOKEN_OUT, TOKEN_IN)

    def test_invalid_empty_quotes_are_rejected(self):
        with self.assertRaises(ValueError):
            parse_odos_quote({"inAmounts": [], "outAmounts": []}, 100, TOKEN_IN, TOKEN_OUT)
        with self.assertRaises(ValueError):
            parse_velora_price({"srcAmount": "100", "destAmount": "0"}, 100, TOKEN_IN, TOKEN_OUT)


if __name__ == "__main__":
    unittest.main()
