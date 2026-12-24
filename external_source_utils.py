"""Small, dependency-free helpers for untrusted external arbitrage feeds."""
from __future__ import annotations

import re
from typing import Any

_DISABLED_EXCHANGES = {"gate", "gateio", "gate.io"}


def exchange_key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").strip().lower())


def contains_disabled_exchange(row: dict[str, Any]) -> bool:
    """Reject a complete external route if either venue is explicitly disabled."""
    for key, value in row.items():
        if "exchange" in str(key).lower() and exchange_key(value) in {"gate", "gateio"}:
            return True
    return False


def parse_genesis_rows(payload: Any) -> tuple[set[str], list[dict[str, Any]], int]:
    """Return watch-only symbols and sanitized rows; never treat provider spreads as proof."""
    if not isinstance(payload, dict) or payload.get("success") is not True:
        return set(), [], 0
    rows = payload.get("data")
    if not isinstance(rows, list):
        return set(), [], 0
    symbols: set[str] = set()
    accepted: list[dict[str, Any]] = []
    rejected_disabled = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        if contains_disabled_exchange(row):
            rejected_disabled += 1
            continue
        symbol = str(row.get("coin") or row.get("asset") or "").strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,24}", symbol):
            continue
        symbols.add(symbol)
        accepted.append({
            "coin": symbol,
            "exchange_buy": str(row.get("exchange_buy") or row.get("exchange") or ""),
            "exchange_sell": str(row.get("exchange_sell") or ""),
            "spread_pct": row.get("spread_pct"),
            "network": row.get("network"),
            "contract": row.get("contract"),
            "updated_at": (payload.get("meta") or {}).get("updated_at")
                if isinstance(payload.get("meta"), dict) else None,
        })
    return symbols, accepted, rejected_disabled
