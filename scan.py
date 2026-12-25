"""Discover BingX/LBank spot coins with verified BSC/Base/Polygon contracts.
PAPER ONLY: reads public market data and quotes; never places orders or transfers.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import os
import time
from pathlib import Path

import requests
import agent

PLATFORM = {
    "bsc": "binance-smart-chain",
    "base": "base",
    "polygon": "polygon-pos",
}
RPC = {
    "bsc": "https://bsc-rpc.publicnode.com",
    "base": "https://base-rpc.publicnode.com",
    "polygon": "https://polygon-bor-rpc.publicnode.com",
}
CG = "https://api.coingecko.com/api/v3"
MIN_GAP = 0.01
BUDGET_SEC = 480
CACHE = Path("tokens_cache.json")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "arb-bot-paper-scanner/1.0"})


def get(url: str, **params):
    last_error = None
    for attempt in range(5):
        try:
            response = SESSION.get(url, params=params, timeout=30)
            if response.status_code == 429:
                wait = min(60, int(response.headers.get("Retry-After", 10 * (attempt + 1))))
                time.sleep(max(1, wait))
                continue
            response.raise_for_status()
            return response.json()
        except (requests.RequestException, ValueError) as exc:
            last_error = exc
            if attempt == 4:
                break
            time.sleep(min(30, 2 ** attempt))
    raise RuntimeError(f"GET failed for {url}: {type(last_error).__name__ if last_error else 'rate limited'}")


def decimals(chain: str, addr: str) -> int:
    response = SESSION.post(
        RPC[chain],
        timeout=20,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "eth_call",
            "params": [{"to": addr, "data": "0x313ce567"}, "latest"],
        },
    )
    response.raise_for_status()
    payload = response.json()
    result = payload.get("result")
    if not isinstance(result, str) or not result.startswith("0x") or result == "0x":
        raise ValueError("token decimals call returned no result")
    value = int(result, 16)
    if not 0 <= value <= 36:
        raise ValueError(f"implausible token decimals: {value}")
    return value


def build_tokens():
    """Resolve exchange tickers to CoinGecko coin IDs, then exact chain contracts."""
    if CACHE.exists():
        try:
            old = json.loads(CACHE.read_text(encoding="utf-8"))
            if time.time() - float(old.get("time", 0)) < 86400 and old.get("tokens"):
                return old["tokens"]
        except (OSError, ValueError, TypeError):
            pass

    coin_rows = get(CG + "/coins/list", include_platform="true")
    coins = {
        row["id"]: row.get("platforms") or {}
        for row in coin_rows
        if isinstance(row, dict) and row.get("id")
    }
    tokens = {}
    for cex in agent.CEXES:
        for page in range(1, 60):
            payload = get(f"{CG}/exchanges/{cex}/tickers", page=page)
            tickers = payload.get("tickers", []) if isinstance(payload, dict) else []
            if not tickers:
                break
            for ticker in tickers:
                if not isinstance(ticker, dict) or str(ticker.get("target", "")).upper() != "USDT":
                    continue
                symbol = str(ticker.get("base") or "").strip().upper()
                coin_id = ticker.get("coin_id")
                if not symbol or not coin_id:
                    continue
                platforms = coins.get(coin_id, {})
                for chain, platform in PLATFORM.items():
                    address = str(platforms.get(platform) or "").strip()
                    if address.startswith("0x") and address.lower() != agent.STABLE[chain][0].lower():
                        tokens[f"{cex}|{symbol}|{chain}"] = [cex, symbol, chain, address]
            time.sleep(1.0)

    if not tokens:
        raise RuntimeError("CoinGecko returned no exchange-listed tokens with supported contracts")
    result = list(tokens.values())
    temp = CACHE.with_suffix(".tmp")
    temp.write_text(json.dumps({"time": time.time(), "tokens": result}), encoding="utf-8")
    temp.replace(CACHE)
    return result


def dex_prices(chain: str, addresses: list[str]):
    """Return address -> USD price, choosing the highest-liquidity indexed pool."""
    best = {}
    todo = sorted({str(address).lower() for address in addresses if address})
    for offset in range(0, len(todo), 30):
        batch = todo[offset:offset + 30]
        try:
            pairs = get(f"https://api.dexscreener.com/tokens/v1/{chain}/{','.join(batch)}")
        except Exception as exc:
            print(f"DEX lookup failed {chain} batch {offset}: {type(exc).__name__}")
            continue
        if not isinstance(pairs, list):
            continue
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            token = pair.get("baseToken") or {}
            address = str(token.get("address") or "").lower()
            price = pair.get("priceUsd")
            liquidity = float((pair.get("liquidity") or {}).get("usd") or 0)
            if address not in batch or not price:
                continue
            try:
                price_value = float(price)
            except (TypeError, ValueError):
                continue
            if price_value <= 0:
                continue
            if address not in best or liquidity > best[address][1]:
                best[address] = (price_value, liquidity)
        time.sleep(0.25)
    return {address: values[0] for address, values in best.items()}


def candidates(tokens, cex_prices, dex):
    found = []
    for cex, symbol, chain, address in tokens:
        ticker = cex_prices.get(cex, {}).get(f"{symbol}/USDT") or {}
        cex_price = ticker.get("last") if isinstance(ticker, dict) else None
        dex_price = dex.get(chain, {}).get(address.lower())
        try:
            cex_price, dex_price = float(cex_price), float(dex_price)
        except (TypeError, ValueError):
            continue
        if cex_price > 0 and dex_price > 0:
            gap = abs(cex_price / dex_price - 1)
            if gap >= MIN_GAP:
                found.append((gap, cex, symbol, chain, address))
    return sorted(found, reverse=True)


def main():
    if os.getenv("PAUSED", "").strip() == "1":
        print("scan paused by PAUSED=1")
        return

    import ccxt

    tokens = build_tokens()
    exchanges = {}
    prices = {}
    for name in agent.CEXES:
        try:
            exchange = getattr(ccxt, name)({"enableRateLimit": True, "timeout": 30000})
            exchange.load_markets()
            exchanges[name] = exchange
            prices[name] = exchange.fetch_tickers()
        except Exception as exc:
            print(f"{name} market data unavailable: {type(exc).__name__}")
    if not exchanges:
        raise RuntimeError("all CEX adapters failed; no scan performed")

    dex = {}
    for chain in PLATFORM:
        chain_addresses = [row[3] for row in tokens if row[2] == chain]
        dex[chain] = dex_prices(chain, chain_addresses)

    found = candidates(tokens, prices, dex)
    rows, checked, failed = [], 0, 0
    start = time.monotonic()
    decimals_cache = {}

    for _, cex, symbol, chain, address in found:
        if time.monotonic() - start > BUDGET_SEC:
            print("confirmation budget reached; remaining candidates deferred to next run")
            break
        if cex not in exchanges:
            continue
        try:
            market = f"{symbol}/USDT"
            if market not in exchanges[cex].markets:
                continue
            key = (chain, address.lower())
            if key not in decimals_cache:
                decimals_cache[key] = decimals(chain, address)
            book = exchanges[cex].fetch_order_book(market, limit=20)
            results = agent.evaluate(
                book, agent.CEXES[cex], chain, address, decimals_cache[key]
            )
            checked += 1
            for side, net in results:
                if net > agent.MIN_NET_USD:
                    timestamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                    rows.append([timestamp, cex, chain, symbol, side, round(net, 4)])
        except Exception as exc:
            failed += 1
            print(f"candidate failed {cex}/{symbol}/{chain}: {type(exc).__name__}")
        time.sleep(0.25)

    new_file = not os.path.exists(agent.LOG)
    with open(agent.LOG, "a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(["time_utc", "cex", "chain", "symbol", "direction", "net_usd"])
        writer.writerows(rows)

    if rows:
        ranked = sorted(rows, key=lambda row: -row[5])
        for offset in range(0, len(ranked), 35):
            message = "🧪 PAPER فقط — أسعار وعروض تقديرية، لا توجد صفقات أو تحويلات حقيقية\n"
            message += "\n".join(
                f"{row[3]} | {row[2]} | {row[1]} | {row[4]} | صافي تقديري: ${row[5]:.4f}"
                for row in ranked[offset:offset + 35]
            )
            agent.telegram(message)

    print(
        f"tokens={len(tokens)} candidates={len(found)} checked={checked} "
        f"failed={failed} paper_opportunities={len(rows)}"
    )


if __name__ == "__main__":
    main()
