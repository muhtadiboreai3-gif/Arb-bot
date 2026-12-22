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
        self.assertEqual(delays, [10])

    def test_geographical_restriction_is_not_retried(self):
        class ExchangeNotAvailable(Exception):
            pass
        with mock.patch.object(bot.time, "sleep") as sleep:
            with self.assertRaises(ExchangeNotAvailable):
                bot.retry_exchange_call(lambda: (_ for _ in ()).throw(
                    ExchangeNotAvailable("unavailable from a restricted location")
                ), "binance", "market load")
        sleep.assert_not_called()

    def test_rate_limit_stops_further_ticker_batches(self):
        class RateLimitExceeded(Exception):
            pass
        exchange = mock.Mock(id="bybit", has={"fetchTickers": True})
        exchange.fetch_tickers.side_effect = RateLimitExceeded("rate limit")
        with mock.patch.object(bot.time, "sleep"):
            self.assertEqual(bot.get_tickers(exchange, [str(i) for i in range(301)]), {})
        self.assertEqual(exchange.fetch_tickers.call_count, 2)

    def test_long_retry_after_is_respected_without_early_retry(self):
        response = mock.Mock(status_code=429, headers={"Retry-After": "60"})
        error = bot.requests.HTTPError("limited", response=response)
        request = mock.Mock(side_effect=error)
        with mock.patch.object(bot.time, "sleep") as sleep:
            with self.assertRaises(bot.requests.HTTPError):
                bot.retry_exchange_call(request, "testcex", "ticker")
        sleep.assert_not_called()
        self.assertEqual(request.call_count, 1)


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

    def test_polygon_decimals_uses_available_public_rpc(self):
        address = "0x" + "2" * 40
        with mock.patch.object(bot, "http_json", return_value={"result": "0x12"}) as request:
            self.assertEqual(bot.token_decimals("polygon", address), 18)
        self.assertEqual(request.call_args.args[:2], ("POST", "https://polygon-bor-rpc.publicnode.com"))
        bot.DECIMALS_CACHE.pop(("polygon", address.lower()), None)

    def test_http_failure_diagnostic_includes_status_code(self):
        error = bot.requests.HTTPError(response=mock.Mock(status_code=401))
        self.assertEqual(bot.failure_label(error), "HTTPError HTTP 401")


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

    def test_missing_ticker_is_discovered_but_must_pass_orderbook(self):
        class FakeExchange:
            id = "testcex"
            has = {"fetchTickers": True, "fetchOrderBook": True}
            markets = {"ABC/USDT": {"base": "ABC", "quote": "USDT", "type": "spot", "spot": True}}
            def load_markets(self): return self.markets
            def fetch_tickers(self, symbols): return {}
            def fetch_order_book(self, pair, limit=20): return {"bids": [], "asks": []}

        exchange = FakeExchange()
        with mock.patch.object(bot, "create_exchange", return_value=("testcex", exchange)):
            _, _, markets = bot.fetch_exchange("testcex")
        self.assertIn("ABC", markets)
        self.assertEqual(markets["ABC"][2], 0)
        self.assertIsNone(bot.orderbook_prices(exchange, "ABC/USDT"))

    def test_zero_recent_activity_does_not_remove_age_rule(self):
        pool = {"liq": 0, "vol": 0, "txn": 0, "age_h": 24}
        with mock.patch.multiple(
            bot, MEME_MODE=False, MIN_LIQ=0, MIN_VOL=0, MIN_TXNS=0, MIN_AGE_H=24
        ):
            self.assertEqual(bot.pool_tier(pool), "normal")
            self.assertIsNone(bot.pool_tier({**pool, "age_h": 23}))

    def test_meme_mode_uses_conservative_tier_for_unclassified_pools(self):
        pool = {"liq": 0, "vol": 0, "txn": 0, "age_h": 72}
        with mock.patch.multiple(
            bot, MEME_MODE=True, MEME_MIN_LIQ=0, MEME_MIN_VOL=0,
            MEME_MIN_TXNS=0, MEME_MIN_AGE_H=72, MIN_LIQ=0, MIN_VOL=0,
            MIN_TXNS=0, MIN_AGE_H=0,
        ):
            self.assertIsNone(bot.pool_tier({**pool, "age_h": 24}))
            self.assertIsNone(bot.pool_tier({**pool, "age_h": 71}))
            self.assertEqual(bot.pool_tier(pool), "risky")

    def test_risky_tier_enforces_eight_percent_and_two_percent_extra_slippage(self):
        with mock.patch.multiple(
            bot, MEME_MIN_NET=8, MIN_NET=0, SLIPPAGE=0, MEME_SLIPPAGE=2,
            DEX_FEE=0, FEES={"bingx": 0}, TRADE_SIZE=100,
        ):
            self.assertEqual(bot.profit_threshold(True), 8)
            self.assertEqual(bot.execution_slippage(True), 2)
            risky = bot.estimate_net("dex2cex", "bingx", 1.1, 1.11, 1, 0, True, 0)
            normal = bot.estimate_net("dex2cex", "bingx", 1.1, 1.11, 1, 0, False, 0)
        self.assertLess(risky, 8)
        self.assertGreater(normal, 8)

    def test_missing_reported_liquidity_does_not_prevent_preliminary_screen(self):
        zero = bot.estimate_net("dex2cex", "bingx", 1.2, 1.21, 1, 0, True, 0)
        thin = bot.estimate_net("dex2cex", "bingx", 1.2, 1.21, 1, 0.01, True, 0)
        self.assertGreater(zero, 0)
        self.assertEqual(zero, thin)

    def test_zero_liquidity_pool_is_discovered(self):
        response = mock.Mock(status_code=200)
        response.json.return_value = {"pairs": [{
            "chainId": "bsc", "baseToken": {"symbol": "ABC", "address": "0x" + "1" * 40},
            "priceUsd": "1.0", "liquidity": {"usd": 0}, "volume": {"h24": 0},
            "txns": {"h24": {"buys": 0, "sells": 0}}, "pairCreatedAt": 1,
        }]}
        with mock.patch.object(bot.LIMITER_DEX, "wait"), mock.patch.object(bot.requests, "get", return_value=response):
            pools = bot.dex_pools("ABC")
        self.assertEqual(pools["bsc"]["liq"], 0)
        self.assertEqual(pools["bsc"]["txn"], 0)


