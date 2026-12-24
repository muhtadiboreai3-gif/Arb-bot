import tempfile
import unittest
from pathlib import Path
from sqlite_ledger import record_paper_trade, paper_summary_text


class PaperTradingLedgerTests(unittest.TestCase):
    def test_snapshot_simulation_records_net_pnl(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.sqlite3"
            record_paper_trade(path, "cex-dex", "ABC", "CEX:DEX", 100, 2.5)
            report = paper_summary_text(path)
            self.assertIn("100.00 USDT", report)
            self.assertIn("+2.500%", report)
            self.assertIn("+2.5000 USDT", report)
            self.assertIn("ليست صفقات منفذة", report)

    def test_negative_net_is_a_simulated_loss(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "ledger.sqlite3"
            record_paper_trade(path, "cex-cex", "XYZ", "A:B", 50, -1.2)
            report = paper_summary_text(path)
            self.assertIn("-0.6000 USDT", report)


if __name__ == "__main__":
    unittest.main()
