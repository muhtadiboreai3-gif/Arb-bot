"""Consistent Arabic Telegram opportunity cards for read-only Spot alerts."""
from __future__ import annotations

from typing import Any


def _rail_label(value: bool | None) -> str:
    if value is True:
        return "مفتوح (تأكيد وقت الفحص)"
    if value is False:
        return "مغلق/مقيّد"
    return "غير متحقق"


def format_telegram_card(
    *,
    strategy: str,
    symbol: str,
    chain: str,
    buy_venue: str,
    sell_venue: str,
    trade_size_usd: float,
    net_profit_pct: float,
    required_min_pct: float,
    contract: str,
    deposit_open: bool | None = None,
    withdrawal_open: bool | None = None,
    total_cost_usd: float | None = None,
    agent_verdict: str | None = None,
    agent_confidence: int | None = None,
    risk_summary: str = "",
    context_summary: str = "",
    agent_source: str = "",
) -> str:
    """Format supplied, already-computed values; never calculate eligibility or trade.

    Unknown cost breakdowns and rail states stay explicitly unknown. AI fields are
    optional advisory text and never affect the displayed deterministic net result.
    """
    size = max(0.0, float(trade_size_usd))
    net_pct = float(net_profit_pct)
    net_usd = size * net_pct / 100.0
    cost_line = (
        f"• إجمالي التكاليف: ${float(total_cost_usd):,.2f}"
        if total_cost_usd is not None
        else "• إجمالي التكاليف: داخلة في صافي التقدير؛ التفصيل غير متاح"
    )
    lines = [
        f"⚡ فرصة {strategy} | {symbol} ({chain})",
        f"• شراء من: {buy_venue} | بيع إلى: {sell_venue}",
        f"• حجم مرجعي للحساب: ${size:,.2f} (ليس أمراً منفذاً)",
        f"• صافي الربح التقديري: ${net_usd:+,.4f} ({net_pct:+.2f}%)",
        cost_line + f" | الحد الأدنى المطلوب: {float(required_min_pct):.2f}%",
        f"• الإيداع: {_rail_label(deposit_open)} | السحب: {_rail_label(withdrawal_open)}",
    ]
    if agent_verdict:
        verdicts = {
            "APPROVE": "تقييم AI إيجابي (استشاري فقط)",
            "WATCH": "مراقبة (استشاري فقط)",
            "REJECT": "تحذير AI (استشاري فقط)",
        }
        label = verdicts.get(str(agent_verdict).upper(), str(agent_verdict))
        confidence = (
            f" ({max(0, min(100, int(agent_confidence)))}/100)"
            if agent_confidence is not None else ""
        )
        source = f" [{agent_source}]" if agent_source else ""
        lines.append(f"• مراجعة AI: {label}{confidence}{source}")
    if risk_summary:
        lines.append(f"• المخاطر: {risk_summary}")
    if context_summary:
        lines.append(f"• السياق: {context_summary}")
    lines.append(f"• العقد: `{contract or 'غير متاح'}`")
    lines.append("⚠️ تنبيه Spot للقراءة فقط؛ لا يؤكد التعبئة أو التحويل ولا ينفذ صفقات.")
    return "\n".join(lines)
