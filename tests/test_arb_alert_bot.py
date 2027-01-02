import base64
import importlib
import io
import sys
import threading
import time
import unittest
from pathlib import Path
from contextlib import redirect_stderr
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import arb_alert_bot as bot


class ExchangeConfigurationTests(unittest.TestCase):
    def test_gate_is_excluded_even_if_present_in_repository_variable(self):
        configured = bot.configured_exchanges("bingx,gate,gateio,gate.io,binance,lbank")
        self.assertEqual(configured, ["bingx", "binance", "lbank"])
        self.assertNotIn("gate", bot.EXCHANGES)
        self.assertNotIn("gateio", bot.EXCHANGES)


class CoinCarpPaginationTests(unittest.TestCase):
    def test_page_batch_advances_without_exceeding_limit(self):
        pages, next_cursor = bot.coincarp_page_batch(17, 1, 5)
        self.assertEqual(pages, [1, 2, 3, 4, 5])
        self.assertEqual(next_cursor, 6)

    def test_page_batch_wraps_and_resumes_circularly(self):
        pages, next_cursor = bot.coincarp_page_batch(7, 6, 3)
        self.assertEqual(pages, [6, 7, 1])
        self.assertEqual(next_cursor, 2)

    def test_page_batch_caps_to_total_page_count(self):
        pages, next_cursor = bot.coincarp_page_batch(2, 1, 50)
        self.assertEqual(pages, [1, 2])
        self.assertEqual(next_cursor, 1)


class CexMarketChangeTests(unittest.TestCase):
    def test_market_change_watch_ignores_derivatives_and_unknown_market_types(self):
        client = mock.Mock()
        client.markets = {
            "AAA/USDT": {"symbol":"AAA/USDT","base":"AAA","quote":"USDT","spot":True,"type":"spot","active":True},
            "PERP/USDT:USDT": {"symbol":"PERP/USDT:USDT","base":"PERP","quote":"USDT","spot":True,"type":"swap","active":True},
            "UNKNOWN/USDT": {"symbol":"UNKNOWN/USDT","base":"UNKNOWN","quote":"USDT","active":True},
        }
        state = {}
        _, alerts = bot.track_cex_market_changes(state, {"alpha":client})
        self.assertEqual(state["cex_market_watch"]["alpha"], ["AAA"])
        self.assertFalse(any("PERP" in alert or "UNKNOWN" in alert for alert in alerts))

    def test_first_successful_market_snapshot_sets_baseline_without_alert_spam(self):
        client = mock.Mock()
        client.markets = {"AAA/USDT":{"base":"AAA","quote":"USDT","spot":True,"active":True}}
        state = {}
        new_symbols, alerts = bot.track_cex_market_changes(state, {"alpha":client})
        self.assertEqual(new_symbols, [])
        self.assertEqual(alerts, [])
        self.assertEqual(state["cex_market_watch"]["alpha"], ["AAA"])

    def test_new_market_is_reported_immediately_but_removal_needs_two_missing_snapshots(self):
        client = mock.Mock()
        client.markets = {
            "AAA/USDT":{"base":"AAA","quote":"USDT","spot":True,"active":True},
            "CCC/USDT":{"base":"CCC","quote":"USDT","spot":True,"active":True},
        }
        state = {"cex_market_watch":{"alpha":["AAA","BBB"]}}
        new_symbols, alerts = bot.track_cex_market_changes(state, {"alpha":client})
        self.assertEqual(new_symbols, ["CCC"])
        self.assertTrue(any("CCC" in alert and "إدراج" in alert for alert in alerts))
        self.assertFalse(any("BBB" in alert for alert in alerts))
        self.assertEqual(state["cex_market_missing"]["alpha"], {"BBB":1})

        new_symbols_again, alerts_again = bot.track_cex_market_changes(state, {"alpha":client})
        self.assertEqual(new_symbols_again, [])
        self.assertTrue(any("BBB" in alert and "فحصين متتاليين" in alert for alert in alerts_again))
        self.assertNotIn("alpha", state["cex_market_missing"])

        _, alerts_third = bot.track_cex_market_changes(state, {"alpha":client})
        self.assertFalse(any("BBB" in alert for alert in alerts_third))

    def test_market_reappearing_cancels_pending_removal(self):
        client = mock.Mock()
        client.markets = {
            "AAA/USDT":{"base":"AAA","quote":"USDT","spot":True,"active":True},
            "BBB/USDT":{"base":"BBB","quote":"USDT","spot":True,"active":True},
        }
        state = {
            "cex_market_watch":{"alpha":["AAA"]},
            "cex_market_missing":{"alpha":{"BBB":1}},
        }
        _, alerts = bot.track_cex_market_changes(state, {"alpha":client})
        self.assertFalse(any("احتمال شطب" in alert or "فحصين متتاليين" in alert for alert in alerts))
        self.assertNotIn("alpha", state["cex_market_missing"])

    def test_failed_exchange_does_not_age_pending_removal(self):
        state = {
            "cex_market_watch":{"alpha":["AAA"]},
            "cex_market_missing":{"alpha":{"BBB":1}},
        }
        new_symbols, alerts = bot.track_cex_market_changes(state, {})
        self.assertEqual(new_symbols, [])
        self.assertEqual(alerts, [])
        self.assertEqual(state["cex_market_watch"]["alpha"], ["AAA"])
        self.assertEqual(state["cex_market_missing"]["alpha"], {"BBB":1})


class BingXAnnouncementTests(unittest.TestCase):
    def test_extracts_symbols_from_listing_announcement(self):
        self.assertEqual(
            bot._announcement_symbol_candidates("BingX will list NewEra (NEA) and ABCD (ABCD)"),
            ["NEA", "ABCD"],
        )

    def test_new_listing_and_delisting_notices_are_alerted_once(self):
        responses = {
            "SpotListing": {"code": 0, "data": {"list": [{
                "title": "BingX lists NewEra (NEA)", "content": "NEA/USDT",
                "url": "https://bingx.com/list/nea", "releaseTime": "2026-12-24 10:00:00",
            }]}},
            "InnovationListing": {"code": 0, "data": {"list": []}},
            "Delisting": {"code": 0, "data": {"list": [{
                "title": "BingX delists OLD (OLD)", "content": "",
                "url": "https://bingx.com/delist/old", "releaseTime": "2026-12-24 10:01:00",
            }]}},
        }
        def request(url, **kwargs):
            category = kwargs["params"]["contentType"]
            response = mock.Mock()
            response.json.return_value = responses[category]
            response.raise_for_status.return_value = None
            return response

        state = {"bingx_announcement_seen": []}
        with mock.patch.object(bot.LIMITER_COINCARP, "wait"), mock.patch.object(bot.requests, "get", side_effect=request):
            alerts, symbols = bot.fetch_bingx_announcements(state)
            self.assertEqual(len(alerts), 2)
            self.assertIn("NEA", symbols)
            alerts_again, _ = bot.fetch_bingx_announcements(state)
        self.assertEqual(alerts_again, [])

    def test_first_run_seeds_old_announcements_without_spamming_history(self):
        response = mock.Mock()
        response.json.return_value = {"code": 0, "data": {"list": [{
            "title": "BingX will list TOKEN (TOKEN)", "url": "https://bingx.com/list/token",
        }]}}
        response.raise_for_status.return_value = None
        with mock.patch.object(bot.LIMITER_COINCARP, "wait"), mock.patch.object(bot.requests, "get", return_value=response):
            alerts, symbols = bot.fetch_bingx_announcements({})
        self.assertEqual(alerts, [])
        self.assertIn("TOKEN", symbols)


