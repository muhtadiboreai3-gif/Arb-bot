import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import scan

class ScanResilienceTests(unittest.TestCase):
    def test_cooldown_suppresses_unchanged_alert(self):
        previous={"x":{"ts":1000,"net":1.0}}
        with patch.object(scan,"ALERT_COOLDOWN_SEC",3600),patch.object(scan,"ALERT_CHANGE_PCT",0.25):
            self.assertFalse(scan.should_notify("x",1.1,previous,1200))
    def test_large_change_bypasses_cooldown(self):
        previous={"x":{"ts":1000,"net":1.0}}
        with patch.object(scan,"ALERT_COOLDOWN_SEC",3600),patch.object(scan,"ALERT_CHANGE_PCT",0.25):
            self.assertTrue(scan.should_notify("x",1.3,previous,1200))
    def test_expired_cooldown_allows_alert(self):
        previous={"x":{"ts":1000,"net":1.0}}
        with patch.object(scan,"ALERT_COOLDOWN_SEC",3600):
            self.assertTrue(scan.should_notify("x",1.0,previous,5000))
    def test_contract_address_must_be_full_evm_address(self):
        self.assertIsNotNone(scan.ADDRESS_RE.fullmatch("0x"+"a"*40))
        self.assertIsNone(scan.ADDRESS_RE.fullmatch("0x1234"))
    def test_save_state_prunes_bad_and_old_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"state.json"
            state={"cursor":4,"sent":{"good":{"ts":2_000_000_000,"net":1.0},"old":{"ts":1,"net":1.0},"bad":{"ts":"invalid","net":1.0}}}
            with patch.object(scan,"STATE",path):
                scan.save_state(state); stored=scan.load_state()
            self.assertEqual(stored["cursor"],4)
            self.assertIn("good",stored["sent"])
            self.assertNotIn("old",stored["sent"])
            self.assertNotIn("bad",stored["sent"])

if __name__=="__main__": unittest.main()