class ActualDepthTests(unittest.TestCase):
    def test_confirmed_quote_applies_extra_meme_slippage(self):
        pool = {"addr": "0x" + "1" * 40, "risky": True}
        with mock.patch.object(bot, "token_decimals", return_value=0), mock.patch.object(
            bot, "kyber_quote", return_value=(11 * 10**18, 0)
        ), mock.patch.object(bot, "cex_fee_pct", return_value=0), mock.patch.object(
            bot, "gas_cost", return_value=0
        ), mock.patch.multiple(bot, TRADE_SIZE=10, SLIPPAGE=0, MEME_SLIPPAGE=2):
            risky = bot.confirmed_net("cex2dex", "bingx", "ABC", "bsc", pool, 1, 1, 0, object(), "ABC/USDT")
            ordinary = bot.confirmed_net("cex2dex", "bingx", "ABC", "bsc", {**pool, "risky": False}, 1, 1, 0, object(), "ABC/USDT")
        self.assertAlmostEqual(risky, 8)
        self.assertAlmostEqual(ordinary, 10)

    def test_single_sided_book_exposes_only_the_fillable_side(self):
        exchange = mock.Mock(id="testcex", has={"fetchOrderBook": True})
        exchange.fetch_order_book.return_value = {"bids": [[1, 20]], "asks": []}
        with mock.patch.object(bot, "TRADE_SIZE", 10):
            self.assertEqual(bot.orderbook_prices(exchange, "ABC/USDT"), (1, 0))
        self.assertEqual(bot.orderbook_sell_vwap(exchange, "ABC/USDT", 10), 1)

    def test_sell_depth_requires_full_kyber_quantity(self):
        exchange = mock.Mock(id="testcex", has={"fetchOrderBook": True})
        exchange.fetch_order_book.return_value = {"bids": [[1, 10]], "asks": [[1.1, 10]]}
        self.assertEqual(bot.orderbook_sell_vwap(exchange, "ABC/USDT", 10), 1)
        self.assertIsNone(bot.orderbook_sell_vwap(exchange, "ABC/USDT", 15))

    def test_sell_depth_weights_multiple_levels(self):
        exchange = mock.Mock(id="testcex", has={"fetchOrderBook": True})
        exchange.fetch_order_book.return_value = {"bids": [[1, 5], [.8, 10]], "asks": []}
        self.assertAlmostEqual(bot.orderbook_sell_vwap(exchange, "ABC/USDT", 10), .9)

    def test_confirmed_dex_to_cex_refuses_insufficient_depth(self):
        pool = {"addr": "0x" + "1" * 40, "risky": True}
        with mock.patch.object(bot, "token_decimals", return_value=0), mock.patch.object(
            bot, "kyber_quote", return_value=(15, 0)
        ), mock.patch.object(bot, "orderbook_sell_vwap", return_value=None) as depth:
            with self.assertRaisesRegex(ValueError, "cannot fill"):
                bot.confirmed_net("dex2cex", "bingx", "ABC", "bsc", pool, 1, 1.1, 0, object(), "ABC/USDT")
        self.assertEqual(depth.call_args.args[2], 15)


class TelegramTests(unittest.TestCase):
    def test_alert_names_currency_and_buy_sell_venues(self):
        self.assertEqual(
            bot.format_alert((0, "ABC", "bingx", "bsc", "dex2cex")),
            "ABC | شراء من: KyberSwap (BSC) | بيع إلى: BingX",
        )
        self.assertEqual(
            bot.format_alert((0, "ABC", "bingx", "bsc", "cex2dex")),
            "ABC | شراء من: BingX | بيع إلى: KyberSwap (BSC)",
        )

    def test_sends_route_alerts_and_requires_api_confirmation(self):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"ok": True}
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", return_value=response) as post:
            self.assertTrue(bot.send_alerts([
                "ABC | شراء من: KyberSwap (BSC) | بيع إلى: BingX",
                "XYZ | شراء من: BingX | بيع إلى: KyberSwap (BSC)",
            ]))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["text"], "ABC | شراء من: KyberSwap (BSC) | بيع إلى: BingX\nXYZ | شراء من: BingX | بيع إلى: KyberSwap (BSC)")
        self.assertEqual(set(payload), {"chat_id", "text", "disable_web_page_preview"})

    def test_rejected_telegram_send_returns_false(self):
        response = mock.Mock(ok=False, status_code=500)
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", return_value=response):
            self.assertFalse(bot.send_alerts(["ABC | شراء من: BingX | بيع إلى: KyberSwap (BSC)"]))


if __name__ == "__main__":
    unittest.main()
