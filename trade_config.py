"""Validated capital-mode configuration for the read-only PAPER scanner."""
from __future__ import annotations
import os

_VALID_MODES = {"FIXED", "AUTO", "MONITOR"}

def resolve_trade_mode(mode=None, amount=None):
    selected = str(mode if mode is not None else os.getenv("TRADE_MODE", "FIXED")).strip().upper()
    if selected not in _VALID_MODES:
        raise ValueError("TRADE_MODE must be FIXED, AUTO, or MONITOR")
    if selected == "MONITOR":
        return selected, ()
    if selected == "AUTO":
        return selected, (5.0, 10.0)
    raw = amount if amount is not None else os.getenv("TRADE_SIZE", "10")
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError("TRADE_SIZE must be a positive number") from exc
    if not 0 < value <= 100000:
        raise ValueError("TRADE_SIZE must be greater than 0 and at most 100000 USD")
    return selected, (value,)

TRADE_MODE, EVALUATION_SIZES = resolve_trade_mode()
configured_size = EVALUATION_SIZES[-1] if EVALUATION_SIZES else 0.0
