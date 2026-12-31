import unittest
from unittest.mock import patch
import scan


class OrderbookQualityTests(unittest.TestCase):
    def setUp(self):
        self.book = {"bids": [[9.9, 5.0], [9.8, 8.0]], "asks": [[10.0, 4.0], [10.1, 9.0]]}

    def test_book_without_timestamp_is_not_confirmed_by_default(self):
        with patch.dict("os.environ", {"ORDERBOOK_ALLOW_UNKNOWN_TIMESTAMP": "0"}):
            result = scan._inspect_book_snapshot(self.book, now_ms=1_700_000_000_000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "orderbook_timestamp_missing")
        self.assertEqual(result["freshness"], "unknown")
        self.assertIsNone(result["age_ms"])

    def test_timestampless_book_can_be_opted_in_for_monitoring(self):
        with patch.dict("os.environ", {"ORDERBOOK_ALLOW_UNKNOWN_TIMESTAMP": "1"}):
            result = scan._inspect_book_snapshot(self.book, now_ms=1_700_000_000_000)
        self.assertTrue(result["ok"])
        self.assertEqual(result["freshness"], "unknown")

    def test_fresh_timestamped_book_passes(self):
        self.book["timestamp"] = 1_700_000_000_000
        result = scan._inspect_book_snapshot(self.book, max_age_ms=5000, now_ms=1_700_000_002_000)
        self.assertTrue(result["ok"])
        self.assertEqual(result["freshness"], "fresh")
        self.assertEqual(result["age_ms"], 2000)

    def test_stale_book_is_rejected(self):
        self.book["timestamp"] = 1_699_999_980_000
        result = scan._inspect_book_snapshot(self.book, max_age_ms=5000, now_ms=1_700_000_000_000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "stale_orderbook")

    def test_crossed_book_is_rejected(self):
        self.book["bids"] = [[10.2, 1.0]]
        self.book["asks"] = [[10.1, 1.0]]
        result = scan._inspect_book_snapshot(self.book)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "crossed_book")

    def test_missing_or_invalid_side_is_rejected(self):
        result = scan._inspect_book_snapshot({"bids": [], "asks": [[10, 1]]})
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "book_side_missing")

    def test_seconds_timestamp_is_supported(self):
        self.book["timestamp"] = 1_700_000_000
        result = scan._inspect_book_snapshot(self.book, max_age_ms=5000, now_ms=1_700_000_002_000)
        self.assertTrue(result["ok"])
        self.assertEqual(result["age_ms"], 2000)

    def test_far_future_timestamp_is_rejected(self):
        self.book["timestamp"] = 1_700_000_010_000
        result = scan._inspect_book_snapshot(self.book, max_age_ms=5000, now_ms=1_700_000_000_000)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "future_orderbook_timestamp")


if __name__ == "__main__":
    unittest.main()
