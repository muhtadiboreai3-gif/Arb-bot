import unittest
from tokensniffer_security import parse_tokensniffer_result


class TokenSnifferParserTests(unittest.TestCase):
    def payload(self, **changes):
        result = {
            "status": "ready", "message": "OK", "is_flagged": False,
            "is_suspect": False, "is_rugpull": False, "exploits": [],
            "metrics": {"score": 90, "swap_simulation": {"is_sellable": True}},
        }
        result.update(changes)
        return result

    def test_clean_result_passes(self):
        result = parse_tokensniffer_result(self.payload())
        self.assertTrue(result["known"])
        self.assertFalse(result["blocked"])

    def test_scam_flag_and_rugpull_block(self):
        self.assertTrue(parse_tokensniffer_result(self.payload(is_flagged=True))["blocked"])
        self.assertTrue(parse_tokensniffer_result(self.payload(is_rugpull=True))["blocked"])

    def test_unable_to_sell_blocks(self):
        result = parse_tokensniffer_result(self.payload(
            metrics={"score": 95, "swap_simulation": {"is_sellable": False}}))
        self.assertTrue(result["blocked"])

    def test_low_score_or_exploit_blocks(self):
        self.assertTrue(parse_tokensniffer_result(self.payload(
            metrics={"score": 40, "swap_simulation": {"is_sellable": True}}))["blocked"])
        self.assertTrue(parse_tokensniffer_result(self.payload(exploits=["honeypot"]))["blocked"])

    def test_pending_or_missing_metrics_fails_closed(self):
        self.assertTrue(parse_tokensniffer_result({"status": "pending"})["blocked"])
        self.assertFalse(parse_tokensniffer_result({"status": "pending"})["known"])


if __name__ == "__main__":
    unittest.main()
