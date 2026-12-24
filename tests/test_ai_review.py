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


    @patch("ai_review.requests.post")
    def test_multi_agent_runs_three_specialists_and_merges_notes(self, post):
        def response_for_agent(*args, **kwargs):
            prompt = kwargs["json"]["messages"][0]["content"]
            if "المخاطر والأمان" in prompt:
                note = "راجع عنوان العقد قبل الاعتماد."
            elif "الشبكة والمسار" in prompt:
                note = "الإيداع والسحب غير مؤكدين."
            else:
                note = ""
            return FakeResponse({
                "choices": [{"message": {"content": json.dumps({
                    "reviews": [{"index": 0, "note": note}]
                }, ensure_ascii=False)}}]
            })

        post.side_effect = response_for_agent
        with patch.dict(os.environ, {
            "OPENROUTER_API_KEY": "test-key",
            "AI_REVIEW_ENABLED": "1",
            "AI_MULTI_AGENT_ENABLED": "1",
        }):
            result = ai_review.review_alerts(["تنبيه اختبار"])
        self.assertEqual(post.call_count, len(ai_review.AGENT_ROLES))
        self.assertIn("تنبيه اختبار", result[0])
        self.assertIn("وكيل المخاطر والأمان", result[0])
        self.assertIn("وكيل الشبكة والمسار", result[0])
        self.assertIn("لا يؤكد التنفيذ", result[0])

    @patch("ai_review.requests.post")
    def test_agent_specific_api_config_overrides_shared_provider(self, post):
        post.return_value = FakeResponse({
            "choices": [{"message": {"content": json.dumps({
                "reviews": [{"index": 0, "note": "تمت مراجعة بيانات الأمان."}]
            }, ensure_ascii=False)}}]
        })
        with patch.dict(os.environ, {
            "OPENROUTER_API_KEY": "",
            "AI_SECURITY_API_KEY": "security-key",
            "AI_SECURITY_API_URL": "https://security.example/v1/chat/completions",
            "AI_SECURITY_MODEL": "security-model",
            "AI_REVIEW_ENABLED": "1",
            "AI_MULTI_AGENT_ENABLED": "1",
        }):
            result = ai_review.review_alerts_multi_agent(["تنبيه"])
        security_call = next(
            call for call in post.call_args_list
            if call.kwargs["headers"]["Authorization"] == "Bearer security-key"
        )
        self.assertEqual(security_call.args[0], "https://security.example/v1/chat/completions")
        self.assertEqual(security_call.kwargs["json"]["model"], "security-model")
        self.assertIn("تنبيه", result[0])

    @patch("ai_review.requests.post")
    def test_multi_agent_partial_failure_keeps_alert_and_successful_notes(self, post):
        def response_for_agent(*args, **kwargs):
            prompt = kwargs["json"]["messages"][0]["content"]
            if "المخاطر والأمان" in prompt:
                raise RuntimeError("security agent offline")
            return FakeResponse({
                "choices": [{"message": {"content": json.dumps({
                    "reviews": [{"index": 0, "note": "تحقق يدوياً من البيانات."}]
                }, ensure_ascii=False)}}]
            })

        post.side_effect = response_for_agent
        with patch.dict(os.environ, {
            "OPENROUTER_API_KEY": "test-key",
            "AI_REVIEW_ENABLED": "1",
            "AI_MULTI_AGENT_ENABLED": "1",
        }):
            result = ai_review.review_alerts(["تنبيه أصلي"])
        self.assertIn("تنبيه أصلي", result[0])
        self.assertIn("تحقق يدوياً من البيانات", result[0])
        self.assertIn("مراجعة AI متعددة الوكلاء", result[0])

    @patch("ai_review.requests.post", side_effect=RuntimeError("offline"))
    def test_provider_failure_never_drops_alert(self, _post):
        with patch.dict(os.environ, {"OPENROUTER_API_KEY": "test-key", "AI_REVIEW_ENABLED": "1"}):
            self.assertEqual(ai_review.review_alerts(["alert"]), ["alert"])


if __name__ == "__main__":
    unittest.main()
