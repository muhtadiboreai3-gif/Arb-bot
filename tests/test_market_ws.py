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
