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
    in_dex = _flag(row.get("is_in_dex"))
    honeypot = _flag(row.get("is_honeypot"))
    cannot_buy = _flag(row.get("cannot_buy"))
    cannot_sell = _flag(row.get("cannot_sell_all"))
    blacklisted = _flag(row.get("is_blacklisted"))
    buy_tax = _tax(row.get("buy_tax"))
    sell_tax = _tax(row.get("sell_tax"))
    transfer_tax = _tax(row.get("transfer_tax"))
    mintable = _flag(row.get("is_mintable"))
    transfer_pausable = _flag(row.get("transfer_pausable"))
    slippage_modifiable = _flag(row.get("slippage_modifiable"))
    known = all(value is not None for value in (in_dex, honeypot, cannot_buy, cannot_sell, blacklisted, buy_tax, sell_tax, transfer_tax))
    blocked = bool(not in_dex or honeypot or cannot_buy or cannot_sell or blacklisted) if known else True
    return {
        "known": known,
        "blocked": blocked,
        "reason": "security_flag" if blocked and known else ("incomplete_security_data" if not known else ""),
        "is_in_dex": in_dex,
        "is_honeypot": honeypot,
        "cannot_buy": cannot_buy,
        "cannot_sell_all": cannot_sell,
        "is_blacklisted": blacklisted,
        "buy_tax": buy_tax,
        "sell_tax": sell_tax,
        "transfer_tax": transfer_tax,
        "is_mintable": mintable,
        "transfer_pausable": transfer_pausable,
        "slippage_modifiable": slippage_modifiable,
    }


def apply_token_tax(amount: float, tax: float | None) -> float:
    """Conservatively reduce a token amount by a validated fractional transfer tax."""
    if amount <= 0 or tax is None or not 0.0 <= tax <= 1.0:
        raise ValueError("invalid amount or unknown token tax")
    return amount * (1.0 - tax)
