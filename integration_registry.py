"""Truthful registry of read-only data and research integrations.

A catalog entry is not a live connection. Runtime status is derived only from
implemented adapters and required environment variables. No trading APIs,
wallet signing, order placement or withdrawal methods are exposed here.
"""
from __future__ import annotations

import os
from typing import Any

DISABLED_EXCHANGES = frozenset({"gate", "gateio", "gate.io"})

# status values: implemented, optional_key, research_only, external_product.
INTEGRATIONS: dict[str, dict[str, Any]] = {
    "ccxt": {"name": "CCXT Spot exchange market data", "status": "implemented", "module": "agent.py", "key_env": (), "kind": "cex"},
    "bingx_announcements": {"name": "BingX listings and announcements", "status": "implemented", "module": "new_listings_watcher.py", "key_env": (), "kind": "listing"},
    "okx_bybit_announcements": {"name": "OKX / Bybit announcements", "status": "implemented", "module": "announcement_monitor.py", "key_env": (), "kind": "listing"},
    "coingecko": {"name": "CoinGecko identity and exchange tickers", "status": "implemented", "module": "scan.py", "key_env": ("COINGECKO_API_KEY",), "kind": "discovery"},
    "dexscreener": {"name": "DEXScreener token and pool discovery", "status": "implemented", "module": "scan.py", "key_env": (), "kind": "dex_discovery"},
    "geckoterminal": {"name": "GeckoTerminal independent price sanity", "status": "implemented", "module": "price_sanity.py", "key_env": (), "kind": "price_reference"},
    "goplus": {"name": "GoPlus token security", "status": "implemented", "module": "goplus_security.py", "key_env": (), "kind": "security"},
    "honeypot": {"name": "Honeypot.is simulation", "status": "implemented", "module": "honeypot_is.py", "key_env": (), "kind": "security"},
    "tokensniffer": {"name": "TokenSniffer contract risk", "status": "optional_key", "module": "tokensniffer_security.py", "key_env": ("TOKENSNIFFER_API_KEY",), "kind": "security"},
    "kyberswap": {"name": "KyberSwap route quotes", "status": "implemented", "module": "agent.py", "key_env": (), "kind": "dex_quote"},
    "openocean": {"name": "OpenOcean route quote comparison", "status": "implemented", "module": "openocean_quotes.py", "key_env": (), "kind": "dex_quote"},
    "jupiter": {"name": "Jupiter Solana quote route", "status": "implemented", "module": "arb_alert_bot.py", "key_env": (), "kind": "dex_quote"},
    "birdeye": {"name": "Birdeye Solana discovery", "status": "optional_key", "module": "arb_alert_bot.py", "key_env": ("BIRDEYE_API_KEY",), "kind": "dex_discovery"},
    "coincarp": {"name": "CoinCarp listings and contract discovery", "status": "implemented", "module": "arb_alert_bot.py", "key_env": (), "kind": "discovery"},
    "genesis": {"name": "Genesis Arbitrage candidate feed", "status": "optional_key", "module": "external_source_utils.py", "key_env": ("GENESIS_API_KEY",), "kind": "candidate_feed"},
    "oneinch": {"name": "1inch read-only quote comparison", "status": "optional_key", "module": "arb_alert_bot.py", "key_env": ("ONEINCH_API_KEY",), "kind": "dex_quote"},
    "zeroex": {"name": "0x read-only indicative price", "status": "optional_key", "module": "arb_alert_bot.py", "key_env": ("ZEROX_API_KEY",), "kind": "dex_quote"},
    "odos": {"name": "Odos unsigned quote comparison", "status": "implemented", "module": "arb_alert_bot.py", "key_env": (), "enable_env": "ODOS_ENABLED", "kind": "dex_quote"},
    "velora": {"name": "Velora /prices read-only comparison", "status": "implemented", "module": "arb_alert_bot.py", "key_env": (), "enable_env": "VELORA_ENABLED", "kind": "dex_quote"},
    "hummingbot": {"name": "Hummingbot connector methodology", "status": "research_only", "module": "", "key_env": (), "kind": "research"},
    "arbitragescanner": {"name": "ArbitrageScanner signals", "status": "external_product", "module": "", "key_env": ("ARBITRAGESCANNER_API_KEY",), "kind": "candidate_feed"},
    "p2p_army": {"name": "P2P.Army signals", "status": "research_only", "module": "", "key_env": (), "kind": "research"},
    "spreadscan": {"name": "SpreadScan", "status": "research_only", "module": "", "key_env": (), "kind": "research"},
    "dexcexradar": {"name": "DexCexRadar", "status": "research_only", "module": "", "key_env": (), "kind": "research"},
    "voltarb": {"name": "VoltArb", "status": "research_only", "module": "", "key_env": (), "kind": "research"},
    "elizaos": {"name": "ElizaOS", "status": "external_product", "module": "", "key_env": (), "kind": "ai_framework"},
    "olas": {"name": "Olas / Autonolas", "status": "external_product", "module": "", "key_env": (), "kind": "ai_framework"},
    "virtuals": {"name": "Virtuals Protocol", "status": "external_product", "module": "", "key_env": (), "kind": "ai_framework"},
    "griffain": {"name": "Griffain", "status": "external_product", "module": "", "key_env": (), "kind": "ai_framework"},
    "wayfinder": {"name": "Wayfinder", "status": "external_product", "module": "", "key_env": (), "kind": "ai_framework"},
}

