"""Exchange-announcement context for read-only arbitrage alerts."""
from __future__ import annotations
import re
import time
from typing import Any

_SYMBOL = re.compile(r"\(([A-Z0-9]{2,12})\)")
_PATTERNS = (
    ("exploit_or_hack", re.compile(r"hack|exploit|security incident|breach|stolen funds", re.I)),
    ("deposit_withdrawal_suspension", re.compile(r"deposit.{0,20}(suspend|暂停|maintenance|disable)|withdraw.{0,20}(suspend|maintenance|disable)|suspend.{0,20}(deposit|withdraw)", re.I)),
    ("network_maintenance", re.compile(r"network upgrade|wallet maintenance|chain maintenance|node upgrade", re.I)),
    ("delisting_or_trading_halt", re.compile(r"delist|remove from spot|trading halt|trading suspension", re.I)),
    ("token_unlock_or_vesting", re.compile(r"token unlock|vesting|unlock schedule|large unlock", re.I)),
    ("spot_listing", re.compile(r"listing|available for spot trading", re.I)),
)
_CONTEXT: dict[str, list[dict[str, Any]]] = {}


def record_announcement(exchange: str, title: str, description: str = "",
                        published_at: str = "", url: str = "") -> list[str]:
    text = f"{title} {description}"
    kinds = [name for name, pattern in _PATTERNS if pattern.search(text)]
    symbols = sorted(set(_SYMBOL.findall(text)))
    if not kinds or not symbols:
        return symbols
    item = {"exchange": str(exchange).upper(), "kinds": kinds,
            "title": str(title)[:240], "published_at": str(published_at),
            "url": str(url), "observed_at": time.time()}
    for symbol in symbols:
        rows = _CONTEXT.setdefault(symbol, [])
        rows.append(item)
        _CONTEXT[symbol] = rows[-10:]
    return symbols


def symbol_context(symbol: str, max_age_seconds: int = 86400) -> dict[str, Any]:
    now = time.time()
    rows = [row for row in _CONTEXT.get(str(symbol).upper(), [])
            if now - float(row.get("observed_at", 0)) <= max_age_seconds]
    kinds = sorted({kind for row in rows for kind in row.get("kinds", [])})
    critical = {"exploit_or_hack", "deposit_withdrawal_suspension",
                "network_maintenance", "delisting_or_trading_halt"}
    return {"known": bool(rows), "blocked": bool(set(kinds) & critical),
            "kinds": kinds, "announcements": rows[-3:],
            "reason": "إعلان رسمي قد يفسر فرق السعر أو يعطل التحويل" if set(kinds) & critical else ""}


def format_context(symbol: str) -> str:
    report = symbol_context(symbol)
    if not report["known"]:
        return "📰 سياق الأخبار: لا يوجد إعلان مطابق للعملة ضمن الإعلانات الرسمية الملتقطة؛ هذا لا يثبت غياب الأخبار."
    labels = {
        "exploit_or_hack": "اختراق/حادث أمني",
        "deposit_withdrawal_suspension": "تعليق إيداع/سحب",
        "network_maintenance": "صيانة شبكة/محفظة",
        "delisting_or_trading_halt": "شطب/إيقاف تداول",
        "token_unlock_or_vesting": "فك قفل/استحقاق",
        "spot_listing": "إدراج Spot",
    }
    title = "؛ ".join(labels.get(kind, kind) for kind in report["kinds"])
    status = "⚠️ سياق عالي الخطورة" if report["blocked"] else "معلومة سياقية"
    return f"📰 {status}: {title}. راجع الإعلان قبل الاعتماد على الفارق السعري."