class DexSearchTests(unittest.TestCase):
    def test_short_symbol_is_skipped_without_http(self):
        with mock.patch.object(bot.requests, "get", side_effect=AssertionError("HTTP must not be called")):
            self.assertEqual(bot.dex_pools("O"), {})

    def test_dexscreener_profiles_and_boosts_resolve_to_watch_symbols(self):
        token = "0x" + "a" * 40
        pair = {"baseToken": {"address": token, "symbol": "NEWX"}}
        def request(url, **kwargs):
            response = mock.Mock()
            if "/tokens/v1/" in url:
                response.json.return_value = [pair]
            else:
                response.json.return_value = [
                    {"chainId": "base", "tokenAddress": token},
                    {"chainId": "unsupported-chain", "tokenAddress": token},
                ]
            response.raise_for_status.return_value = None
            return response
        state = {}
        with mock.patch.object(bot, "CHAINS", ["base"]), \
             mock.patch.object(bot, "LIMITER_DEX_DISCOVERY") as limiter, \
             mock.patch.object(bot.LIMITER_DEX, "wait"), \
             mock.patch.object(bot.requests, "get", side_effect=request):
            symbols = bot.load_dexscreener_discovery(state)
        self.assertEqual(symbols, {"NEWX"})
        self.assertEqual(state["dexscreener_discovery"]["resolved_tokens"], 1)
        self.assertEqual(limiter.wait.call_count, len(bot.DEXS_DISCOVERY_FEEDS))

    def test_birdeye_trending_is_optional_and_resolves_only_valid_addresses(self):
        token = "0x" + "d" * 40
        def request(url, **kwargs):
            self.assertEqual(kwargs["headers"]["x-chain"], "base")
            response = mock.Mock()
            response.json.return_value = {"data":{"tokens":[{"address":token,"symbol":"BIRD"},{"address":"not-an-address","symbol":"BAD"}]}}
            response.raise_for_status.return_value = None
            return response
        state = {}
        with mock.patch.object(bot, "BIRDEYE_KEY", "test-key"), mock.patch.object(bot, "CHAINS", ["base"]), mock.patch.object(bot, "LIMITER_BIRDEYE"), mock.patch.object(bot.requests, "get", side_effect=request):
            symbols = bot.load_birdeye_discovery(state)
        self.assertEqual(symbols, {"BIRD"})
        self.assertEqual(state["birdeye_discovery"]["last_chain"], "base")

    def test_arbitragescanner_api_imports_candidates_as_watch_only_symbols(self):
        state = {}
        payload = {"data":[{"asset":"ARBX","strategy":"spot-spot","netSpreadPct":1.2,
                            "entryNotionalNet":250,"openForMs":30000,"computedMs":123,
                            "buy":{"exchange":"alpha"},"sell":{"exchange":"beta"}}]}
        def request(url, **kwargs):
            self.assertEqual(kwargs["headers"]["X-API-KEY"], "test-key")
            self.assertEqual(kwargs["params"]["requireTransfer"], "true")
            response = mock.Mock()
            response.json.return_value = payload
            response.raise_for_status.return_value = None
            return response
        with mock.patch.object(bot, "ARBITRAGESCANNER_KEY", "test-key"), mock.patch.object(bot, "LIMITER_ARBITRAGESCANNER"), mock.patch.object(bot.requests, "get", side_effect=request):
            symbols = bot.load_arbitragescanner_discovery(state)
        self.assertEqual(symbols, {"ARBX"})
        self.assertEqual(state["arbitragescanner_discovery"]["signals"][0]["net_spread_pct"], 1.2)

    def test_arbitragescanner_api_is_disabled_without_key(self):
        with mock.patch.object(bot, "ARBITRAGESCANNER_KEY", ""):
            self.assertEqual(bot.load_arbitragescanner_discovery({}), set())

    def test_birdeye_discovery_is_disabled_without_api_key(self):
        with mock.patch.object(bot, "BIRDEYE_KEY", ""):
            self.assertEqual(bot.load_birdeye_discovery({}), set())

    def test_geckoterminal_trending_and_new_pools_add_only_supported_token_symbols(self):
        good = {"type": "token", "id": "base_0x" + "b" * 40, "attributes": {"symbol": "GECKO"}}
        bad = {"type": "token", "id": "unknown_0x" + "c" * 40, "attributes": {"symbol": "NOPE"}}
        def request(url, **kwargs):
            response = mock.Mock()
            response.json.return_value = {"included": [good, bad]}
            response.raise_for_status.return_value = None
            return response
        state = {}
        with mock.patch.object(bot, "CHAINS", ["base"]), \
             mock.patch.object(bot, "LIMITER_GECKOTERMINAL") as limiter, \
             mock.patch.object(bot.requests, "get", side_effect=request):
            symbols = bot.load_geckoterminal_discovery(state)
        self.assertEqual(symbols, {"GECKO"})
        self.assertEqual(limiter.wait.call_count, 3)
        self.assertEqual(state["geckoterminal_discovery"]["next_page"], 2)
        self.assertEqual(state["geckoterminal_discovery"]["next_chain"], "base")


class DexQueryDiagnosticsTests(unittest.TestCase):
    def test_completed_failed_and_successful_queries_are_counted(self):
        todo = ["ALPHA", "EMPTY", "BROKEN"]
        found = {symbol: {} for symbol in todo}
        state = {"nodex": {}, "scan_cursor": "OLD"}

        def lookup(symbol):
            if symbol == "BROKEN":
                raise RuntimeError("provider unavailable")
            return {"bsc": {"symbol": symbol}} if symbol == "ALPHA" else {}

        with mock.patch.multiple(bot, BUDGET_MIN=1, THREADS=3, DIAG_EVERY_MIN=0), \
             mock.patch.object(bot, "dex_pools", side_effect=lookup):
            metrics = bot.scan_dex_queries(todo, found, state, 100.0)

        self.assertEqual(metrics["dex_queries_planned"], 3)
        self.assertEqual(metrics["dex_results_processed"], 3)
        self.assertEqual(metrics["dex_queries_succeeded"], 2)
        self.assertEqual(metrics["dex_lookup_failures"], 1)
        self.assertEqual(metrics["dex_queries_deferred"], 0)
        self.assertEqual(state["scan_cursor"], "BROKEN")
        self.assertEqual(state["nodex"], {"EMPTY": 100.0})

    def test_budget_deferred_queries_are_counted_and_cursor_does_not_skip_them(self):
        todo = ["ALPHA", "BETA", "GAMMA"]
        found = {symbol: {} for symbol in todo}
        state = {"nodex": {}, "scan_cursor": "OLD"}
        with mock.patch.multiple(bot, BUDGET_MIN=-1, THREADS=2, DIAG_EVERY_MIN=0), \
             mock.patch.object(bot, "dex_pools") as lookup:
            metrics = bot.scan_dex_queries(todo, found, state, 100.0)

        lookup.assert_not_called()
        self.assertEqual(metrics["dex_results_processed"], 0)
        self.assertEqual(metrics["dex_queries_deferred"], 3)
        self.assertEqual(state["scan_cursor"], "OLD")

    def test_budget_deferred_symbols_resume_after_last_started_symbol_next_cycle(self):
        todo = ["ALPHA", "BETA", "GAMMA"]
        found = {symbol: {} for symbol in todo}
        state = {"nodex": {}, "scan_cursor": "OLD"}
        # One worker makes the budget boundary deterministic: ALPHA starts,
        # then the budget expires before BETA and GAMMA can start.
        with mock.patch.multiple(bot, BUDGET_MIN=1, THREADS=1, DIAG_EVERY_MIN=0), \
             mock.patch.object(bot, "time", mock.Mock(monotonic=mock.Mock(side_effect=[0.0, 0.0, 61.0, 61.0, 62.0]))), \
             mock.patch.object(bot, "dex_pools", return_value={}):
            metrics = bot.scan_dex_queries(todo, found, state, 100.0)

        self.assertEqual(metrics["dex_results_processed"], 1)
        self.assertEqual(metrics["dex_queries_deferred"], 2)
        self.assertEqual(state["scan_cursor"], "ALPHA")
        next_cycle = bot._rotate(todo, state["scan_cursor"])
        self.assertEqual(next_cycle[:2], ["BETA", "GAMMA"])


