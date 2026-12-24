import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import market_ws


class MarketWebSocketTests(unittest.TestCase):
    def test_symbol_list_is_normalized_and_deduplicated(self):
        with mock.patch.dict("os.environ", {"WS_SYMBOLS": "btc-usdt,ETH/USDT,BTC_USDT"}):
            self.assertEqual(market_ws._symbols(), ["BTC/USDT", "ETH/USDT"])

    def test_depth_cache_and_full_size_vwap(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(market_ws, "CACHE_PATH", Path(tmp) / "depth.json"), \
                 mock.patch.object(market_ws, "_DISK_MTIME", 0.0), \
                 mock.patch.dict("os.environ", {"WS_STALE_AFTER_SECONDS": "8"}):
                market_ws._save_depth("binance", "BTC/USDT",
                                      [[100, 2], [99, 3]], [[101, 1], [102, 4]])
                depth = market_ws.get_cached_depth("binance", "BTC/USDT")
                self.assertIsNotNone(depth)
                self.assertAlmostEqual(market_ws.vwap_quote(depth["asks"], 150), 101.3245033113)
                self.assertAlmostEqual(market_ws.vwap_base(depth["bids"], 3), 99.6666666667)

    def test_vwap_returns_none_when_stream_depth_cannot_fill_requested_size(self):
        self.assertIsNone(market_ws.vwap_quote([[100, 1]], 500))
        self.assertIsNone(market_ws.vwap_base([[100, 1]], 2))


    def test_symbols_load_from_scanner_watchlist_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ws_symbols.txt"
            path.write_text("BTC/USDT\\nSOL/USDT\\n", encoding="utf-8")
            with mock.patch.dict("os.environ", {"ARB_WS_SYMBOLS_FILE": str(path), "WS_MAX_SYMBOLS": "2"}):
                self.assertEqual(market_ws._symbols(), ["BTC/USDT", "SOL/USDT"])

    def test_book_cache_rejects_invalid_and_stale_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(market_ws, "CACHE_PATH", Path(tmp) / "books.json"):
                with market_ws._LOCK:
                    market_ws._BOOKS.clear()
                market_ws._save("binance", "BTC/USDT", "100", "101")
                self.assertEqual(market_ws.get_cached_book("binance", "BTC/USDT")["bid"], 100.0)
                market_ws._save("binance", "BAD/USDT", "0", "1")
                self.assertIsNone(market_ws.get_cached_book("binance", "BAD/USDT"))
                with market_ws._LOCK:
                    market_ws._BOOKS["binance:BTC/USDT"]["ts"] = time.time() - 100
                self.assertIsNone(market_ws.get_cached_book("binance", "BTC/USDT", max_age=2))


if __name__ == "__main__":
    unittest.main()
