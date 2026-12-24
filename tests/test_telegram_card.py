import unittest

from telegram_card import format_telegram_card


class TelegramCardTests(unittest.TestCase):
    def test_formats_net_profit_from_supplied_pct_and_reference_size(self):
        card = format_telegram_card(
            strategy="CEX↔DEX Spot", symbol="ABC", chain="BSC",
            buy_venue="Binance", sell_venue="PancakeSwap",
            trade_size_usd=100, net_profit_pct=2.5, required_min_pct=1.0,
            contract="0xabc", withdrawal_open=True,
        )
        self.assertIn("صافي الربح التقديري: $+2.5000 (+2.50%)", card)
        self.assertIn("حجم مرجعي للحساب: $100.00", card)
        self.assertIn("الإيداع: غير متحقق | السحب: مفتوح", card)
        self.assertIn("التفصيل غير متاح", card)
        self.assertIn("لا ينفذ صفقات", card)

    def test_unknown_rails_and_costs_are_never_claimed_open_or_zero(self):
        card = format_telegram_card(
            strategy="Spot", symbol="XYZ", chain="Base",
            buy_venue="CEX", sell_venue="DEX",
            trade_size_usd=10, net_profit_pct=-1.0, required_min_pct=0.5,
            contract="",
        )
        self.assertIn("الإيداع: غير متحقق | السحب: غير متحقق", card)
        self.assertIn("إجمالي التكاليف: داخلة في صافي التقدير؛ التفصيل غير متاح", card)
        self.assertIn("العقد: `غير متاح`", card)
        self.assertIn("$-0.1000 (-1.00%)", card)

    def test_ai_verdict_is_labeled_advisory(self):
        card = format_telegram_card(
            strategy="Spot", symbol="ABC", chain="BSC",
            buy_venue="A", sell_venue="B", trade_size_usd=10,
            net_profit_pct=1, required_min_pct=0.5, contract="0x1",
            agent_verdict="APPROVE", agent_confidence=88, agent_source="test",
        )
        self.assertIn("تقييم AI إيجابي (استشاري فقط)", card)
        self.assertIn("88/100", card)


if __name__ == "__main__":
    unittest.main()