class CoinCarpTests(unittest.TestCase):
    def test_page_count_reads_last_coin_meme_pagination_link(self):
        document = '<a href="/category/memes/pn_2.html">2</a><a href="https://www.coincarp.com/category/memes/pn_64.html">64</a>'
        self.assertEqual(bot.parse_coincarp_page_count(document), 64)
        self.assertEqual(bot.parse_coincarp_page_count("<html>no pagination</html>"), 1)

    def test_list_parser_keeps_low_volume_category_assets_as_discovery_candidates(self):
        document = """
        <table id="biggestGainers"><tr><td><a href="/currencies/alpha/" title="ALPHA">Alpha</a></td></tr></table>
        <table id="coinlistTable"><tr data-symbol="LOW"><td><a href="/currencies/low-token/">Low 1 LOW</a></td>
        <td>Volume</td><td>$3.2</td></tr></table>
        """
        records = bot.parse_coincarp_list_html(document)
        self.assertEqual({row["symbol"] for row in records}, {"ALPHA", "LOW"})
        self.assertIn("https://www.coincarp.com/currencies/low-token/", {row["url"] for row in records})

    def test_detail_parser_extracts_network_and_full_contract_addresses(self):
        evm = "0x" + "1" * 40
        solana = "So11111111111111111111111111111111111111112"
        document = f"""
        <h2><small class="nameSymbol">ABC</small></h2>
        <a class="contracts-link">BNB Chain(BEP20): {evm}</a><span data-copy-text="{evm}"></span>
        <a class="contracts-link">Solana: {solana}<span data-copy-text="{solana}"></span></a>
        """
        result = bot.parse_coincarp_detail_html(document)
        self.assertEqual(result["symbol"], "ABC")
        self.assertEqual({(row["chain"], row["address"]) for row in result["contracts"]}, {
            ("bsc", evm.lower()), ("solana", solana),
        })

    def test_watch_only_coincarp_assets_are_scanned_without_becoming_cex_routes(self):
        cex_symbols = {"BTC", "ALPHA"}
        coincarp_symbols = {"ALPHA", "LOW", "MEME"}
        bingx_listing_symbols = ["BTC", "NEW"]
        with mock.patch.object(bot, "CG_READY", True), mock.patch.object(
            bot, "CG_SYMBOLS", {"BTC", "ALPHA"}
        ):
            dex_symbols, watch_symbols = bot.coincarp_dex_universe(
                cex_symbols, coincarp_symbols, bingx_listing_symbols
            )
        self.assertEqual(watch_symbols, ["LOW", "MEME"])
        self.assertEqual(dex_symbols, ["BTC", "ALPHA", "LOW", "MEME"])
        self.assertNotIn("NEW", dex_symbols)

    def test_cex_coin_without_verified_coingecko_identity_is_not_scanned(self):
        with mock.patch.object(bot, "CG_READY", True), mock.patch.object(
            bot, "CG_SYMBOLS", {"BTC"}
        ):
            dex_symbols, watch_symbols = bot.coincarp_dex_universe(
                {"BTC", "UNVERIFIED"}, {"UNVERIFIED"}, []
            )
        self.assertEqual(dex_symbols, ["BTC"])
        self.assertEqual(watch_symbols, [])

    def test_detail_page_budget_rotates_without_skipping_coin_assets(self):
        now = time.time()
        state = {"coincarp_cache": {
            "assets": [
                {"slug": "aaa", "symbol": "AAA", "url": "https://www.coincarp.com/currencies/aaa/"},
                {"slug": "bbb", "symbol": "BBB", "url": "https://www.coincarp.com/currencies/bbb/"},
            ],
            "details": {}, "fetched_at": now,
        }}
        def detail(url):
            symbol = "AAA" if url.endswith("/aaa/") else "BBB"
            return f'<h2><small class="nameSymbol">{symbol}</small></h2>'
        with mock.patch.multiple(bot, COINCARP_ENABLED=True, CG_READY=True,
                                 CG_SYMBOLS={"AAA", "BBB"}, COINCARP_MAX_DETAIL_FETCHES=1), \
             mock.patch.object(bot, "fetch_coincarp_html", side_effect=detail) as fetch:
            bot.load_coincarp(state, {"AAA", "BBB"})
            self.assertEqual(fetch.call_count, 1)
            first_cursor = state["coincarp_cache"]["detail_cursor"]
            bot.load_coincarp(state, {"AAA", "BBB"})
        self.assertEqual(fetch.call_count, 2)
        self.assertNotEqual(first_cursor, state["coincarp_cache"]["detail_cursor"])
        self.assertEqual(set(state["coincarp_cache"]["details"]), {"aaa", "bbb"})

    def test_unpriced_watch_only_asset_gets_contract_lookup_without_cex_listing(self):
        now = time.time()
        address = "0x" + "3" * 40
        state = {"coincarp_cache": {
            "assets": [{"slug": "moontools", "symbol": "MOONS",
                        "url": "https://www.coincarp.com/currencies/moontools/"}],
            "details": {}, "fetched_at": now,
        }}
        detail = f'<h2><small class="nameSymbol">MOONS</small></h2><a class="contracts-link">BNB Chain(BEP20): {address}</a><span data-copy-text="{address}"></span>'
        with mock.patch.multiple(bot, COINCARP_ENABLED=True, CG_READY=True,
                                 CG_SYMBOLS={"MOONS"}, COINCARP_MAX_DETAIL_FETCHES=1), \
             mock.patch.object(bot, "fetch_coincarp_html", return_value=detail) as fetch:
            symbols, addresses = bot.load_coincarp(state, set())
        self.assertEqual(symbols, {"MOONS"})
        self.assertEqual(addresses, {"MOONS": {"bsc": [address.lower()]}})
        fetch.assert_called_once()

    def test_full_ranking_keeps_assets_with_no_price_market_cap_or_volume(self):
        document = """
        <table id="coinlistTable">
          <tr data-symbol="MOONS"><td><a href="/currencies/moontools/">640 MOONS</a></td>
          <td>--</td><td>--</td><td>--</td></tr>
          <tr data-symbol="ZNC"><td><a href="/currencies/zero-finance/">641 ZNC</a></td>
          <td>--</td><td>--</td><td>--</td></tr>
        </table>
        """
        records = bot.parse_coincarp_list_html(document)
        self.assertEqual({row["symbol"] for row in records}, {"MOONS", "ZNC"})

    def test_source_resolves_gainer_names_from_asset_pages_and_keeps_unpriced_ranking_assets(self):
        ranking = '<table id="coinlistTable"><tr data-symbol="MOONS"><td><a href="/currencies/moontools/">640 MOONS</a></td><td>--</td><td>--</td></tr></table>'
        gainers = '<table id="biggestGainers"><tr><td><a href="/currencies/alpha/" title="Alpha Project">Alpha Project</a></td></tr></table>'
        memes = '<table id="coinlistTable"><tr data-symbol="LOW"><td><a href="/currencies/low-token/">Low 1 LOW</a></td><td>$3.2</td></tr></table>'
        address = "0x" + "2" * 40
        alpha_detail = "<title>Alpha Project price now, Live ALPHA price | CoinCarp</title>"
        detail = f'<a class="contracts-link">BNB Chain(BEP20): {address}<span data-copy-text="{address}"></span></a>'
        with mock.patch.multiple(bot, COINCARP_ENABLED=True, CG_READY=True, CG_SYMBOLS={"ALPHA", "LOW"}), \
             mock.patch.object(bot, "fetch_coincarp_html", side_effect=[ranking, gainers, memes, alpha_detail, detail]) as fetch:
            symbols, addresses = bot.load_coincarp({}, {"LOW"})
        self.assertEqual(symbols, {"ALPHA", "LOW", "MOONS"})
        self.assertEqual(addresses, {"LOW": {"bsc": [address.lower()]}})
        self.assertEqual(fetch.call_count, 5)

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

    def test_exchange_fetches_overlap_and_isolates_failures(self):
        state = {"active": 0, "maximum": 0}
        lock = threading.Lock()

        def fetch_one(requested):
            with lock:
                state["active"] += 1
                state["maximum"] = max(state["maximum"], state["active"])
            try:
                if requested == "broken":
                    raise RuntimeError("simulated exchange failure")
                time.sleep(0.05)
                return requested, mock.Mock(id=requested), {
                    requested.upper(): (1.0, 1.1, 0.0, True, f"{requested.upper()}/USDT")
                }
            finally:
                with lock:
                    state["active"] -= 1

        with (
            mock.patch.object(bot, "CEX_WORKERS", 2),
            mock.patch.object(bot, "CEX_DIAGNOSTICS", {}),
            mock.patch.object(bot, "fetch_exchange", side_effect=fetch_one),
            mock.patch.object(bot, "load_currencies", return_value={}),
            mock.patch.object(bot, "record_cex_failure", return_value="simulated failure"),
        ):
            books, exchanges, currencies = bot.fetch_exchange_batch(["alpha", "broken", "beta"])
            self.assertGreaterEqual(state["maximum"], 2)
            self.assertEqual(set(books), {"alpha", "beta"})
            self.assertEqual(set(exchanges), {"alpha", "beta"})
            self.assertEqual(set(currencies), {"alpha", "beta"})
            self.assertEqual(bot.CEX_DIAGNOSTICS["broken"]["status"], "failed")
            self.assertEqual(bot.CEX_DIAGNOSTICS["alpha"]["status"], "ok")


