import tempfile
import unittest
from pathlib import Path

from sqlite_ledger import history_text, poll_commands, record_opportunity, record_scan, status_text


class SQLiteLedgerTests(unittest.TestCase):
    def test_scan_and_opportunity_persist(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.sqlite3"
            record_scan(path, {"symbols": 120, "candidates": 4, "quote_confirmed": 1, "alerts_sent": 1})
            record_opportunity(path, "triangular", "ABC/USDT", "USDT→ABC→XYZ→USDT", 0.31, "preliminary")
            self.assertIn("120", status_text(path))
            self.assertIn("ABC/USDT", history_text(path))
            self.assertIn("preliminary", history_text(path))

    def test_telegram_commands_are_restricted_to_configured_chat(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.sqlite3"
            record_scan(path, {"symbols": 5})
            state, sent = {}, []
            class Response:
                def raise_for_status(self): pass
                def json(self):
                    return {"ok": True, "result": [
                        {"update_id": 5, "message": {"chat": {"id": 999}, "text": "/status"}},
                        {"update_id": 6, "message": {"chat": {"id": 123}, "text": "/status"}},
                        {"update_id": 7, "message": {"chat": {"id": 123}, "text": "/history"}},
                    ]}
            def get(*args, **kwargs): return Response()
            handled = poll_commands("token", "123", state, path, get, sent.append)
            self.assertEqual(handled, 2)
            self.assertEqual(len(sent), 2)
            self.assertEqual(state["telegram_update_offset"], 8)


if __name__ == "__main__":
    unittest.main()
