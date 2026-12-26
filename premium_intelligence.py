"""Deterministic premium-style opportunity review and read-only agent supervisor.

Inspired by public scanner concepts: executable-size evidence, liquidity, route
quality, signal freshness and wallet/security caveats. This module does not
discover prices, override the core profit calculation, or execute trades.
"""
from __future__ import annotations

from typing import Any


def _num(value: Any) -> float:
    try:
        result = float(value)
        return result if result >= 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def analyze_verified_row(row: tuple, security_confidence: int = 100) -> dict[str, Any]:
    """Score a row already accepted by the deterministic scanner.

    Expected row shape matches arb_run.format_alert:
    (net_pct, symbol, exchange, chain, direction, bid, ask, exact,
     dex_price, pool_dict, risky, network_dict)
    """
    if not isinstance(row, (tuple, list)) or len(row) < 12:
        raise ValueError("verified scanner row must contain at least 12 fields")

    net = float(row[0])
    pool = row[9] if isinstance(row[9], dict) else {}
    network = row[11] if isinstance(row[11], dict) else {}
    liquidity = _num(pool.get("liq"))
    volume = _num(pool.get("vol"))
    age_h = _num(pool.get("age_h"))
    has_contract = bool(str(pool.get("addr") or "").strip())
    risky = bool(row[10])
    network_match = network.get("match") is True

    # Six specialist agents contribute bounded, explainable evidence.
    agents: list[dict[str, Any]] = []

    profit_score = 0
    if net >= 3:
        profit_score = 20
    elif net >= 1:
        profit_score = 14
    elif net >= 0.5:
        profit_score = 8
    elif net > 0:
        profit_score = 3
    agents.append({"agent": "net_profit", "score": profit_score, "status": "measured"})

    liquidity_score = 12 if liquidity >= 500_000 else 9 if liquidity >= 100_000 else 5 if liquidity >= 25_000 else 1
    agents.append({"agent": "liquidity_depth", "score": liquidity_score, "status": "pool_liquidity_observed" if liquidity else "unknown"})

    volume_score = 8 if volume >= 1_000_000 else 5 if volume >= 100_000 else 2 if volume > 0 else 0
    agents.append({"agent": "market_activity", "score": volume_score, "status": "24h_volume_observed" if volume else "unknown"})

    age_score = 8 if age_h >= 168 else 5 if age_h >= 24 else 2 if age_h >= 6 else 0
    agents.append({"agent": "pool_maturity", "score": age_score, "status": "pool_age_observed" if age_h else "unknown"})

    route_score = 6 if network_match else -6
    agents.append({"agent": "route_consistency", "score": route_score, "status": "network_match" if network_match else "not_confirmed"})

    identity_score = 5 if has_contract else -15
    agents.append({"agent": "token_identity", "score": identity_score, "status": "contract_present" if has_contract else "missing_contract"})
    
    # Unknown security evidence must lower the advisory grade, never be treated as clean.
    security_confidence = max(0, min(100, int(security_confidence or 0)))
    security_penalty = round((100 - security_confidence) * 0.25)
    score = max(0, min(100, 30 + sum(item["score"] for item in agents)
                       - (10 if risky else 0) - security_penalty))
    grade = "A" if score >= 85 else "B" if score >= 70 else "C" if score >= 55 else "D"
    agents.append({"agent": "security_evidence", "score": -security_penalty,
                   "status": "complete" if security_confidence == 100 else "incomplete"})

    warnings: list[str] = []
    if not network_match:
        warnings.append("توفر الإيداع والسحب/توافق المسار غير مؤكد")
    if security_confidence < 100:
        warnings.append(f"أدلة أمان العقد غير مكتملة ({security_confidence}/100)؛ الدرجة مخفّضة")
    if not liquidity:
        warnings.append("بيانات سيولة المجمع غير متاحة")
    if not volume:
        warnings.append("حجم 24 ساعة غير متاح")
    if not age_h:
        warnings.append("عمر المجمع غير معروف")
    if risky:
        warnings.append("العملة مصنفة ضمن فئة المخاطر/الميم")
    if not has_contract:
        warnings.append("عنوان العقد غير موجود في بيانات التنبيه")

    return {
        "score": score,
        "security_confidence": security_confidence,
        "grade": grade,
        "agents": agents,
        "warnings": warnings,
        "mode": "read_only_advisory",
        "trade_execution_enabled": False,
        "withdrawals_enabled": False,
    }


def format_candidate_review(report: dict[str, Any]) -> str:
    """Compact Arabic summary for Telegram; never labels a score as a guarantee."""
    score = int(report.get("score", 0))
    grade = str(report.get("grade", "D"))
    lines = [f"🧠 تقييم الوكلاء التحليلي: {score}/100 ({grade})"]
    labels = {
        "net_profit": "الربح الصافي",
        "liquidity_depth": "السيولة",
        "market_activity": "نشاط السوق",
        "pool_maturity": "عمر المجمع",
        "route_consistency": "توافق المسار",
        "token_identity": "هوية العقد",
        "security_evidence": "أدلة الأمان",
    }
    for item in report.get("agents", []):
        if not isinstance(item, dict):
            continue
        label = labels.get(str(item.get("agent")), str(item.get("agent")))
        lines.append(f"• {label}: {item.get('score', 0):+d}")
    warnings = report.get("warnings") or []
    if warnings:
        lines.append("⚠️ ملاحظات: " + "؛ ".join(str(x) for x in warnings[:4]))
    lines.append("التقييم استشاري ولا يضمن التنفيذ أو الربح؛ لا توجد أوامر تداول أو تحويلات.")
    return "\n".join(lines)
