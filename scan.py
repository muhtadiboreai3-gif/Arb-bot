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
            if time.time() - float(old.get("time", 0)) < 21600 and old.get("tokens"):  # refresh listings every 6h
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
                        tokens[f"{cex}|{symbol}|{chain}|{address.lower()}"] = [cex, symbol, chain, address]
            time.sleep(1.0)

    if not tokens:
        raise RuntimeError("CoinGecko returned no exchange-listed tokens with supported contracts")
    result = list(tokens.values())
    temp = CACHE.with_suffix(".tmp")
    temp.write_text(json.dumps({"time": time.time(), "tokens": result}), encoding="utf-8")
    temp.replace(CACHE)
    return result


def dex_prices(chain: str, addresses: list[str]):
    """Return best indexed USD reference price and liquidity for either side of a pool.
    This is a discovery reference only; agent.evaluate obtains executable route quotes.
    """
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
        requested = set(batch)
        for pair in pairs:
            if not isinstance(pair, dict):
                continue
            liquidity = float((pair.get("liquidity") or {}).get("usd") or 0)
            base = pair.get("baseToken") or {}
            quote_token = pair.get("quoteToken") or {}
            base_addr = str(base.get("address") or "").lower()
            quote_addr = str(quote_token.get("address") or "").lower()
            try:
                base_price = float(pair.get("priceUsd") or 0)
            except (TypeError, ValueError):
                base_price = 0.0
            if base_addr in requested and base_price > 0:
                if base_addr not in best or liquidity > best[base_addr][1]:
                    best[base_addr] = (base_price, liquidity)
            if quote_addr in requested and base_price > 0:
                try:
                    price_native = float(pair.get("priceNative") or 0)
                    quote_price = base_price / price_native if price_native > 0 else 0.0
                except (TypeError, ValueError):
                    quote_price = 0.0
                if quote_price > 0 and (quote_addr not in best or liquidity > best[quote_addr][1]):
                    best[quote_addr] = (quote_price, liquidity)
        time.sleep(0.25)
    return {address: values[0] for address, values in best.items()}


def candidates(tokens, cex_prices, dex):
    """Use executable-side CEX quotes as a broad prefilter, not last trade."""
    found = []
    for cex, symbol, chain, address in tokens:
        ticker = cex_prices.get(cex, {}).get(f"{symbol}/USDT") or {}
        if not isinstance(ticker, dict):
            continue
        try:
            dex_price = float(dex.get(chain, {}).get(address.lower()) or 0)
            bid = float(ticker.get("bid") or 0)
            ask = float(ticker.get("ask") or 0)
        except (TypeError, ValueError):
            continue
        if dex_price <= 0:
            continue
        gaps = []
        if bid > 0:
            gaps.append(abs(bid / dex_price - 1))
        if ask > 0:
            gaps.append(abs(ask / dex_price - 1))
        gap = max(gaps, default=0.0)
        if gap >= MIN_GAP:
            found.append((gap, cex, symbol, chain, address))
    return sorted(found, key=lambda row: (row[0], row[1], row[2], row[3], row[4].lower()), reverse=True)


def main():
    if os.getenv("PAUSED", "").strip() == "1":
        print("scan paused by PAUSED=1")
        return

    import ccxt

    tokens = build_tokens()
    exchanges = {}
    prices = {}
    issues = []
    for name in agent.CEXES:
        try:
            exchange = getattr(ccxt, name)({"enableRateLimit": True, "timeout": 30000})
            exchange.load_markets()
            exchanges[name] = exchange
            prices[name] = exchange.fetch_tickers()
        except Exception as exc:
            issues.append(f"{name}: {type(exc).__name__}")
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
            issues.append(f"{cex}/{symbol}/{chain}: {type(exc).__name__}")
            print(f"candidate failed {cex}/{symbol}/{chain}: {type(exc).__name__}")
        time.sleep(0.25)

    new_file = not os.path.exists(agent.LOG)
    with open(agent.LOG, "a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if new_file:
            writer.writerow(["time_utc", "cex", "chain", "symbol", "direction", "net_usd"])
        writer.writerows(rows)

    # Always send a heartbeat/status report, even when no opportunity passes.
    # This distinguishes a healthy scan with zero results from a silent/broken workflow.
    ranked = sorted(rows, key=lambda row: -row[5])
    header = (
        "🧪 تقرير ماسح PAPER — Spot فقط\n"
        "قراءة ومحاكاة فقط: لا أوامر شراء/بيع، لا توقيع، لا تحويلات.\n"
        "تنبيه: أسعار DEX وعروض المسارات تقديرية؛ عقد شبكة CEX وحالة الإيداع/السحب "
        "ليسا مؤكدين تلقائياً. لا تعتبرها فرصة تنفيذ حقيقية.\n"
        f"الرموز: {len(tokens)} | المرشحات: {len(found)} | فحوص التأكيد: {checked} | "
        f"أخطاء المرشحين: {failed} | نتائج PAPER: {len(rows)}"
    )
    if ranked:
        lines = [
            f"{row[3]} | {row[2]} | {row[1]} | {row[4]} | صافي تقديري: ${row[5]:.4f}"
            for row in ranked[:50]
        ]
        message = header + "\n\n" + "\n".join(lines)
        if len(ranked) > 50:
            message += f"\n... وهناك {len(ranked) - 50} نتيجة أخرى في سجل PAPER."
    else:
        message = header + "\n\nلا توجد فرص اجتازت فحص الأسعار والعمق وعرض DEX في هذه الدورة."
    if issues:
        message += "\n\nمشكلات المصادر (مختصر): " + "؛ ".join(issues[:5])
        if len(issues) > 5:
            message += f"؛ ومشكلات أخرى: {len(issues) - 5}"
    agent.telegram(message)

    print(
        f"tokens={len(tokens)} candidates={len(found)} checked={checked} "
        f"failed={failed} paper_opportunities={len(rows)} issues={len(issues)}"
    )


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"fatal scanner error: {type(exc).__name__}")
        try:
            agent.telegram(
                "⚠️ تعذر إكمال دورة ماسح PAPER.\n"
                f"نوع الخطأ: {type(exc).__name__}.\n"
                "راجع سجل GitHub Actions للتفاصيل. لم يتم تنفيذ أي صفقة أو تحويل."
            )
        except Exception as notify_exc:
            print(f"Telegram failure notice could not be sent: {type(notify_exc).__name__}")
        raise
