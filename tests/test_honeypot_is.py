import unittest
from honeypot_is import parse_honeypot_result


class HoneypotParserTests(unittest.TestCase):
    def payload(self, **changes):
        result = {
            "simulationSuccess": True,
            "summary": {"risk": "low", "riskLevel": 10},
            "honeypotResult": {"isHoneypot": False},
            "simulationResult": {"buyTax": 1, "sellTax": 2, "transferTax": 1},
        }
        result.update(changes)
        return result

    def test_clean_completed_simulation_passes(self):
        result = parse_honeypot_result(self.payload())
        self.assertTrue(result["known"])
        self.assertFalse(result["blocked"])

    def test_honeypot_is_blocked(self):
        result = parse_honeypot_result(self.payload(
            honeypotResult={"isHoneypot": True}))
        self.assertTrue(result["blocked"])

    def test_high_tax_is_blocked(self):
        result = parse_honeypot_result(self.payload(
            simulationResult={"buyTax": 0, "sellTax": 11, "transferTax": 0}))
        self.assertTrue(result["blocked"])

    def test_unknown_or_failed_simulation_fails_closed(self):
        self.assertTrue(parse_honeypot_result({})["blocked"])
        result = parse_honeypot_result(self.payload(simulationSuccess=False))
        self.assertFalse(result["known"])
        self.assertTrue(result["blocked"])

    def test_unknown_tax_fails_closed(self):
        result = parse_honeypot_result(self.payload(
            simulationResult={"buyTax": 0, "sellTax": None, "transferTax": 0}))
        self.assertTrue(result["blocked"])


if __name__ == "__main__":
    unittest.main()
