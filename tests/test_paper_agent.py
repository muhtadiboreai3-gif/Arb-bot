import os
import unittest
from unittest.mock import Mock, patch

import agent
import scan


class PaperAgentTests(unittest.TestCase):
    def test_quote_accepts_only_matching_pair_and_amount(self):
        payload = {
            "code": 0,
            "data": {
                "routeSummary": {
                    "tokenIn": agent.STABLE["bsc"][0],
                    "tokenOut": "0x" + "1" * 40,
                    "amountIn": "5000000",
                    "amountOut": "123456",
                    "gasUsd": "0.02",
                }
            },
        }
        response = Mock()
        response.json.return_value = payload
        response.raise_for_status.return_value = None
        with patch("agent.requests.get", return_value=response):
            self.assertEqual(
                agent.quote("bsc", agent.STABLE["bsc"][0], "0x" + "1" * 40, 5000000),
                (123456, 0.02),
            )

    def test_quote_rejects_wrong_token_identity(self):
        payload = {
            "code": 0,
            "data": {
                "routeSummary": {
                    "tokenIn": "0x" + "2" * 40,
                    "tokenOut": "0x" + "1" * 40,
                    "amountIn": "5000000",
                    "amountOut": "123456",
                    "gasUsd": "0.02",
                }
            },
        }
        response = Mock()
        response.json.return_value = payload
        response.raise_for_status.return_value = None
        with patch("agent.requests.get", return_value=response):
            with self.assertRaisesRegex(ValueError, "input token mismatch"):
                agent.quote("bsc", agent.STABLE["bsc"][0], "0x" + "1" * 40, 5000000)

    def test_quote_rejects_wrong_input_amount(self):
        payload = {
            "code": 0,
            "data": {
                "routeSummary": {
                    "tokenIn": agent.STABLE["bsc"][0],
                    "tokenOut": "0x" + "1" * 40,
                    "amountIn": "4999999",
                    "amountOut": "123456",
                    "gasUsd": "0.02",
                }
            },
        }
        response = Mock()
        response.json.return_value = payload
        response.raise_for_status.return_value = None
        with patch("agent.requests.get", return_value=response):
            with self.assertRaisesRegex(ValueError, "input amount mismatch"):
                agent.quote("bsc", agent.STABLE["bsc"][0], "0x" + "1" * 40, 5000000)

    def test_candidates_use_bid_and_ask_ticker_fields(self):
        tokens = [("bingx", "ABC", "bsc", "0x" + "a" * 40)]
        prices = {"bingx": {"ABC/USDT": {"bid": 1.10, "ask": 1.11}}}
        dex = {"bsc": {"0x" + "a" * 40: 1.0}}
        result = scan.candidates(tokens, prices, dex)
        self.assertEqual(len(result), 1)
        self.assertGreaterEqual(result[0][0], scan.MIN_GAP)

    def test_candidates_ignore_missing_orderbook_quotes(self):
        tokens = [("bingx", "ABC", "bsc", "0x" + "a" * 40)]
        prices = {"bingx": {"ABC/USDT": {"last": 1.2}}}
        dex = {"bsc": {"0x" + "a" * 40: 1.0}}
        self.assertEqual(scan.candidates(tokens, prices, dex), [])

    def test_fill_rejects_insufficient_depth(self):
        self.assertIsNone(agent.fill([[2.0, 1.0]], qty=2.0))

    def test_fill_walks_multiple_levels(self):
        self.assertAlmostEqual(agent.fill([[2.0, 1.0], [1.0, 2.0]], qty=2.0), 3.0)


if __name__ == "__main__":
    unittest.main()
