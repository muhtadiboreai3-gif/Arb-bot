import unittest

from goplus_security import apply_token_tax, parse_goplus_security


ADDRESS = "0x00000000000000000000000000000000000000ab"


class GoPlusSecurityTests(unittest.TestCase):
    def test_valid_clean_token_is_known(self):
        payload = {"result": {ADDRESS.lower(): {
            "is_in_dex": "1", "is_honeypot": "0", "cannot_buy": "0", "cannot_sell_all": "0", "is_blacklisted": "0",
            "buy_tax": "0.01", "sell_tax": "0.02", "transfer_tax": "0.03",
        }}}
        result = parse_goplus_security(payload, ADDRESS)
        self.assertTrue(result["known"])
        self.assertFalse(result["blocked"])
        self.assertAlmostEqual(result["buy_tax"], 0.01)
        self.assertAlmostEqual(result["transfer_tax"], 0.03)

    def test_honeypot_or_blacklist_blocks(self):
        payload = {"result": {ADDRESS.lower(): {
            "is_in_dex": "1", "is_honeypot": "1", "cannot_buy": "0", "cannot_sell_all": "0", "is_blacklisted": "0",
            "buy_tax": "0", "sell_tax": "0", "transfer_tax": "0",
        }}}
        self.assertTrue(parse_goplus_security(payload, ADDRESS)["blocked"])

    def test_cannot_buy_blocks_token(self):
        payload = {"result": {ADDRESS.lower(): {
            "is_in_dex": "1", "is_honeypot": "0", "cannot_buy": "1", "cannot_sell_all": "0", "is_blacklisted": "0",
            "buy_tax": "0", "sell_tax": "0", "transfer_tax": "0",
        }}}
        self.assertTrue(parse_goplus_security(payload, ADDRESS)["blocked"])

    def test_missing_data_fails_closed(self):
        self.assertFalse(parse_goplus_security({}, ADDRESS)["known"])
        self.assertTrue(parse_goplus_security({}, ADDRESS)["blocked"])

    def test_tax_reduces_received_amount(self):
        self.assertAlmostEqual(apply_token_tax(100, 0.1), 90)
        with self.assertRaises(ValueError):
            apply_token_tax(100, None)


if __name__ == "__main__":
    unittest.main()
