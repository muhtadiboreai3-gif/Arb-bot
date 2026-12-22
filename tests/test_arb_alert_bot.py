import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import arb_alert_bot as bot


class DexSearchTests(unittest.TestCase):
    def test_short_symbol_is_skipped_without_http(self):
        with mock.patch.object(bot.requests, "get", side_effect=AssertionError("HTTP must not be called")):
            self.assertEqual(bot.dex_pools("O"), {})


class ExchangeRetryTests(unittest.TestCase):
    def test_rate_limit_error_is_retried(self):
        class RateLimitExceeded(Exception):
            pass

        calls = []
        delays = []

        def request():
            calls.append(True)
            if len(calls) == 1:
                raise RateLimitExceeded("temporary")
            return {"ok": True}

        with mock.patch.object(bot.time, "sleep", side_effect=lambda seconds: delays.append(seconds)):
            result = bot.retry_exchange_call(request, "testcex", "ticker")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(len(calls), 2)
        self.assertEqual(delays, [2])


class NetworkSafetyTests(unittest.TestCase):
    def setUp(self):
        self.expected = "0x" + "1" * 40
        self.patches = [
            mock.patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", False),
            mock.patch.object(bot, "UNKNOWN_CEX_WITHDRAW_FEE_USD", 1.0),
            mock.patch.object(bot, "BINGX_NETWORKS", {}),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_unknown_network_uses_fallback_and_is_marked_unconfirmed(self):
        result = bot.verify_network("testcex", {}, "ABC", "bsc", "cex2dex", self.expected, 2.0)
        self.assertEqual(result["fee_usd"], 1.0)
        self.assertFalse(result["network_confirmed"])

    def test_known_conflicting_cex_contract_is_rejected(self):
        currency_data = {
            "ABC": {
                "networks": [{
                    "network": "BEP20",
                    "contractAddress": "0x" + "2" * 40,
                    "withdrawFee": "0.1",
                    "feeCurrency": "ABC",
                }]
            }
        }
        result = bot.verify_network(
            "testcex", currency_data, "ABC", "bsc", "cex2dex", self.expected, 2.0
        )
        self.assertIsNone(result)

    def test_coin_gecko_contract_identity_remains_required(self):
        with mock.patch.object(bot, "CG_READY", True), mock.patch.object(
            bot, "CG_INDEX", {("bsc", self.expected): [("abc-token", "ABC", "ABC Token")]}
        ):
            self.assertTrue(bot.contract_is_verified("bsc", self.expected, "ABC"))
            self.assertFalse(bot.contract_is_verified("bsc", self.expected, "OTHER"))


class LiquidityVolumeTests(unittest.TestCase):
    def test_zero_volume_cex_market_is_kept_for_orderbook_validation(self):
        class FakeExchange:
            id = "testcex"
            has = {"fetchTickers": True}
            markets = {
                "ABC/USDT": {"base": "ABC", "quote": "USDT", "type": "spot", "spot": True}
            }

            def load_markets(self):
                return self.markets

            def fetch_tickers(self, symbols):
                return {"ABC/USDT": {"bid": 1.0, "ask": 1.01, "last": 1.005, "quoteVolume": 0}}

        exchange = FakeExchange()
        with mock.patch.object(bot, "create_exchange", return_value=("testcex", exchange)):
            _, _, markets = bot.fetch_exchange("testcex")
        self.assertIn("ABC", markets)
        self.assertEqual(markets["ABC"][2], 0.0)

    def test_zero_liquidity_and_volume_do_not_remove_age_or_transaction_rules(self):
        pool = {"liq": 0.01, "vol": 0, "txn": 100, "age_h": 24}
        with mock.patch.multiple(
            bot, MEME_MODE=False, MIN_LIQ=0, MIN_VOL=0, MIN_TXNS=100, MIN_AGE_H=24
        ):
            self.assertEqual(bot.pool_tier(pool), "normal")
            self.assertIsNone(bot.pool_tier({**pool, "txn": 99}))
            self.assertIsNone(bot.pool_tier({**pool, "age_h": 23}))

    def test_meme_age_and_transaction_limits_are_preserved(self):
        pool = {"liq": 0.01, "vol": 0, "txn": 200, "age_h": 72}
        with mock.patch.multiple(
            bot, MEME_MODE=True, MEME_MIN_LIQ=0, MEME_MIN_VOL=0,
            MEME_MIN_TXNS=200, MEME_MIN_AGE_H=72, MIN_TXNS=201,
        ):
            self.assertEqual(bot.pool_tier(pool), "risky")
            self.assertIsNone(bot.pool_tier({**pool, "txn": 199}))
            self.assertIsNone(bot.pool_tier({**pool, "age_h": 71}))

    def test_zero_or_thin_liquidity_still_fails_net_profit_estimate(self):
        zero_depth = bot.estimate_net("dex2cex", "bingx", 1, 1.01, 1, 0, True, 0)
        thin_depth = bot.estimate_net("dex2cex", "bingx", 1, 1.01, 1, 0.01, True, 0)
        self.assertEqual(zero_depth, -100)
        self.assertLess(thin_depth, 0)


class TelegramTests(unittest.TestCase):
    def test_sends_only_tickers_and_requires_api_confirmation(self):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"ok": True}
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", return_value=response) as post:
            self.assertTrue(bot.send_tickers(["ABC", "XYZ"]))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["text"], "ABC\nXYZ")
        self.assertEqual(set(payload), {"chat_id", "text", "disable_web_page_preview"})

    def test_rejected_telegram_send_returns_false(self):
        response = mock.Mock(ok=False, status_code=500)
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", return_value=response):
            self.assertFalse(bot.send_tickers(["ABC"]))


if __name__ == "__main__":
    unittest.main()
