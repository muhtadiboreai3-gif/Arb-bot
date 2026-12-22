import unittest
from unittest import mock

from lbank_v3 import LBankV3
import arb_alert_bot as bot


class LBankV3Tests(unittest.TestCase):
    def setUp(self):
        self.session = mock.Mock()
        self.adapter = LBankV3(session=self.session)
        self.rows = [{"symbol": "btc_usdt", "category": "spot", "baseCoin": "btc", "quoteCoin": "usdt", "status": "online", "state": 1}]

    @staticmethod
    def response(data):
        response = mock.Mock()
        response.json.return_value = {"code": 200, "data": data}
        return response

    def test_endpoints_and_missing_ticker_prices(self):
        self.session.post.side_effect = [self.response({"list": self.rows}), self.response({"list": [
            {"s": "btc_usdt", "c": "100", "u": "0", "b": "", "a": ""}
        ]})]
        with mock.patch("lbank_v3.time.sleep"):
            markets = self.adapter.load_markets()
            tickers = self.adapter.fetch_tickers()
        self.assertTrue(markets["BTC/USDT"]["active"])
        self.assertEqual(tickers["BTC/USDT"]["bid"], "")
        first = self.session.post.call_args_list[0]
        self.assertTrue(first.args[0].endswith("/api/v3/market/symbols"))
        self.assertGreaterEqual(len(first.kwargs["headers"]["ex-timestamp"]), 18)
        self.assertNotIn("api-key", first.kwargs["headers"])

    def test_depth_transforms_v3_levels_and_checks_quantity(self):
        self.adapter.markets = {"BTC/USDT": {"id": "btc_usdt"}}
        self.session.post.return_value = self.response({"bids": [{"price": "1", "quantity": "10"}],
                                                        "asks": [{"price": "1.1", "quantity": "10"}]})
        self.assertEqual(bot.orderbook_sell_vwap(self.adapter, "BTC/USDT", 10), 1)
        self.assertIsNone(bot.orderbook_sell_vwap(self.adapter, "BTC/USDT", 11))
        request = self.session.post.call_args
        self.assertTrue(request.args[0].endswith("/api/v3/market/depth"))
        self.assertEqual(request.kwargs["json"]["symbol"], "btc_usdt")

    def test_absent_ticker_still_includes_active_market(self):
        self.session.post.side_effect = [self.response({"list": self.rows}), self.response({"list": []})]
        with mock.patch.object(bot, "create_exchange", return_value=("lbank", self.adapter)), mock.patch("lbank_v3.time.sleep"):
            _, _, markets = bot.fetch_exchange("lbank")
        self.assertIn("BTC", markets)
        self.assertEqual(markets["BTC"][2], 0)

    def test_api_error_is_not_silently_accepted(self):
        response = mock.Mock()
        response.json.return_value = {"code": 1710005, "message": "Timestamp missing"}
        self.session.post.return_value = response
        with self.assertRaisesRegex(RuntimeError, "1710005"):
            self.adapter.load_markets()


if __name__ == "__main__":
    unittest.main()
