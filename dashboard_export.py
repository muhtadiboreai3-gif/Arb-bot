#!/usr/bin/env python3
"""Run the existing read-only scanner and export confirmed alert candidates for Pages."""
from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import arb_run  # applies the repository's existing read-only patches
from wallet_links import bitget_wallet_pancakeswap_url, is_pancakeswap_pool
import market_ws

m = arb_run.m
OUT = Path("docs/data.json")
NEW: list[dict[str, Any]] = []
_scan_started = time.time()
_format_dex = m.format_alert
_format_cex = m.format_cex_cex_alert


def venue(value: Any) -> str:
    return arb_run.EXCHANGE_NAMES.get(str(value).lower(), str(value))


def format_alert(row: tuple) -> str:
    # Current CEX↔DEX row: net, symbol, exchange, chain, direction, bid, ask,
    # exact, DEX price, pool, risky, network.
    net, symbol, exchange, chain, direction, bid, ask, _exact, price, pool, risky = row[:11]
    pool = pool if isinstance(pool, dict) else {}
    cfg = m.CHAIN_CONFIG.get(chain, {})
    dex = "Jupiter" if cfg.get("solana") else "KyberSwap"
    cex = venue(exchange)
    buy, sell = (dex, cex) if direction == "dex2cex" else (cex, dex)
    buy_price, sell_price = (price, bid) if direction == "dex2cex" else (ask, price)
    network = row[11] if len(row) > 11 and isinstance(row[11], dict) else {}
    NEW.append({
        "id": f"cex-dex:{symbol}:{chain}:{exchange}:{direction}",
        "kind": "cex-dex",
        "time": time.time(),
        "symbol": str(symbol),
        "buy": buy,
        "sell": sell,
        "net": float(net),
        "buyPrice": float(buy_price),
        "sellPrice": float(sell_price),
        "chain": cfg.get("name", chain),
        "liquidity": m.num(pool.get("liq")),
        "volume": m.num(pool.get("vol")),
        "contract": str(pool.get("addr") or ""),
        "url": str(pool.get("url") or ""),
        "dexSource": str(pool.get("dex") or ""),
        "pancakeSwap": is_pancakeswap_pool(pool),
        "bitgetWalletUrl": bitget_wallet_pancakeswap_url(chain, pool, direction, cfg),
        "risky": bool(risky),
        "networkMatch": bool(network.get("match")),
        "networkChecked": bool(network),
        "depositWithdrawChecked": network.get("network_confirmed") is True,
    })
    return _format_dex(row)


def format_cex_cex_alert(candidate: dict, net: float) -> str:
    transfer = candidate.get("transfer") or {}
    NEW.append({
        "id": (
            f"cex-cex:{candidate.get('symbol', '')}:"
            f"{candidate.get('buy_exchange', '')}:{candidate.get('sell_exchange', '')}"
        ),
        "kind": "cex-cex",
        "time": time.time(),
        "symbol": str(candidate.get("symbol") or ""),
        "buy": venue(candidate.get("buy_exchange", "")),
        "sell": venue(candidate.get("sell_exchange", "")),
        "net": float(net),
        "chain": str(transfer.get("chain") or ""),
        "risky": False,
        "networkChecked": bool(transfer),
        "networkMatch": bool(transfer),
    })
    return _format_cex(candidate, net)


def export(ok: bool, error: str | None = None) -> None:
    try:
        previous = json.loads(OUT.read_text(encoding="utf-8"))
        old_items = previous.get("items", [])
        if not isinstance(old_items, list):
            old_items = []
    except (OSError, ValueError, TypeError):
        old_items = []

    # Keep the newest occurrence of each route; retain older routes for history.
    merged: dict[str, dict[str, Any]] = {}
    for item in NEW + old_items:
        if not isinstance(item, dict):
            continue
        key = str(item.get("id") or (
            f"{item.get('symbol')}:{item.get('buy')}:{item.get('sell')}:{item.get('chain')}"
        ))
        if key not in merged:
            merged[key] = item
    items = sorted(merged.values(), key=lambda item: float(item.get("time") or 0), reverse=True)[:200]

    diagnostics = getattr(m, "CEX_DIAGNOSTICS", {})
    if not isinstance(diagnostics, dict):
        diagnostics = {}
    ws_health = {}
    for exchange in ("binance", "okx", "bybit"):
        fresh = sum(1 for symbol in market_ws._symbols()
                    if market_ws.get_cached_book(exchange, symbol) is not None)
        ws_health[exchange] = {"freshBooks": fresh, "watchSymbols": len(market_ws._symbols())}
    data = {
        "websocket": ws_health,
        "updated": time.time(),
        "started": _scan_started,
        "durationSeconds": round(time.time() - _scan_started, 2),
        "ok": bool(ok),
        "status": "success" if ok else "failed",
        "error": error,
        "found": len(NEW),
        "exchanges": sum(
            diagnostic.get("status") in ("ok", "partial")
            for diagnostic in diagnostics.values() if isinstance(diagnostic, dict)
        ),
        "symbols": max(
            (int(diagnostic.get("symbols", 0) or 0)
             for diagnostic in diagnostics.values() if isinstance(diagnostic, dict)),
            default=0,
        ),
        "items": items,
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


m.format_alert = format_alert
m.format_cex_cex_alert = format_cex_cex_alert


if __name__ == "__main__":
    success = False
    failure = None
    try:
        m.main()
        success = True
    except Exception as exc:
        failure = type(exc).__name__
        raise
    finally:
        export(success, failure)