class CcxtTransportTests(unittest.TestCase):
    def test_connection_pool_is_bounded_at_configured_size(self):
        session = mock.Mock()
        exchange = mock.Mock(session=session)
        adapters = []

        def adapter(**kwargs):
            adapters.append(kwargs)
            return object()

        with mock.patch.object(bot, "CCXT_POOL_SIZE", 64), mock.patch.object(
            bot, "HTTPAdapter", side_effect=adapter
        ):
            self.assertIs(bot.configure_ccxt_pool(exchange), exchange)

        self.assertEqual([call.args[0] for call in session.mount.call_args_list], ["https://", "http://"])
        self.assertEqual(len(adapters), 2)
        self.assertTrue(all(row["pool_connections"] == 64 and row["pool_maxsize"] == 64 for row in adapters))
        self.assertTrue(all(row["pool_block"] and row["max_retries"] == 0 for row in adapters))

    def test_only_binance_bulk_tickers_use_ccxt_rolling_mode(self):
        class FakeExchange:
            has = {"fetchTickers": True}

            def __init__(self, exchange_id):
                self.id = exchange_id
                self.calls = []

            def fetch_tickers(self, symbols, params=None):
                self.calls.append((symbols, params))
                return {}

        binance = FakeExchange("binance")
        bybit = FakeExchange("bybit")
        with mock.patch.object(bot, "CCXT_BINANCE_ROLLING_WINDOW", True):
            bot.get_tickers(binance, ["ABC/USDT"])
            bot.get_tickers(bybit, ["XYZ/USDT"])

        self.assertEqual(binance.calls, [(["ABC/USDT"], {"rolling": True})])
        self.assertEqual(bybit.calls, [(["XYZ/USDT"], None)])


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

    def test_solana_deposit_and_withdraw_are_confirmed_only_with_matching_mint_and_open_flag(self):
        mint = "So11111111111111111111111111111111111111112"
        currency_data = {
            "ABC": {"networks": [{
                "network": "SOL",
                "contractAddress": mint,
                "withdrawEnable": True,
                "depositEnable": False,
                "withdrawFee": "0.01",
                "feeCurrency": "ABC",
            }]}
        }
        with mock.patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", True):
            withdrawal = bot.verify_network(
                "testcex", currency_data, "ABC", "solana", "cex2dex", mint, 2.0
            )
            deposit = bot.verify_network(
                "testcex", currency_data, "ABC", "solana", "dex2cex", mint, 2.0
            )
        self.assertTrue(withdrawal["network_confirmed"])
        self.assertAlmostEqual(withdrawal["fee_usd"], 0.02)
        self.assertIsNone(deposit)

    def test_solana_network_with_unknown_flags_is_not_confirmed(self):
        mint = "So11111111111111111111111111111111111111112"
        currency_data = {"ABC": {"networks": [{
            "network": "Solana", "contractAddress": mint,
        }]}}
        with mock.patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", True):
            self.assertIsNone(bot.verify_network(
                "testcex", currency_data, "ABC", "solana", "cex2dex", mint, 2.0
            ))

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


