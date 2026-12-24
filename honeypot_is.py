"""Strict parser for Honeypot.is simulation responses."""
from __future__ import annotations
from typing import Any


def _pct(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    if not 0.0 <= result <= 100.0:
        return None
    return result


def parse_honeypot_result(payload: Any, max_tax_pct: float = 10.0) -> dict[str, Any]:
    """Only a completed, explicit non-honeypot simulation with known taxes passes."""
    if not isinstance(payload, dict):
        return {"known": False, "blocked": True, "reason": "invalid_response"}
    summary = payload.get("summary")
    hp = payload.get("honeypotResult")
    simulation = payload.get("simulationResult")
    if not isinstance(summary, dict) or not isinstance(hp, dict) or not isinstance(simulation, dict):
        return {"known": False, "blocked": True, "reason": "missing_simulation_data"}
    risk = str(summary.get("risk", "unknown")).lower()
    is_honeypot = hp.get("isHoneypot")
    success = payload.get("simulationSuccess")
    buy_tax = _pct(simulation.get("buyTax"))
    sell_tax = _pct(simulation.get("sellTax"))
    transfer_tax = _pct(simulation.get("transferTax"))
    known = success is True and isinstance(is_honeypot, bool) and risk != "unknown" and all(
        value is not None for value in (buy_tax, sell_tax, transfer_tax)
    )
    if not known:
        return {"known": False, "blocked": True, "reason": "inconclusive_simulation"}
    blocked = is_honeypot or risk in {"honeypot", "very_high"} or max(
        buy_tax, sell_tax, transfer_tax
    ) > max(0.0, min(100.0, float(max_tax_pct)))
    return {
        "known": True, "blocked": bool(blocked),
        "reason": "honeypot_or_high_risk" if blocked else "",
        "risk": risk, "buy_tax_pct": buy_tax, "sell_tax_pct": sell_tax,
        "transfer_tax_pct": transfer_tax,
    }