EXCHANGE_COVERAGE = {
    "bingx": "ccxt_spot",
    "lbank": "native_public_spot_adapter",
    "bitget": "ccxt_spot",
    "mexc": "ccxt_spot",
    "okx": "ccxt_spot",
    "binance": "ccxt_spot",
    "bybit": "ccxt_spot",
    "kucoin": "ccxt_spot",
    "htx": "ccxt_spot",
    "kraken": "ccxt_spot",
    "coinbase": "ccxt_spot",
    "gate": "disabled_by_user",
}


def integration_status(key: str, environ: dict[str, str] | None = None) -> dict[str, Any]:
    """Return truthful configured/implemented status; never test network connectivity."""
    item = INTEGRATIONS.get(str(key).strip().lower())
    if item is None:
        raise KeyError(key)
    env = os.environ if environ is None else environ
    required = tuple(item.get("key_env") or ())
    missing = [name for name in required if not str(env.get(name, "")).strip()]
    status = str(item["status"])
    switch = str(item.get("enable_env") or "").strip()
    if status == "optional_key" and not missing:
        status = "configured_not_connectivity_tested"
    elif status == "optional_key":
        status = "key_required"
    if switch and str(env.get(switch, "")).strip().lower() not in {"1", "true", "yes", "on"}:
        status = "disabled_by_default"
        missing.append(switch)
    elif switch:
        status = "configured_not_connectivity_tested"
    return {
        "id": str(key).strip().lower(),
        "name": item["name"],
        "status": status,
        "module": item.get("module") or None,
        "required_env": list(required),
        "missing_env": missing,
        "kind": item["kind"],
        "read_only": True,
        "trade_execution_enabled": False,
        "withdrawals_enabled": False,
    }


def integration_report(environ: dict[str, str] | None = None) -> dict[str, Any]:
    env = os.environ if environ is None else environ
    rows = [integration_status(key, env) for key in sorted(INTEGRATIONS)]
    exchanges = {
        name: ("disabled_by_user" if name in DISABLED_EXCHANGES else status)
        for name, status in EXCHANGE_COVERAGE.items()
    }
    return {
        "mode": "PAPER/read-only",
        "spot_only": True,
        "trade_execution_enabled": False,
        "wallet_signing_enabled": False,
        "withdrawals_enabled": False,
        "exchanges": exchanges,
        "integrations": rows,
        "counts": {
            "total": len(rows),
            "implemented": sum(row["status"] == "implemented" for row in rows),
            "key_required": sum(row["status"] == "key_required" for row in rows),
            "configured_not_connectivity_tested": sum(row["status"] == "configured_not_connectivity_tested" for row in rows),
            "research_or_external": sum(row["status"] in {"research_only", "external_product"} for row in rows),
        },
    }