class SolanaSupportTests(unittest.TestCase):
    mint = "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v"
    wrapped_sol = "So11111111111111111111111111111111111111112"

    def test_solana_addresses_and_default_chain_are_recognized(self):
        self.assertIn("solana", bot.CHAINS)
        self.assertEqual(bot.solana_address(self.mint), self.mint)
        self.assertEqual(bot.token_address("solana", self.wrapped_sol), self.wrapped_sol)
        self.assertEqual(bot.solana_address("0" * 32), "")

    def test_coingecko_exact_mint_and_symbol_are_required(self):
        with mock.patch.object(bot, "CG_READY", True), mock.patch.object(
            bot, "CG_INDEX", {("solana", self.mint): [("usdc", "USDC", "USD Coin")]}
        ):
            self.assertTrue(bot.contract_is_verified("solana", self.mint, "USDC"))
            self.assertFalse(bot.contract_is_verified("solana", self.mint, "OTHER"))

    def test_solana_decimals_are_read_from_a_valid_spl_mint_account(self):
        raw = bytearray(82)
        raw[44], raw[45] = 6, 1
        response = {"result": {"value": {
            "owner": "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA",
            "data": [base64.b64encode(raw).decode(), "base64"],
        }}}
        with mock.patch.object(bot, "http_json", return_value=response) as request:
            self.assertEqual(bot.token_decimals("solana", self.mint), 6)
        self.assertEqual(request.call_args.args[:2], ("POST", "https://api.mainnet-beta.solana.com"))
        self.assertEqual(request.call_args.kwargs["json"]["method"], "getAccountInfo")
        bot.DECIMALS_CACHE.pop(("solana", self.mint), None)

    def test_non_token_program_account_cannot_pass_mint_verification(self):
        raw = bytearray(82)
        raw[44], raw[45] = 6, 1
        response = {"result": {"value": {
            "owner": "11111111111111111111111111111111",
            "data": [base64.b64encode(raw).decode(), "base64"],
        }}}
        with mock.patch.object(bot, "http_json", return_value=response):
            with self.assertRaisesRegex(ValueError, "token program is invalid"):
                bot.token_decimals("solana", self.mint)

    def test_quote_uses_jupiter_without_taker_or_transaction(self):
        response = {"inputMint": self.mint, "outputMint": self.wrapped_sol,
                    "inAmount": "1000000", "outAmount": "17000000",
                    "routePlan": [{"swapInfo": {}}], "transaction": None, "taker": None}
        with mock.patch.object(bot.LIMITER_JUPITER, "wait"), mock.patch.object(
            bot, "http_json", return_value=response
        ) as request:
            self.assertEqual(bot.jupiter_quote(self.mint, self.wrapped_sol, 1_000_000), (17_000_000, 0.0))
        self.assertEqual(request.call_args.args[:2], ("GET", "https://api.jup.ag/swap/v2/order"))
        self.assertEqual(request.call_args.kwargs["params"], {
            "inputMint": self.mint, "outputMint": self.wrapped_sol, "amount": "1000000"
        })
        self.assertNotIn("taker", request.call_args.kwargs["params"])

    def test_confirmed_profit_uses_jupiter_output_and_actual_cex_depth_both_ways(self):
        pool = {"addr": self.wrapped_sol, "risky": True}
        with mock.patch.object(bot, "token_decimals", return_value=0), mock.patch.object(
            bot, "jupiter_quote", side_effect=[(12, 0.0), (12_000_000, 0.0)]
        ), mock.patch.object(bot, "orderbook_sell_vwap", return_value=1.0), mock.patch.object(
            bot, "cex_fee_pct", return_value=0.0
        ), mock.patch.object(bot, "gas_cost", return_value=0.0), mock.patch.multiple(
            bot, TRADE_SIZE=10, SLIPPAGE=0, MEME_SLIPPAGE=2
        ):
            dex_to_cex = bot.confirmed_net("dex2cex", "bingx", "ABC", "solana", pool,
                                           1.0, 1.0, 0.0, mock.Mock(), "ABC/USDT")
            cex_to_dex = bot.confirmed_net("cex2dex", "bingx", "ABC", "solana", pool,
                                           1.0, 1.0, 0.0, mock.Mock(), "ABC/USDT")
        self.assertAlmostEqual(dex_to_cex, 18.0)
        self.assertAlmostEqual(cex_to_dex, 18.0)

    def test_final_meme_confirmation_rejects_below_eight_percent(self):
        row = (9.0, "ABC", "bingx", "solana", "dex2cex", 1.0, 1.0, True, 1.0,
               {"addr": self.wrapped_sol}, True, {"fee_usd": 0.0, "network_confirmed": True, "deposit_open": True}, mock.Mock(), "ABC/USDT")
        with mock.patch.multiple(bot, WALLET_MAX=25, MEME_MIN_NET=8), mock.patch.object(
            bot, "confirmed_net", side_effect=[7.99, 8.0]
        ):
            rejected = bot.verify_wallet([row])
            accepted = bot.verify_wallet([row])
        self.assertEqual(rejected, [])
        self.assertEqual(accepted[0][0], 8.0)

    def test_quote_rejects_any_response_containing_a_transaction(self):
        response = {"inputMint": self.mint, "outputMint": self.wrapped_sol,
                    "inAmount": "1", "outAmount": "1", "routePlan": [{}],
                    "transaction": "unsigned-bytes", "taker": None}
        with mock.patch.object(bot.LIMITER_JUPITER, "wait"), mock.patch.object(
            bot, "http_json", return_value=response
        ):
            with self.assertRaisesRegex(ValueError, "unexpectedly includes a transaction"):
                bot.jupiter_quote(self.mint, self.wrapped_sol, 1)

    def test_solana_cex_network_availability_stays_unchecked(self):
        with mock.patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", False), mock.patch.object(
            bot, "UNKNOWN_CEX_WITHDRAW_FEE_USD", 1.0
        ):
            withdraw = bot.verify_network("bingx", {}, "ABC", "solana", "cex2dex", self.mint, 1)
            deposit = bot.verify_network("bingx", {}, "ABC", "solana", "dex2cex", self.mint, 1)
        self.assertEqual(withdraw["fee_usd"], 1.0)
        self.assertEqual(deposit["fee_usd"], 0.0)
        self.assertFalse(withdraw["network_confirmed"])

    def test_alert_names_jupiter_and_solana_as_the_dex_venue(self):
        self.assertTrue(
            bot.format_alert((0, "ABC", "bingx", "solana", "dex2cex")).startswith(
                "ABC | شراء من: Jupiter (Solana) | بيع إلى: BingX"
            )
        )


class LiquidityVolumeTests(unittest.TestCase):
    def test_low_liquidity_is_reported_in_confirmed_dex_alert_without_hiding_opportunity(self):
        row = (12.0, "ABC", "bingx", "bsc", "dex2cex", 1, 1, True, 1,
               {"liq": 250, "vol": 40, "txn": 3})
        message = bot.format_alert(row)
        self.assertIn("سيولة مجمع DEX", message)
        self.assertIn("ضعيفة جداً", message)
        self.assertIn("قد تسبب انزلاقاً سعرياً وصعوبة في تنفيذ الكمية", message)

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

    def test_normal_pools_are_not_filtered_by_zero_daily_volume_or_transactions(self):
        pool = {"liq": 125, "vol": 0, "txn": 0, "age_h": 24}
        with mock.patch.multiple(
            bot, MEME_MODE=False, MIN_LIQ=0, MIN_VOL=50000,
            MIN_TXNS=100, MIN_AGE_H=24
        ):
            self.assertEqual(bot.pool_tier(pool), "normal")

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

    def test_zero_liquidity_solana_pool_is_discovered(self):
        response = mock.Mock(status_code=200)
        response.json.return_value = {"pairs": [{
            "chainId": "solana", "baseToken": {"symbol": "ABC", "address": "So11111111111111111111111111111111111111112"},
            "priceUsd": "1.0", "liquidity": {"usd": 0}, "volume": {"h24": 0},
            "txns": {"h24": {"buys": 0, "sells": 0}}, "pairCreatedAt": 1,
        }]}
        with mock.patch.object(bot.LIMITER_DEX, "wait"), mock.patch.object(bot.requests, "get", return_value=response):
            pools = bot.dex_pools("ABC")
        self.assertEqual(pools["solana"]["liq"], 0)
        self.assertEqual(pools["solana"]["txn"], 0)


class HtxOrderbookDepthTests(unittest.TestCase):
    def test_htx_depth_uses_supported_limit_at_or_above_requested(self):
        htx = mock.Mock(id="htx")
        self.assertEqual(bot.exchange_orderbook_limit(htx, 100), 150)
        self.assertEqual(bot.exchange_orderbook_limit(htx, 20), 20)
        self.assertEqual(bot.exchange_orderbook_limit(htx, 7), 10)
        self.assertEqual(bot.exchange_orderbook_limit(htx, 200), 150)

    def test_other_exchanges_keep_configured_depth(self):
        exchange = mock.Mock(id="okx")
        self.assertEqual(bot.exchange_orderbook_limit(exchange, 100), 100)

    def test_htx_orderbook_fetch_uses_supported_limit(self):
        exchange = mock.Mock(id="htx", has={"fetchOrderBook": True})
        exchange.fetch_order_book.return_value = {"bids": [[1, 20]], "asks": [[1.1, 20]]}
        with mock.patch.multiple(bot, TRADE_SIZE=10, ORDERBOOK_DEPTH=100):
            self.assertEqual(bot.orderbook_prices(exchange, "ABC/USDT"), (1, 1.1))
        self.assertEqual(exchange.fetch_order_book.call_args.kwargs["limit"], 150)


class OrderbookFailureDiagnosticTests(unittest.TestCase):
    def test_provider_error_detail_is_logged_once_per_exchange(self):
        class BadRequest(Exception):
            pass

        class FakeExchange:
            id = "htx"
            has = {"fetchOrderBook": True}
            def fetch_order_book(self, pair, limit=20):
                raise BadRequest("invalid symbol format from provider")

        exchange = FakeExchange()
        output = io.StringIO()
        with mock.patch.object(bot, "ORDERBOOK_ERROR_LOGGED", set()), redirect_stderr(output):
            self.assertIsNone(bot.orderbook_prices(exchange, "ABC/USDT"))
            self.assertIsNone(bot.orderbook_prices(exchange, "DEF/USDT"))
        logged = output.getvalue()
        self.assertIn("BadRequest", logged)
        self.assertIn("invalid symbol format from provider", logged)
        self.assertEqual(logged.count("order book unavailable"), 1)


