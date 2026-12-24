"""Independent GeckoTerminal reference-price sanity checks (read-only)."""
from __future__ import annotations
import threading
import time
from typing import Any
import requests

BASE = "https://api.geckoterminal.com/api/v2"
NETWORKS = {
    "ethereum": "eth", "bsc": "bsc", "base": "base", "polygon": "polygon_pos",
    "arbitrum": "arbitrum", "optimism": "optimism", "avalanche": "avax",
    "linea": "linea", "solana": "solana",
}
_CACHE: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_LOCK = threading.Lock()
_CALLS = 0
_TTL = 900


def compare_reference_price(chain: str, address: str, dex_price: float,
                            max_deviation_pct: float = 20.0,
                            max_checks: int = 60) -> dict[str, Any]:
    """Reject only when an independent live reference exists and materially disagrees."""
    global _CALLS
    network = NETWORKS.get(str(chain).lower())
    token = str(address or "").strip()
    try:
        price = float(dex_price)
    except (TypeError, ValueError, OverflowError):
        price = 0.0
    if not network or not token or price <= 0:
        return {"known": False, "blocked": False, "reason": "unsupported_or_invalid"}
    key = (network, token.lower())
    now = time.time()
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and now - cached[0] < _TTL:
            reference = cached[1]
        else:
            if _CALLS >= max_checks:
                return {"known": False, "blocked": False, "reason": "run_check_cap"}
            _CALLS += 1
            reference = None
    if not (cached and now - cached[0] < _TTL):
        try:
            response = requests.get(
                f"{BASE}/networks/{network}/tokens/{token}",
                headers={"Accept": "application/json", "User-Agent": "arb-alert/5.0"},
                timeout=8,
            )
            response.raise_for_status()
            payload = response.json()
            attrs = (payload.get("data") or {}).get("attributes") if isinstance(payload, dict) else None
            ref_price = float(attrs.get("price_usd")) if isinstance(attrs, dict) and attrs.get("price_usd") else 0.0
            if ref_price > 0:
                reference = {"known": True, "price_usd": ref_price}
                with _LOCK:
                    _CACHE[key] = (now, reference)
            else:
                reference = {"known": False, "reason": "reference_missing"}
        except Exception as exc:
            reference = {"known": False, "reason": f"provider_{type(exc).__name__}"}
    if not reference.get("known"):
        return {"known": False, "blocked": False, "reason": reference.get("reason", "unknown")}
    ref_price = float(reference["price_usd"])
    deviation = abs(price / ref_price - 1.0) * 100.0
    blocked = deviation > max(1.0, min(100.0, float(max_deviation_pct)))
    return {
        "known": True, "blocked": blocked, "dex_price_usd": price,
        "reference_price_usd": ref_price, "deviation_pct": deviation,
        "reason": "reference_price_deviation" if blocked else "",
    }
