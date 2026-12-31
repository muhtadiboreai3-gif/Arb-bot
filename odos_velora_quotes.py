"""Unsigned, read-only quote adapters for Odos and Velora (ParaSwap).

Only pricing/quote endpoints are used. No calldata, approvals, build-tx,
signing, wallet address, or broadcast endpoint is called.
"""
from __future__ import annotations

from typing import Any

CHAIN_IDS = {
    "ethereum": 1, "bsc": 56, "base": 8453, "polygon": 137,
    "arbitrum": 42161, "optimism": 10, "avalanche": 43114, "linea": 59144,
}


def chain_id_for(chain: str) -> int:
    key = str(chain or "").strip().lower()
    if key not in CHAIN_IDS:
        raise ValueError(f"unsupported aggregator chain: {key}")
    return CHAIN_IDS[key]


def _amount(value: Any, field: str) -> int:
    try:
        result = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"invalid {field}")
    if result <= 0:
        raise ValueError(f"non-positive {field}")
    return result


def parse_odos_quote(payload: Any, amount_in: int, token_in: str, token_out: str) -> tuple[int, float]:
    if not isinstance(payload, dict) or amount_in <= 0:
        raise ValueError("Odos quote response or input amount is invalid")
    inputs = payload.get("inAmounts")
    outputs = payload.get("outAmounts")
    in_tokens = payload.get("inTokens")
    out_tokens = payload.get("outTokens")
    if not isinstance(inputs, list) or len(inputs) != 1:
        raise ValueError("Odos quote must contain exactly one input amount")
    if not isinstance(outputs, list) or len(outputs) != 1:
        raise ValueError("Odos quote must contain exactly one output amount")
    if not isinstance(in_tokens, list) or len(in_tokens) != 1:
        raise ValueError("Odos quote input token metadata missing")
    if not isinstance(out_tokens, list) or len(out_tokens) != 1:
        raise ValueError("Odos quote output token metadata missing")
    if not isinstance(in_tokens[0], dict) or not isinstance(out_tokens[0], dict):
        raise ValueError("Odos quote token metadata invalid")
    if str(in_tokens[0].get("tokenAddress", "")).lower() != token_in.lower():
        raise ValueError("Odos quote input token mismatch")
    if str(out_tokens[0].get("tokenAddress", "")).lower() != token_out.lower():
        raise ValueError("Odos quote output token mismatch")
    if _amount(inputs[0], "Odos input amount") != amount_in:
        raise ValueError("Odos quote input amount mismatch")
    output = _amount(outputs[0], "Odos output amount")
    gas_usd = float(payload.get("gasEstimateValue") or 0.0)
    if gas_usd < 0:
        raise ValueError("Odos gas estimate is invalid")
    return output, gas_usd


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