class OrderbookBatchTests(unittest.TestCase):
    def test_books_overlap_across_exchanges_but_stay_serial_within_each(self):
        barrier = threading.Barrier(2, timeout=3)
        lock = threading.Lock()
        active = {"alpha": 0, "beta": 0}
        maximum = {"alpha": 0, "beta": 0}
        first_request = set()
        clients = {name: mock.Mock(id=name) for name in active}

        def read_book(client, pair):
            exchange = client.id
            with lock:
                active[exchange] += 1
                maximum[exchange] = max(maximum[exchange], active[exchange])
                wait_for_peer = exchange not in first_request
                first_request.add(exchange)
            try:
                if wait_for_peer:
                    barrier.wait()
                time.sleep(0.01)
                return (1.0, 1.1)
            finally:
                with lock:
                    active[exchange] -= 1

        with mock.patch.object(bot, "CEX_WORKERS", 2), \
             mock.patch.object(bot, "new_orderbook_client", side_effect=lambda name, fallback: (clients[name], True)), \
             mock.patch.object(bot, "orderbook_prices", side_effect=read_book):
            cache, metrics = bot.fetch_orderbook_batch(
                {"alpha": ["A/USDT", "A/USDT", "B/USDT"], "beta": ["C/USDT"]},
                clients,
            )

        self.assertEqual(metrics["requested"], 3)
        self.assertEqual(metrics["succeeded"], 3)
        self.assertEqual(metrics["failed"], 0)
        self.assertEqual(metrics["workers"], 2)
        self.assertEqual(maximum, {"alpha": 1, "beta": 1})
        self.assertEqual(len(cache), 3)

    def test_worker_failure_is_isolated_from_other_exchanges(self):
        clients = {name: mock.Mock(id=name) for name in ("alpha", "beta")}
        with mock.patch.object(bot, "CEX_WORKERS", 2), \
             mock.patch.object(bot, "new_orderbook_client", side_effect=lambda name, fallback: (
                 (_ for _ in ()).throw(RuntimeError("simulated setup failure"))
                 if name == "alpha" else (clients[name], True)
             )), \
             mock.patch.object(bot, "orderbook_prices", return_value=(1.0, 1.1)):
            cache, metrics = bot.fetch_orderbook_batch(
                {"alpha": ["A/USDT"], "beta": ["B/USDT"]}, clients,
            )

        self.assertIsNone(cache[("alpha", "A/USDT")])
        self.assertEqual(cache[("beta", "B/USDT")], (1.0, 1.1))
        self.assertEqual(metrics["by_exchange"]["alpha"]["failed"], 1)
        self.assertEqual(metrics["by_exchange"]["beta"]["succeeded"], 1)

    def test_orderbook_client_reinitializes_using_original_exchange_alias(self):
        fallback = mock.Mock(id="gate")
        fresh = mock.Mock(id="gate")
        with mock.patch.object(bot, "EXCHANGE_REQUEST_NAMES", {"gate": "gateio"}), \
             mock.patch.object(bot, "create_exchange", return_value=("gate", fresh)) as create, \
             mock.patch.object(bot, "retry_exchange_call", side_effect=lambda call, *args: call()) as retry:
            client, reinitialized = bot.new_orderbook_client("gate", fallback)

        self.assertIs(client, fresh)
        self.assertTrue(reinitialized)
        create.assert_called_once_with("gateio")
        retry.assert_called_once()


class ActualDepthTests(unittest.TestCase):
    def test_confirmed_quote_applies_extra_meme_slippage(self):
        pool = {"addr": "0x" + "1" * 40, "risky": True, "goplus_security": {"known": True, "blocked": False, "buy_tax": 0.0, "sell_tax": 0.0, "transfer_tax": 0.0}}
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
        pool = {"addr": "0x" + "1" * 40, "risky": True, "goplus_security": {"known": True, "blocked": False, "buy_tax": 0.0, "sell_tax": 0.0, "transfer_tax": 0.0}}
        with mock.patch.object(bot, "token_decimals", return_value=0), mock.patch.object(
            bot, "kyber_quote", return_value=(15, 0)
        ), mock.patch.object(bot, "orderbook_sell_vwap", return_value=None) as depth:
            with self.assertRaisesRegex(ValueError, "cannot fill"):
                bot.confirmed_net("dex2cex", "bingx", "ABC", "bsc", pool, 1, 1.1, 0, object(), "ABC/USDT")
        self.assertEqual(depth.call_args.args[2], 15)

    def test_orderbook_checks_use_configured_deeper_snapshot(self):
        exchange = mock.Mock(id="testcex", has={"fetchOrderBook": True})
        exchange.fetch_order_book.return_value = {"bids": [[1, 20]], "asks": [[1.1, 20]]}
        with mock.patch.multiple(bot, TRADE_SIZE=10, ORDERBOOK_DEPTH=123):
            self.assertEqual(bot.orderbook_prices(exchange, "ABC/USDT"), (1, 1.1))
            self.assertEqual(bot.orderbook_sell_vwap(exchange, "ABC/USDT", 5), 1)
        self.assertEqual(exchange.fetch_order_book.call_count, 2)
        self.assertEqual([call.kwargs["limit"] for call in exchange.fetch_order_book.call_args_list], [123, 123])

    def test_orderbook_retries_only_with_configured_bounded_policy(self):
        class RateLimitExceeded(Exception):
            pass

        exchange = mock.Mock(id="testcex", has={"fetchOrderBook": True})
        exchange.fetch_order_book.side_effect = [
            RateLimitExceeded("rate limit"),
            {"bids": [[1, 20]], "asks": [[1.1, 20]]},
        ]
        with mock.patch.object(bot, "MAX_CEX_RETRIES", 1), mock.patch.object(bot.time, "sleep") as sleep:
            result = bot.orderbook_prices(exchange, "ABC/USDT")

        self.assertEqual(result, (1.0, 1.1))
        self.assertEqual(exchange.fetch_order_book.call_count, 2)
        sleep.assert_called_once_with(10)

    def test_sell_orderbook_uses_the_same_bounded_retry_policy(self):
        class RateLimitExceeded(Exception):
            pass

        exchange = mock.Mock(id="testcex", has={"fetchOrderBook": True})
        exchange.fetch_order_book.side_effect = [
            RateLimitExceeded("rate limit"), {"bids": [[1, 10]], "asks": []},
        ]
        with mock.patch.object(bot, "MAX_CEX_RETRIES", 1), mock.patch.object(bot.time, "sleep") as sleep:
            result = bot.orderbook_sell_vwap(exchange, "ABC/USDT", 5)

        self.assertEqual(result, 1.0)
        self.assertEqual(exchange.fetch_order_book.call_count, 2)
        sleep.assert_called_once_with(10)


