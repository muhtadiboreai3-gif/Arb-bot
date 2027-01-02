"""Read-only capability registry for external AI trading-agent ecosystems.

This module deliberately does not load third-party agent runtimes or execute trades.
Existing market access remains in the scanner's CCXT adapters and verified alert pipeline.
"""
from __future__ import annotations

import json
import os
from typing import Any

DISABLED_EXCHANGES = frozenset({"gate", "gateio", "gate.io"})

EXCHANGE_AGENT_KITS = {
    "okx": {"name": "OKX Agent Trade Kit", "mode": "existing_ccxt_market_data", "credentials": False},
    "binance": {"name": "Binance Agent Skills", "mode": "existing_ccxt_market_data", "credentials": False},
    "kraken": {"name": "Kraken CLI for AI Agents", "mode": "existing_ccxt_market_data", "credentials": False},
    "bingx": {"name": "BingX AI", "mode": "existing_ccxt_market_data", "credentials": False},
}

AGENT_FRAMEWORKS = {
    "elizaos": {"name": "ElizaOS", "mode": "external_framework_not_embedded"},
    "olas": {"name": "Olas / Autonolas", "mode": "external_framework_not_embedded"},
    "virtuals": {"name": "Virtuals Protocol", "mode": "external_protocol_not_embedded"},
    "griffain": {"name": "Griffain", "mode": "external_service_not_embedded"},
    "wayfinder": {"name": "Wayfinder", "mode": "external_framework_not_embedded"},
}

ARBITRAGE_PLATFORMS = {
    "arbitragescanner": {"name": "ArbitrageScanner AI Agents", "mode": "optional_external_api_requires_plan_and_key"},
    "superbots": {"name": "SuperBots", "mode": "external_product_not_connected"},
    "pionex": {"name": "Pionex Arbitrage Bot", "mode": "external_product_not_connected"},
    "cryptohopper": {"name": "Cryptohopper AI", "mode": "external_product_not_connected"},
    "haasonline": {"name": "HaasOnline", "mode": "external_product_not_connected"},
    "bitsgap": {"name": "Bitsgap", "mode": "external_product_not_connected"},
    "3commas": {"name": "3Commas", "mode": "external_product_not_connected"},
}

GITHUB_AGENT_PROJECTS = {
    "asonglin/cross-exchange-ai-arbitrage-bot": "reference_only_not_imported",
    "BhaveshG-22/ai-trade-agent": "reference_only_not_imported",
    "wordystepuncl/ai-arbitrage-bot": "reference_only_not_imported",
    "padmarajkore/Ai-crypto-trading-system": "reference_only_not_imported",
    "EthanAlgoX/LLM-TradeBot": "reference_only_not_imported",
    "double-k-3033/Blockchain-AI-Agent": "reference_only_not_imported",
    "Ganador1/FenixAI_tradingBot": "reference_only_not_imported",
    "davepoon/buildwithclaude": "reference_only_not_imported",
    "freqtrade/freqtrade (FreqAI)": "research_and_backtesting_reference",
    "jesse-ai/jesse": "research_and_backtesting_reference",
}


def enabled_exchange_agent_kits(configured_exchanges: list[str] | tuple[str, ...] | None = None) -> dict[str, dict[str, Any]]:
    """Return supported read-only native exchange kits already covered by CCXT."""
    if configured_exchanges is None:
        configured_exchanges = os.getenv(
            "EXCHANGES", "bingx,binance,bybit,okx,kucoin,lbank,kraken,coinbase"
        ).split(",")
    enabled = {str(item).strip().lower() for item in configured_exchanges}
    enabled -= DISABLED_EXCHANGES
    return {
        exchange: dict(details)
        for exchange, details in EXCHANGE_AGENT_KITS.items()
        if exchange in enabled
    }


def integration_report(configured_exchanges: list[str] | tuple[str, ...] | None = None) -> dict[str, Any]:
    """Describe what is available without implying third-party accounts are connected."""
    return {
        "mode": "read_only",
        "trade_execution_enabled": False,
        "withdrawals_enabled": False,
        "disabled_exchanges": sorted(DISABLED_EXCHANGES),
        "exchange_agent_kits": enabled_exchange_agent_kits(configured_exchanges),
        "agent_frameworks": AGENT_FRAMEWORKS,
        "arbitrage_platforms": ARBITRAGE_PLATFORMS,
        "github_projects": GITHUB_AGENT_PROJECTS,
        "ai_advisory": {"mode": "openai_compatible_advisory_only", "roles": ["security", "route", "data", "net_profit", "liquidity_depth", "market_activity", "pool_maturity", "route_consistency", "token_identity"], "per_role_environment": ["AI_<ROLE>_API_URL", "AI_<ROLE>_API_KEY", "AI_<ROLE>_MODEL"], "shared_fallback": ["OPENROUTER_API_KEY", "OPENROUTER_MODEL"], "multi_agent_switch": "AI_MULTI_AGENT_ENABLED=1", "can_change_profit_or_eligibility": False, "can_execute_trades": False},
        "note": (
            "OKX, Binance, Kraken and BingX public market data are already accessed through "
            "the scanner's CCXT layer when configured. Native trading kits, third-party "
            "platform accounts and autonomous agent runtimes are catalogued only; they "
            "are not installed, authenticated or allowed to place orders. The built-in nine-role AI reviewer can call OpenAI-compatible advisory endpoints only."
        ),
    }


if __name__ == "__main__":
    print(json.dumps(integration_report(), ensure_ascii=False, indent=2, sort_keys=True))
