"""Strict, unsigned quote-response parsers for optional EVM aggregators.

Only 1inch /quote and 0x /price are supported. This module never builds
calldata, requests allowances, signs, submits or broadcasts transactions.
"""
from __future__ import annotations

from typing import Any

CHAIN_IDS = {
    "ethereum": 1,
    "bsc": 56,
    "base": 8453,
    "polygon": 137,
    "arbitrum": 42161,
    "optimism": 10,
    "avalanche": 43114,
    "linea": 59144,
}


def chain_id_for(chain: str) -> int:
    key = str(chain or "").strip().lower()
    if key not in CHAIN_IDS:
        raise ValueError(f"unsupported EVM quote chain: {key}")
    return CHAIN_IDS[key]


def _same_address(value: Any, expected: str) -> bool:
    return isinstance(value, str) and value.lower() == str(expected).lower()


def parse_1inch_quote(payload: Any, token_in: str, token_out: str, amount_in: int) -> tuple[int, float]:
    if not isinstance(payload, dict) or amount_in <= 0:
        raise ValueError("1inch quote response or input amount is invalid")
    src = payload.get("srcToken") or {}
    dst = payload.get("dstToken") or {}
    if not isinstance(src, dict) or not isinstance(dst, dict):
        raise ValueError("1inch quote token metadata is invalid")
    if not _same_address(src.get("address"), token_in):
        raise ValueError("1inch quote input token mismatch")
    if not _same_address(dst.get("address"), token_out):
        raise ValueError("1inch quote output token mismatch")
    try:
        src_amount = int(payload.get("srcAmount", amount_in))
        dst_amount = int(payload.get("dstAmount", 0))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("1inch quote amounts are invalid")
    if src_amount != amount_in or dst_amount <= 0:
        raise ValueError("1inch quote amount mismatch or empty output")
    # The scanner applies its independent conservative network-cost estimate.
    return dst_amount, 0.0


def parse_zeroex_price(payload: Any, token_in: str, token_out: str, amount_in: int) -> tuple[int, float]:
    if not isinstance(payload, dict) or amount_in <= 0:
        raise ValueError("0x price response or input amount is invalid")
    if payload.get("liquidityAvailable") is False:
        raise ValueError("0x reports no liquidity for this route")
    if not _same_address(payload.get("sellToken"), token_in):
        raise ValueError("0x price input token mismatch")
    if not _same_address(payload.get("buyToken"), token_out):
        raise ValueError("0x price output token mismatch")
    try:
        sell_amount = int(payload.get("sellAmount", 0))
        buy_amount = int(payload.get("buyAmount", 0))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("0x price amounts are invalid")
    if sell_amount != amount_in or buy_amount <= 0:
        raise ValueError("0x price amount mismatch or empty output")
    # /price is indicative, not a firm fill; network cost is estimated separately.
    return buy_amount, 0.0
