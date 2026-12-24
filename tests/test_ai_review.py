import json
import os
import unittest
from unittest.mock import patch

import ai_review


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError("http error")

    def json(self):
        return self.body


class AIReviewTests(unittest.TestCase):
    def test_no_key_preserves_alerts(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}, clear=False):
            self.assertEqual(ai_review.review_alerts(["alert"]), ["alert"])

    def test_disabled_preserves_alerts(self):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "secret", "AI_REVIEW_ENABLED": "0"}):
            self.assertEqual(ai_review.review_alerts(["alert"]), ["alert"])

    @patch("ai_review.requests.post")
    def test_valid_review_only_adds_advisory(self, post):
        post.return_value = FakeResponse({
            "choices": [{"message": {"content": json.dumps({
                "reviews": [{"index": 0, "note": "تحقق من حالة السحب يدوياً."}]
            }, ensure_ascii=False)}}]
        })
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "AI_REVIEW_ENABLED": "1"}):
            result = ai_review.review_alerts(["فرصة مؤكدة حسابياً"])
        self.assertIn("فرصة مؤكدة حسابياً", result[0])
        self.assertIn("تحقق من حالة السحب يدوياً", result[0])
        self.assertIn("لا تغيّر هذه المراجعة", result[0])
        self.assertEqual(post.call_args.kwargs["json"]["model"], ai_review.DEFAULT_MODEL)

    @patch("ai_review.requests.post", side_effect=RuntimeError("offline"))
    def test_provider_failure_never_drops_alert(self, _post):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "AI_REVIEW_ENABLED": "1"}):
            self.assertEqual(ai_review.review_alerts(["alert"]), ["alert"])


if __name__ == "__main__":
    unittest.main()
