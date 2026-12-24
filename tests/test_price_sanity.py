import unittest
from unittest.mock import patch
from price_sanity import compare_reference_price


class Response:
    def __init__(self, payload): self.payload = payload
    def raise_for_status(self): pass
    def json(self): return self.payload


class PriceSanityTests(unittest.TestCase):
    def test_reference_deviation_is_blocked(self):
        with patch("price_sanity.requests.get", return_value=Response({"data": {"attributes": {"price_usd": "1.0"}}})):
            result = compare_reference_price("ethereum", "0xabc", 1.5, 20)
        self.assertTrue(result["known"])
        self.assertTrue(result["blocked"])
        self.assertAlmostEqual(result["deviation_pct"], 50)

    def test_close_reference_passes(self):
        with patch("price_sanity.requests.get", return_value=Response({"data": {"attributes": {"price_usd": "1.0"}}})):
            result = compare_reference_price("ethereum", "0xdef", 1.05, 20)
        self.assertTrue(result["known"])
        self.assertFalse(result["blocked"])

    def test_missing_reference_is_unknown_not_approved(self):
        with patch("price_sanity.requests.get", side_effect=TimeoutError()):
            result = compare_reference_price("ethereum", "0xghi", 1.0, 20)
        self.assertFalse(result["known"])
        self.assertFalse(result["blocked"])

    def test_invalid_price_is_unknown(self):
        result = compare_reference_price("ethereum", "0xjkl", 0, 20)
        self.assertFalse(result["known"])


if __name__ == "__main__":
    unittest.main()
