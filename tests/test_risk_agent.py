import unittest
from risk_agent import assess_security


class RiskAgentTests(unittest.TestCase):
    def test_missing_provider_data_is_incomplete_not_clean(self):
        result=assess_security(None,{"known":True,"blocked":False},{"known":True,"blocked":False},{})
        self.assertEqual(result["status"],"incomplete")
        self.assertFalse(result["trade_authorized"])
        self.assertLess(result["confidence"],100)

    def test_any_provider_flag_or_dangerous_owner_control_blocks(self):
        clean={"known":True,"blocked":False}
        result=assess_security(clean,clean,{"known":True,"blocked":True},{"mintable":False,"blacklist":False,"pausable":False,"owner_can_change_tax":False})
        self.assertTrue(result["blocked"])
        self.assertEqual(result["confidence"],20)
        owner=assess_security(clean,clean,clean,{"mintable":True,"blacklist":False,"pausable":False,"owner_can_change_tax":False})
        self.assertTrue(owner["blocked"])


if __name__ == "__main__":
    unittest.main()
