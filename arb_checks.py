"""Stable opportunity identity, persistent alert de-duplication and safe status labels.

This module is deliberately read-only: it never submits orders or transfers.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any

_EVM = re.compile(r"^0x[a-fA-F0-9]{40}$")
_B58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")


def normalize_contract(chain: str, address: Any) -> str:
    value = str(address or "").strip()
    if str(chain).lower() == "solana":
        if not 32 <= len(value) <= 44 or any(ch not in _B58 for ch in value):
            return ""
        return value
    return value.lower() if _EVM.fullmatch(value) else ""


def contract_status(chain: str, expected: Any, observed: Any) -> str:
    """Return mismatch only when both valid addresses are known and differ."""
    left = normalize_contract(chain, expected)
    right = normalize_contract(chain, observed)
    if not left or not right:
        return "unknown"
    return "match" if left == right else "mismatch"


def opportunity_key(symbol: str, chain: str, contract: Any,
                    buy_venue: str, sell_venue: str, strategy: str = "cex-dex") -> str:
    """Stable route identity; intentionally excludes prices and profit percentages."""
    address = normalize_contract(chain, contract)
    parts = (
        str(strategy).strip().lower(),
        str(symbol).strip().upper(),
        str(chain).strip().lower(),
        address or str(contract or "").strip().lower() or "no-contract",
        str(buy_venue).strip().lower(),
        str(sell_venue).strip().lower(),
    )
    raw = "|".join(parts)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def should_send(state: dict, key: str, now: float, cooldown_minutes: float) -> bool:
    sent = state.setdefault("sent_opportunities", {})
    previous = sent.get(key)
    try:
        previous = float(previous)
    except (TypeError, ValueError):
        previous = 0.0
    return previous <= 0 or now - previous >= max(0.0, float(cooldown_minutes)) * 60


def mark_sent(state: dict, key: str, now: float) -> None:
    state.setdefault("sent_opportunities", {})[key] = float(now)


def prune_sent(state: dict, now: float, retention_hours: float = 72) -> None:
    sent = state.setdefault("sent_opportunities", {})
    cutoff = float(now) - max(1.0, float(retention_hours)) * 3600
    state["sent_opportunities"] = {
        str(key): float(value) for key, value in sent.items()
        if _is_recent(value, cutoff)
    }


def _is_recent(value: Any, cutoff: float) -> bool:
    try:
        return float(value) >= cutoff
    except (TypeError, ValueError):
        return False


def rail_label(value: Any) -> str:
    if value is True:
        return "مفتوح ومؤكد من بيانات المنصة وقت الفحص"
    if value is False:
        return "مغلق حسب بيانات المنصة وقت الفحص"
    return "غير معروف/غير مؤكد؛ لا تفترض أنه مفتوح"


def coin_is_new(state: dict, symbol: str, now: float, hours: float | None = 24) -> bool:
    """Return True if this ticker has not generated an alert within the window."""
    key = str(symbol or "").strip().upper()
    if not key:
        return False
    sent = state.setdefault("coin_alerts", {})
    previous = sent.get(key)
    try:
        previous = float(previous)
    except (TypeError, ValueError):
        previous = 0.0
    if previous <= 0:
        return True
    if hours is None:
        return False
    return float(now) - previous >= max(0.0, float(hours)) * 3600


def remember_coin(state: dict, symbol: str, now: float) -> None:
    """Persist the last successful Telegram alert time for a ticker."""
    key = str(symbol or "").strip().upper()
    if key:
        state.setdefault("coin_alerts", {})[key] = float(now)


def prune_coin_alerts(state: dict, now: float, hours: float | None = 24) -> None:
    """Remove expired ticker timestamps; None retains all symbols indefinitely."""
    sent = state.setdefault("coin_alerts", {})
    if hours is None:
        return
    cutoff = float(now) - max(0.0, float(hours)) * 3600
    state["coin_alerts"] = {
        str(key).strip().upper(): float(value)
        for key, value in sent.items()
        if _is_recent(value, cutoff)
    }
