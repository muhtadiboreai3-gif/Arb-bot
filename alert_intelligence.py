"""Telegram diagnostics and clearly-labelled preliminary arbitrage alerts."""
from __future__ import annotations

from typing import Any


def select_triangular_alerts(
    leads: list[dict[str, Any]],
    cooldown_state: dict[str, Any],
    now: float,
    cooldown_minutes: float = 30.0,
    limit: int = 5,
) -> list[dict[str, str]]:
    """Select fresh ticker-only leads without marking them sent prematurely."""
    selected: list[dict[str, str]] = []
    cooldown_seconds = max(0.0, float(cooldown_minutes)) * 60.0
    for lead in leads:
        exchange = str(lead.get("exchange") or "").strip()
        route = lead.get("route")
        if not exchange or not isinstance(route, list) or len(route) != 3:
            continue
        key = exchange + "|" + "|".join(str(leg) for leg in route)
        try:
            last_sent = float(cooldown_state.get(key, 0) or 0)
            net = float(lead.get("net_pct_ticker_estimate", 0) or 0)
        except (TypeError, ValueError, OverflowError):
            continue
        if last_sent > 0 and now - last_sent < cooldown_seconds:
            continue
        route_text = " → ".join(str(leg) for leg in route)
        message = (
            "🟡 مؤشر أربيتراج ثلاثي مبكر (غير مؤكد)\n"
            f"المنصة: {exchange}\n"
            f"المسار: {route_text}\n"
            f"التقدير من أسعار ticker بعد رسوم تقديرية: {net:+.3f}%\n"
            "⚠️ ليس ربحاً قابلاً للتنفيذ: لم يُؤكد عمق دفتر الأوامر أو حجم الصفقة أو الأرصدة. "
            "لا تنفّذ صفقة اعتماداً على هذا التنبيه وحده."
        )
        selected.append({"key": key, "message": message})
        if len(selected) >= max(1, int(limit)):
            break
    return selected


def format_scan_diagnostic(
    diag: dict[str, Any],
    exchange_diagnostics: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Build a compact Arabic heartbeat with scan counts and rejection reasons."""
    def n(key: str) -> int:
        try:
            return int(float(diag.get(key, 0) or 0))
        except (TypeError, ValueError, OverflowError):
            return 0

    lines = [
        "📡 تقرير حالة ماسح الأربيتراج (Spot فقط)",
        f"أسواق/رموز CEX: {n('symbols')}",
        f"استعلامات DEX: {n('dex_results_processed')}/{n('dex_queries_planned')} "
        f"(مؤجلة: {n('dex_queries_deferred')}, فاشلة: {n('dex_lookup_failures')})",
        f"مجمعات DEX: {n('pools')} | مسارات CEX-DEX المفحوصة: {n('checked')}",
        f"دفاتر الأوامر: {n('orderbooks_succeeded')}/{n('orderbooks_requested')} ناجحة",
        f"مرشحات أولية: {n('candidates')} | مؤكدة CEX-DEX: {n('quote_confirmed')}",
        f"مرشحات CEX-CEX: {n('cex_cex_candidates')} | مؤكدة: {n('cex_cex_confirmed')}",
        f"مؤشرات ثلاثية أولية: {n('triangular_ticker_leads')}",
        "أسباب الاستبعاد: "
        f"سيولة/شروط المجمع {n('pool_filter_rejected')}، "
        f"هوية العقد {n('identity_rejected')}، "
        f"عمق الدفتر {n('depth_rejected')}، "
        f"فرق السعر {n('spread_rejected')}، "
        f"الشبكة {n('network_rejected')}",
    ]
    exchange_diagnostics = exchange_diagnostics or {}
    failures = []
    for exchange, row in sorted(exchange_diagnostics.items()):
        if not isinstance(row, dict):
            continue
        status = str(row.get("status") or "unknown")
        markets = int(float(row.get("eligible_spot_markets", 0) or 0))
        reason = str(row.get("failure_reason") or "")
        if status not in {"ok", "success", "loaded"} or markets == 0:
            failures.append(f"{exchange}: {status}, spot={markets}" + (f", {reason}" if reason else ""))
    if failures:
        lines.append("مشكلات منصات: " + "؛ ".join(failures[:6]))
    if n("quote_confirmed") + n("cex_cex_confirmed") == 0:
        lines.append("لا توجد حالياً فرصة مؤكدة اجتازت كل شروط التنفيذ.")
    lines.append("هذا تقرير فحص؛ لا توجد صفقات أو تحويلات تلقائية.")
    return "\n".join(lines)
