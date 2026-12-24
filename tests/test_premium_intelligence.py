import unittest

from premium_intelligence import analyze_verified_row, format_candidate_review


class PremiumIntelligenceTests(unittest.TestCase):
    def row(self, replacements=None):
        values = [2.0, "ABC", "binance", "ethereum", "dex2cex",
                  1.01, 1.02, True, 1.0,
                  {"liq": 750000, "vol": 2500000, "age_h": 240,
                   "addr": "0xabc"}, False, {"match": True}]
        for index, value in (replacements or {}).items():
            values[index] = value
        return tuple(values)

    def test_high_quality_candidate_scores_well(self):
        report = analyze_verified_row(self.row())
        self.assertGreaterEqual(report["score"], 80)
        self.assertIn(report["grade"], {"A", "B"})
        self.assertFalse(report["trade_execution_enabled"])

    def test_unknown_route_and_risky_token_are_penalized(self):
        good = analyze_verified_row(self.row())
        weak = analyze_verified_row(self.row({10: True, 11: {}}))
        self.assertLess(weak["score"], good["score"])
        self.assertTrue(any("الإيداع" in x for x in weak["warnings"]))
        self.assertTrue(any("مخاطر" in x for x in weak["warnings"]))

    def test_missing_contract_is_flagged(self):
        report = analyze_verified_row(self.row({9: {"liq": 0, "vol": 0, "age_h": 0}}))
        self.assertTrue(any("العقد" in x for x in report["warnings"]))
        self.assertEqual(report["mode"], "read_only_advisory")

    def test_review_is_explicitly_advisory(self):
        text = format_candidate_review(analyze_verified_row(self.row()))
        self.assertIn("استشاري", text)
        self.assertIn("لا توجد أوامر تداول", text)


if __name__ == "__main__":
    unittest.main()
