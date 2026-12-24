"""Strict parsing for GoPlus token-security responses (read-only)."""
from __future__ import annotations

from typing import Any


def _flag(value: Any) -> bool | None:
    if value in (1, "1", True):
        return True
    if value in (0, "0", False):
        return False
    return None


def _tax(value: Any) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if not 0.0 <= result <= 1.0:
        return None
    return result


def parse_goplus_security(payload: Any, address: str) -> dict[str, Any]:
    """Return normalized data; absent/partial provider data stays unknown, never clean."""
    if not isinstance(payload, dict):
        return {"known": False, "blocked": True, "reason": "invalid_response"}
    results = payload.get("result")
    if not isinstance(results, dict):
        return {"known": False, "blocked": True, "reason": "missing_result"}
    row = results.get(address.lower()) or results.get(address) 
    if not isinstance(row, dict) or not row:
        return {"known": False, "blocked": True, "reason": "token_not_returned"}
    honeypot = _flag(row.get("is_honeypot"))
    cannot_sell = _flag(row.get("cannot_sell_all"))
    blacklisted = _flag(row.get("is_blacklisted"))
    buy_tax = _tax(row.get("buy_tax"))
    sell_tax = _tax(row.get("sell_tax"))
    known = all(value is not None for value in (honeypot, cannot_sell, blacklisted, buy_tax, sell_tax))
    blocked = bool(honeypot or cannot_sell or blacklisted) if known else True
    return {
        "known": known,
        "blocked": blocked,
        "reason": "security_flag" if blocked and known else ("incomplete_security_data" if not known else ""),
        "is_honeypot": honeypot,
        "cannot_sell_all": cannot_sell,
        "is_blacklisted": blacklisted,
        "buy_tax": buy_tax,
        "sell_tax": sell_tax,
    }


def apply_token_tax(amount: float, tax: float | None) -> float:
    """Conservatively reduce a token amount by a validated fractional transfer tax."""
    if amount <= 0 or tax is None or not 0.0 <= tax <= 1.0:
        raise ValueError("invalid amount or unknown token tax")
    return amount * (1.0 - tax)