class TelegramTests(unittest.TestCase):
    def test_alert_names_currency_and_buy_sell_venues(self):
        self.assertTrue(bot.format_alert((0, "ABC", "bingx", "bsc", "dex2cex")).startswith(
            "ABC | شراء من: KyberSwap (BSC) | بيع إلى: BingX"
        ))
        self.assertTrue(bot.format_alert((0, "ABC", "bingx", "bsc", "cex2dex")).startswith(
            "ABC | شراء من: BingX | بيع إلى: KyberSwap (BSC)"
        ))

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

    def test_long_alert_batch_is_split_under_telegram_utf16_limit(self):
        alerts = ["🪙" + "A" * 2000, "⚠️" + "B" * 2000, "🧪" + "C" * 5000]
        responses = []
        for _ in range(len(bot.split_telegram_messages(alerts))):
            response = mock.Mock(ok=True, status_code=200)
            response.json.return_value = {"ok": True}
            responses.append(response)
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", side_effect=responses) as post, mock.patch.object(
            bot.time, "sleep"
        ):
            self.assertTrue(bot.send_alerts(alerts))
        sent = [call.kwargs["json"]["text"] for call in post.call_args_list]
        self.assertGreater(len(sent), 1)
        self.assertTrue(all(bot._utf16_units(text) <= 3900 for text in sent))
        self.assertEqual("".join(sent).replace("\n", ""), "".join(alerts))

    def test_rejected_telegram_send_returns_false(self):
        response = mock.Mock(ok=False, status_code=500)
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", return_value=response):
            self.assertFalse(bot.send_alerts(["ABC | شراء من: BingX | بيع إلى: KyberSwap (BSC)"]))

    def test_send_log_does_not_mislabel_diagnostic_as_verified_route_alert(self):
        response = mock.Mock(ok=True, status_code=200)
        response.json.return_value = {"ok": True}
        with mock.patch.object(bot, "TG_TOKEN", "test-token"), mock.patch.object(
            bot, "TG_CHAT", "test-chat"
        ), mock.patch.object(bot.requests, "post", return_value=response), mock.patch(
            "builtins.print"
        ) as output:
            self.assertTrue(bot.send_alerts(["تقرير حالة الفحص"]))
        logged = " ".join(str(call.args[0]) for call in output.call_args_list)
        self.assertIn("notification item(s)", logged)
        self.assertNotIn("verified route alert", logged)


class ZRunnerMergeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.original_functions = {
            name: getattr(bot, name) for name in ("format_alert", "load_coingecko", "dex_pools")
        }
        cls.original_verify_network_ref = {"function": bot.verify_network}
        cls.original_exchanges = bot.EXCHANGES
        cls.runner = importlib.import_module("arb_run")

    @classmethod
    def tearDownClass(cls):
        for name, function in cls.original_functions.items():
            setattr(bot, name, function)

    def test_runner_keeps_network_checks_disabled_and_avoids_lbank_v2(self):
        source = Path(self.runner.__file__).read_text(encoding="utf-8")
        self.assertIs(bot.verify_network, self.original_verify_network_ref["function"])
        self.assertIs(bot.EXCHANGES, self.original_exchanges)
        self.assertNotIn("withdrawConfigs.do", source)
        self.assertNotIn("/v2/", source)

    def test_rich_alert_names_both_venues_and_marks_transfer_status_unchecked(self):
        address = "0x" + "a" * 40
        row = (
            8.25, "MOON", "bingx", "bsc", "cex2dex", 1.01, 1.02, True, 0.99,
            {"liq": 0, "vol": 0, "age_h": 72, "addr": address, "url": "https://dex.example/pool"},
            True, {"fee_usd": 1.0, "network_confirmed": False}, mock.Mock(), "MOON/USDT",
        )
        with mock.patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", False):
            text = self.runner.format_alert(row)
        self.assertIn("شراء من: BingX | بيع إلى: KyberSwap (BSC)", text)
        self.assertIn("+8.25%", text)
        self.assertIn(address, text)
        self.assertIn("تفعيل السحب على الشبكة لدى المنصة غير مؤكد", text)
        self.assertIn("عمر ≥72 ساعة", text)
        self.assertNotIn("يدعم السحب", text)

    def test_pancakeswap_alert_includes_manual_bitget_wallet_link_only(self):
        address = "0x" + "a" * 40
        row = (
            6.5, "CAKE", "bingx", "bsc", "dex2cex", 1.01, 1.02, True, 0.99,
            {"liq": 100000, "vol": 50000, "age_h": 72, "addr": address,
             "dex": "pancakeswap-v3", "url": "https://dexscreener.com/bsc/pair"},
            False, {"network_confirmed": False},
        )
        alert = self.runner.format_alert(row)
        self.assertIn("مصدر بيانات المجمع: PancakeSwap", alert)
        self.assertIn("bkcode.vip", alert)
        self.assertIn("للمراجعة اليدوية فقط", alert)
        self.assertNotIn("sendTransaction", alert)

    def test_address_fallback_replaces_unverified_symbol_lookalike(self):
        correct = "0x" + "a" * 40
        lookalike = "0x" + "b" * 40
        verified_pool = {"addr": correct, "liq": 0, "vol": 0, "txn": 0, "age_h": 72}
        with mock.patch.object(self.runner, "_orig_dex_pools", return_value={"bsc": {"addr": lookalike}}), \
             mock.patch.object(self.runner, "SYM_ADDR", {"MOON": {"bsc": [correct]}}), \
             mock.patch.object(bot, "CHAINS", ["bsc"]), \
             mock.patch.object(bot, "contract_is_verified", side_effect=lambda chain, address, symbol: address == correct), \
             mock.patch.object(self.runner, "pool_by_address", return_value=verified_pool) as lookup:
            pools = self.runner.dex_pools("MOON")
        self.assertEqual(pools["bsc"]["addr"], correct)
        lookup.assert_called_once_with("MOON", "bsc", [correct])

    def test_coincarp_contract_fallback_is_added_without_removing_coingecko_addresses(self):
        coingecko = "0x" + "a" * 40
        coincarp = "0x" + "b" * 40
        with mock.patch.object(self.runner, "_orig_dex_pools", return_value={}), \
             mock.patch.object(self.runner, "SYM_ADDR", {"MOON": {"bsc": [coingecko]}}), \
             mock.patch.object(bot, "COINCARP_ADDR", {"MOON": {"bsc": [coincarp]}}), \
             mock.patch.object(bot, "CHAINS", ["bsc"]), \
             mock.patch.object(bot, "contract_is_verified", return_value=False), \
             mock.patch.object(self.runner, "pool_by_address", return_value=None) as lookup:
            self.runner.dex_pools("MOON")
        lookup.assert_called_once_with("MOON", "bsc", sorted([coingecko, coincarp]))

    def test_address_lookup_discards_unlisted_contracts(self):
        correct = "0x" + "c" * 40
        lookalike = "0x" + "d" * 40
        response = mock.Mock(status_code=200)
        response.json.return_value = [
            {"baseToken": {"symbol": "MOON", "address": lookalike}, "priceUsd": "1", "liquidity": {"usd": 1000}},
            {"baseToken": {"symbol": "MOON", "address": correct}, "priceUsd": "2", "liquidity": {"usd": 0}},
        ]
        with mock.patch.object(bot.LIMITER_DEX, "wait"), mock.patch.object(
            self.runner.requests, "get", return_value=response
        ):
            pool = self.runner.pool_by_address("MOON", "bsc", [correct])
        self.assertEqual(pool["addr"], correct)
        self.assertEqual(pool["liq"], 0)


if __name__ == "__main__":
    unittest.main()


