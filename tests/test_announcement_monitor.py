import unittest
from announcement_monitor import classify_announcement, fetch_official_announcements


class Response:
    def __init__(self, payload): self.payload = payload
    def raise_for_status(self): pass
    def json(self): return self.payload


class AnnouncementMonitorTests(unittest.TestCase):
    def test_classification(self):
        self.assertEqual(classify_announcement("New Listing: ABC (ABC)"), "spot_listing_candidate")
        self.assertEqual(classify_announcement("ABC delisting notice"), "delisting_or_suspension")
        self.assertEqual(classify_announcement("Wallet maintenance for ABC"), "wallet_or_maintenance")
        self.assertEqual(classify_announcement("Weekly market recap"), "")

    def test_first_run_establishes_baseline_without_alerts(self):
        def get(url, **kwargs):
            if "okx.com" in url:
                return Response({"code": "0", "data": [{"details": [{"title": "New Listing ABC (ABC)", "url": "https://okx.com/a", "pTime": "1", "annType": "announcements-new-listings"}]}]})
            return Response({"retCode": 0, "result": {"list": [{"title": "New Listing XYZ (XYZ)", "url": "https://bybit.com/b", "publishTime": "2", "type": {"key": "new_crypto"}}]}})
        state = {}
        alerts, symbols = fetch_official_announcements(state, get)
        self.assertEqual(alerts, [])
        self.assertEqual(set(symbols), {"ABC", "XYZ"})
        self.assertIn("official_exchange_announcement_seen", state)

    def test_new_announcement_alerts_after_baseline(self):
        state = {"official_exchange_announcement_seen": []}
        def get(url, **kwargs):
            if "okx.com" in url:
                return Response({"code": "0", "data": [{"details": [{"title": "ABC deposit suspension", "url": "https://okx.com/a", "pTime": "3", "annType": "wallet"}]}]})
            return Response({"retCode": 0, "result": {"list": []}})
        alerts, _ = fetch_official_announcements(state, get)
        self.assertEqual(len(alerts), 1)
        self.assertIn("OKX", alerts[0])


if __name__ == "__main__":
    unittest.main()
