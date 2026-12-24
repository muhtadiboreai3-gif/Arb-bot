import tempfile
import unittest
from pathlib import Path
from paper_observer import observe_scan, summary


class PaperObserverTests(unittest.TestCase):
    def test_tracks_15s_1m_5m_and_disappearance(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper.sqlite"
            first = [{"kind":"cex-dex","symbol":"ABC","route":"bsc","net_pct":2.0}]
            self.assertEqual(observe_scan(db, first, now=1000)["new"], 1)
            second = [{"kind":"cex-dex","symbol":"ABC","route":"bsc","net_pct":1.5}]
            result = observe_scan(db, second, now=1065)
            self.assertEqual(result["rechecked_1m"], 1)
            third = [{"kind":"cex-dex","symbol":"ABC","route":"bsc","net_pct":1.0}]
            self.assertEqual(observe_scan(db, third, now=1305)["rechecked_5m"], 1)
            report = summary(db)
            self.assertEqual(report["count"], 1)
            self.assertAlmostEqual(report["avg_net_change_1m"], -0.5)
            self.assertAlmostEqual(report["avg_net_change_5m"], -1.0)

    def test_later_disappearance_is_not_counted_as_15_second_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper.sqlite"
            signal = [{"kind":"cex-dex","symbol":"ABC","route":"bsc","net_pct":1.2}]
            observe_scan(db,signal,now=100)
            observe_scan(db,signal,now=120)
            observe_scan(db,[],now=410)
            report=summary(db)
            self.assertEqual(report["vanished_15s"],0)
            self.assertEqual(report["vanished_pct"],0.0)

    def test_same_route_can_start_a_new_observation_after_prior_cycle_finishes(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper.sqlite"
            signal = [{"kind":"cex-dex","symbol":"ABC","route":"bsc","net_pct":1.0}]
            observe_scan(db,signal,now=100)
            observe_scan(db,signal,now=405)
            observe_scan(db,signal,now=500)
            self.assertEqual(summary(db)["count"],2)

    def test_marks_missing_signal_as_vanished_after_15s(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "paper.sqlite"
            observe_scan(db,[{"kind":"cex-cex","symbol":"ABC","route":"a>b","net_pct":1.0}],now=100)
            result=observe_scan(db,[],now=116)
            self.assertEqual(result["vanished_15s"],1)
            self.assertAlmostEqual(summary(db)["vanished_pct"],100.0)


if __name__ == "__main__":
    unittest.main()
