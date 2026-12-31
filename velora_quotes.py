"""Unsigned, read-only Velora (formerly ParaSwap) market-price parser."""
from __future__ import annotations

from typing import Any

CHAIN_IDS = {
    "ethereum": 1, "bsc": 56, "base": 8453, "polygon": 137,
    "arbitrum": 42161, "optimism": 10, "avalanche": 43114, "linea": 59144,
}


def chain_id_for(chain: str) -> int:
    key = str(chain or "").strip().lower()
    if key not in CHAIN_IDS:
        raise ValueError(f"unsupported Velora chain: {key}")
    return CHAIN_IDS[key]


def _amount(value: Any, field: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"invalid {field}")
    if result <= 0:
        raise ValueError(f"non-positive {field}")
    return result


def parse_velora_price(payload: Any, amount_in: int, token_in: str, token_out: str) -> tuple[int, float]:
    if not isinstance(payload, dict) or amount_in <= 0:
        raise ValueError("Velora price response or input amount is invalid")
    route = payload.get("priceRoute") if isinstance(payload.get("priceRoute"), dict) else payload
    if not isinstance(route, dict):
        raise ValueError("Velora price route missing")
    src = _amount(route.get("srcAmount"), "Velora source amount")
    dst = _amount(route.get("destAmount"), "Velora destination amount")
    if src != amount_in:
        raise ValueError("Velora price input amount mismatch")
    src_token = route.get("srcToken")
    dst_token = route.get("destToken")
    if isinstance(src_token, dict):
        src_token = src_token.get("address")
    if isinstance(dst_token, dict):
        dst_token = dst_token.get("address")
    if src_token is not None and str(src_token).lower() != token_in.lower():
        raise ValueError("Velora price input token mismatch")
    if dst_token is not None and str(dst_token).lower() != token_out.lower():
        raise ValueError("Velora price output token mismatch")
    try:
        gas_usd = float(route.get("gasCostUSD") or 0.0)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("Velora gas estimate is invalid")
    if gas_usd < 0:
        raise ValueError("Velora gas estimate is invalid")
    return dst, gas_usd