class CexCexArbitrageTests(unittest.TestCase):
    def setUp(self):
        self.books = {
            "alpha": {"COIN": (10.0, 10.1, 100000, True, "COIN/USDT")},
            "beta": {"COIN": (10.5, 10.6, 100000, True, "COIN/USDT")},
        }

    def test_candidates_find_spread_after_fees(self):
        with mock.patch.multiple(bot, CEX_CEX_ENABLED=True, CEX_CEX_MIN_NET_PCT=0.1,
                                 TRADE_SIZE=10, EXTRA_COST=0,
                                 FEES={"alpha": 0.1, "beta": 0.1}):
            rows = bot.cex_cex_candidates(self.books)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["buy_exchange"], "alpha")
        self.assertEqual(rows[0]["sell_exchange"], "beta")

    def test_candidates_do_not_compare_different_quote_currencies(self):
        books = {
            "alpha": {"COIN": (10.0, 10.1, 100000, True, "COIN/USDT")},
            "beta": {"COIN": (10.5, 10.6, 100000, True, "COIN/USDC")},
        }
        with mock.patch.multiple(bot, CEX_CEX_ENABLED=True, CEX_CEX_MIN_NET_PCT=0,
                                 TRADE_SIZE=10, EXTRA_COST=0):
            self.assertEqual(bot.cex_cex_candidates(books), [])

    def test_cex_cex_requires_same_open_network_and_contract(self):
        candidate = {"symbol":"COIN","buy_exchange":"alpha","sell_exchange":"beta"}
        address = "0x" + "a" * 40
        rows = {
            "alpha":[{"chain":"ethereum","wd":True,"contract":address,"fee":0.01,"fee_asset":"COIN","fee_known":True}],
            "beta":[{"chain":"ethereum","dep":True,"contract":address,"fee":0,"fee_asset":"COIN","fee_known":True}],
        }
        with mock.patch.object(bot, "cex_network_records", side_effect=lambda currency, symbol: rows[currency["exchange"]]), mock.patch.object(bot, "BINGX_NETWORKS", {}):
            route = bot.cex_cex_transfer_route(candidate, {"alpha":{"COIN":{"exchange":"alpha"}},"beta":{"COIN":{"exchange":"beta"}}}, 1.0, 10.0)
        self.assertIsNotNone(route)
        self.assertEqual(route["chain"], "ethereum")
        self.assertAlmostEqual(route["fee_usd"], 0.1)

    def test_cex_cex_rejects_unknown_or_mismatched_transfer(self):
        candidate = {"symbol":"COIN","buy_exchange":"alpha","sell_exchange":"beta"}
        rows = {
            "alpha":[{"chain":"ethereum","wd":None,"contract":"0x" + "a"*40,"fee":0,"fee_asset":"COIN","fee_known":True}],
            "beta":[{"chain":"ethereum","dep":True,"contract":"0x" + "b"*40,"fee":0,"fee_asset":"COIN","fee_known":True}],
        }
        with mock.patch.object(bot, "cex_network_records", side_effect=lambda currency, symbol: rows[currency["exchange"]]), mock.patch.object(bot, "BINGX_NETWORKS", {}):
            route = bot.cex_cex_transfer_route(candidate, {"alpha":{"COIN":{"exchange":"alpha"}},"beta":{"COIN":{"exchange":"beta"}}}, 1.0, 10.0)
        self.assertIsNone(route)

    def test_confirmation_uses_both_orderbooks_and_fees(self):
        candidate = {"buy_exchange": "alpha", "sell_exchange": "beta"}
        with mock.patch.multiple(bot, TRADE_SIZE=10, EXTRA_COST=0, MAX_SPREAD=30,
                                 FEES={"alpha": 0.1, "beta": 0.1}):
            net = bot.cex_cex_confirmed_net(candidate, (9.9, 10.0), 10.6, {"fee_usd":0})
        self.assertIsNotNone(net)
        self.assertGreater(net, 4.0)

    def test_confirmation_rejects_missing_orderbook(self):
        candidate = {"buy_exchange": "alpha", "sell_exchange": "beta"}
        with mock.patch.multiple(bot, TRADE_SIZE=10, EXTRA_COST=0, MAX_SPREAD=30):
            self.assertIsNone(bot.cex_cex_confirmed_net(candidate, None, 10.6, {"fee_usd":0}))

    def test_alert_discloses_unconfirmed_transfers_and_read_only_mode(self):
        message = bot.format_cex_cex_alert({
            "symbol": "COIN", "quote": "USDT", "buy_exchange": "alpha",
            "sell_exchange": "beta", "buy_pair": "COIN/USDT", "sell_pair": "COIN/USDT",
        }, 1.25)
        self.assertIn("لم يتم التأكد", message)
        self.assertIn("لم ينفذ أي عملية شراء أو بيع", message)
        self.assertIn("صافي الربح التقديري", message)
        self.assertIn("دفتر الطلبات", message)


    def test_candidates_respect_stablecoin_blocklist(self):
        books = {
            "alpha": {"USDC": (0.99, 1.0, 100000, True, "USDC/USDT")},
            "beta": {"USDC": (1.1, 1.11, 100000, True, "USDC/USDT")},
        }
        with mock.patch.multiple(bot, CEX_CEX_ENABLED=True, CEX_CEX_MIN_NET_PCT=0,
                                 TRADE_SIZE=10, EXTRA_COST=0, BLOCKLIST={"USDC"}):
            self.assertEqual(bot.cex_cex_candidates(books), [])



class SafetyRegressionTests(unittest.TestCase):
    def test_spot_classifier_rejects_derivatives_including_spot_lookalike_symbols(self):
        self.assertTrue(bot.is_spot_market({"type": "spot", "active": True}, "ABC/USDT"))
        self.assertTrue(bot.is_spot_market({"spot": True, "active": True}, "ABC/USDT"))
        for market, symbol in (
            ({"type": "swap", "spot": False, "active": True}, "ABC/USDT:USDT"),
            ({"type": "future", "active": True}, "ABC/USDT"),
            ({"type": "option", "active": True}, "ABC/USDT"),
            ({"type": "spot", "spot": False, "active": True}, "ABC/USDT"),
            ({"type": "spot", "active": False}, "ABC/USDT"),
            ({}, "ABC/USDT"),
        ):
            with self.subTest(market=market, symbol=symbol):
                self.assertFalse(bot.is_spot_market(market, symbol))

    def test_failed_dex_lookup_is_queued_then_removed_after_successful_retry(self):
        state = {"nodex": {}, "dex_retry_queue": []}
        found = {"ALPHA": {}}
        with mock.patch.multiple(bot, BUDGET_MIN=1, THREADS=1, DIAG_EVERY_MIN=0), \
             mock.patch.object(bot, "dex_pools", side_effect=RuntimeError("temporary provider outage")):
            first = bot.scan_dex_queries(["ALPHA"], found, state, 100.0)

        self.assertEqual(first["dex_lookup_failures"], 1)
        self.assertEqual(state["dex_retry_queue"], ["ALPHA"])
        self.assertNotIn("ALPHA", state["nodex"])

        recovered = {"bsc": {"symbol": "ALPHA"}}
        with mock.patch.multiple(bot, BUDGET_MIN=1, THREADS=1, DIAG_EVERY_MIN=0), \
             mock.patch.object(bot, "dex_pools", return_value=recovered):
            second = bot.scan_dex_queries(["ALPHA"], found, state, 200.0)

        self.assertEqual(second["dex_lookup_failures"], 0)
        self.assertEqual(state["dex_retry_queue"], [])
        self.assertEqual(found["ALPHA"], recovered)

    def test_coincarp_watch_only_assets_never_enter_cex_market_universe(self):
        with mock.patch.object(bot, "CG_READY", True), mock.patch.object(
            bot, "CG_SYMBOLS", {"LISTED"}
        ):
            dex_symbols, watch_only = bot.coincarp_dex_universe(
                {"LISTED"}, {"LISTED", "WATCH"}, []
            )

        self.assertIn("WATCH", dex_symbols)
        self.assertEqual(watch_only, ["WATCH"])
        self.assertNotIn("WATCH", {"LISTED"})

    def test_unknown_or_unverified_network_cannot_be_mislabeled_as_confirmed(self):
        with mock.patch.object(bot, "REQUIRE_CONFIRMED_NETWORK", False), \
             mock.patch.object(bot, "UNKNOWN_CEX_WITHDRAW_FEE_USD", 1.0), \
             mock.patch.object(bot, "BINGX_NETWORKS", {}):
            result = bot.verify_network(
                "bingx", {}, "UNKNOWN", "bsc", "cex2dex",
                "0x" + "1" * 40, 1.0
            )

        self.assertIsNotNone(result)
        self.assertFalse(result["network_confirmed"])
