"""Read-only OpenOcean quote endpoint adapter. Never requests swap calldata."""
from __future__ import annotations

from typing import Any

CHAIN_CODES = {
    "ethereum": "eth",
    "bsc": "bsc",
    "base": "base",
    "polygon": "polygon",
    "arbitrum": "arbitrum",
    "optimism": "optimism",
    "avalanche": "avax",
    "linea": "linea",
}


def supported_openocean_chain(chain: str) -> str | None:
    return CHAIN_CODES.get(str(chain or "").strip().lower())


def parse_openocean_quote(payload: Any, expected_amount: int) -> tuple[int, float]:
    if not isinstance(payload, dict) or payload.get("code") not in (200, "200", None):
        raise ValueError("OpenOcean quote response is invalid")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ValueError("OpenOcean quote data missing")
    try:
        in_amount = int(data.get("inAmount", 0))
        out_amount = int(data.get("outAmount", 0))
    except (TypeError, ValueError):
        raise ValueError("OpenOcean quote amounts are invalid")
    if expected_amount <= 0 or in_amount != expected_amount or out_amount <= 0:
        raise ValueError("OpenOcean quote does not match requested amount")
    # Network gas is calculated independently by the scanner; do not infer USD gas cost here.
    return out_amount, 0.0
