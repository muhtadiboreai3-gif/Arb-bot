"""CEX-DEX arbitrage agent, PAPER TRADING only (no keys, no real orders)."""
from __future__ import annotations

import csv
import datetime as dt
import math
import os
import time

import requests

from trade_config import TRADE_MODE, EVALUATION_SIZES, configured_size

SIZE_USD = EVALUATION_SIZES[-1] if EVALUATION_SIZES else 0.0
MIN_NET_PCT = max(0.0, float(os.getenv("MIN_NET_PCT", "1.0")))
MIN_NET_USD = max(float(os.getenv("MIN_NET_USD", "0.10")), SIZE_USD * MIN_NET_PCT / 100.0) if SIZE_USD else float(os.getenv("MIN_NET_USD", "0.10"))

def minimum_net_usd(size):
    return max(float(os.getenv("MIN_NET_USD", "0.10")), float(size) * MIN_NET_PCT / 100.0)
REBALANCE_USD = 0.05
MAX_ROUNDTRIP_LOSS = 0.10
DEFAULT_CEX_FEES = {
    "bingx": 0.001, "lbank": 0.001, "binance": 0.001, "bybit": 0.001,
    "okx": 0.001, "kucoin": 0.001, "kraken": 0.0026, "coinbase": 0.006,
    "bitget": 0.001, "mexc": 0.001, "htx": 0.002,
}
_DISABLED_CEXES = {"gate", "gateio", "gate.io"}
_enabled_cexes = [x.strip().lower() for x in os.getenv("SCAN_CEXES", os.getenv("EXCHANGES", ",".join(DEFAULT_CEX_FEES))).split(",") if x.strip()]
CEXES = {name: DEFAULT_CEX_FEES[name] for name in _enabled_cexes
         if name in DEFAULT_CEX_FEES and name not in _DISABLED_CEXES}
LOG = "paper_trades.csv"
STABLE = {
    "bsc": ("0x55d398326f99059fF775485246999027B3197955", 18),
    "base": ("0x833589fCD6eDb6E08f4c7C32D4f71b54bdA02913", 6),
    "polygon": ("0xc2132D05D31c914a87C6611C10748AEb04B58e8F", 6),
}
TOKENS = [
    ("CAKE", "bsc", "0x0E09FaBB73Bd3Ade0a17ECC321fD13a19e81cE82", 18),
    ("FLOKI", "bsc", "0xfb5B838b6cfEEdC2873aB27866079AC55363D37E", 9),
    ("AERO", "base", "0x940181a94A35A4569E4529A3CDfB74e38FD98631", 18),
    ("BRETT", "base", "0x532f27101965dd16442E59d40670FaF5eBB142E4", 18),
    ("AAVE", "polygon", "0xD6DF932A45C0f255f85145f286eA0b292B21C90B", 18),
]

def quote(chain, token_in, token_out, amount_in):
    """Return a validated read-only KyberSwap route quote (raw output, gas USD)."""
    if chain not in STABLE:
        raise ValueError(f"unsupported chain: {chain}")
    amount = int(amount_in)
    if amount <= 0:
        raise ValueError("quote amount must be positive")
    response = requests.get(
        f"https://aggregator-api.kyberswap.com/{chain}/api/v1/routes",
        params={"tokenIn": token_in, "tokenOut": token_out, "amountIn": str(amount)},
        headers={"X-Client-Id": "arb-paper"},
        timeout=20,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("code") not in (0, "0"):
        raise ValueError("KyberSwap returned an unsuccessful route response")
    summary = ((payload.get("data") or {}).get("routeSummary") or {})
    # Never accept a quote for a different token pair or amount.
    if str(summary.get("tokenIn") or "").lower() != token_in.lower():
        raise ValueError("KyberSwap quote input token mismatch")
    if str(summary.get("tokenOut") or "").lower() != token_out.lower():
        raise ValueError("KyberSwap quote output token mismatch")
    if str(summary.get("amountIn") or "") != str(amount):
        raise ValueError("KyberSwap quote input amount mismatch")
    amount_out = int(summary.get("amountOut") or 0)
    if summary.get("gasUsd") is None:
        raise ValueError("KyberSwap quote is missing gas cost")
    gas_value = float(summary["gasUsd"])
    if amount_out <= 0 or not math.isfinite(gas_value) or gas_value < 0:
        raise ValueError("KyberSwap returned an invalid or empty route")
    return amount_out, gas_value

def fill(levels, qty=None, usd=None):
    """Walk an order book; return the filled counterpart or None if depth is insufficient."""
    need = qty if qty is not None else usd
    if need is None or need <= 0:
        return None
    got = 0.0
    for price, amount, *_ in levels:
        if price <= 0 or amount <= 0:
            continue
        capacity = amount if qty is not None else price * amount
        take = min(need, capacity)
        got += take * price if qty is not None else take / price
        need -= take
        if need <= 1e-12:
            return got
    return None

def evaluate(book, fee, chain, token, decimals, q=quote, size=SIZE_USD):
    stable, stable_decimals = STABLE[chain]
    bought_raw, gas_buy = q(chain, stable, token, size * 10**stable_decimals)
    if bought_raw <= 0:
        return []
    back_raw, _ = q(chain, token, stable, bought_raw)
    if back_raw / 10**stable_decimals < size * (1 - MAX_ROUNDTRIP_LOSS):
        return []
    results = []
    # Buy on DEX, sell into CEX bids.
    proceeds = fill(book.get("bids", []), qty=bought_raw / 10**decimals)
    if proceeds is not None:
        results.append(("DEX->CEX", proceeds * (1 - fee) - size - gas_buy - REBALANCE_USD))
    # Buy from CEX asks, then sell on DEX.
    quantity = fill(book.get("asks", []), usd=size)
    if quantity is not None:
        out_raw, gas_sell = q(chain, token, stable, quantity * (1 - fee) * 10**decimals)
        results.append(("CEX->DEX", out_raw / 10**stable_decimals - size - gas_sell - REBALANCE_USD))
    return results

def telegram(message):
    """Send PAPER alert and fail loudly if Telegram rejects it."""
    token = os.getenv("TELEGRAM_TOKEN")
    chat = os.getenv("TELEGRAM_CHAT_ID")
    if not (token and chat):
        print("Telegram credentials missing; alert follows:")
        print(message)
        return False

    # Keep each request below Telegram's 4096-character message limit.
    lines = message.splitlines()
    chunks, current = [], ""
    for line in lines:
        candidate = line if not current else current + "\n" + line
        if len(candidate) > 3800 and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)

    for chunk in chunks:
        response = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            data={"chat_id": chat, "text": chunk},
            timeout=20,
        )
        response.raise_for_status()
        payload = response.json()
        if payload.get("ok") is not True:
            raise RuntimeError("Telegram API rejected the PAPER alert")
    return True


def main():
    if os.getenv("PAUSED", "").strip() == "1":
        print("paper-agent paused")
        return
    import ccxt

    rows, errors = [], []
    if TRADE_MODE == "MONITOR":
        print("MONITOR mode: market discovery only; no simulated capital or net-profit claims.")
        return
    for name, fee in CEXES.items():
        try:
            exchange_class = getattr(ccxt, name)
            exchange = exchange_class({"enableRateLimit": True})
            exchange.load_markets()
        except Exception as exc:
            errors.append(f"{name} init: {type(exc).__name__}")
            continue

        for symbol, chain, contract, decimals in TOKENS:
            try:
                market_symbol = f"{symbol}/USDT"
                if market_symbol not in exchange.markets:
                    raise ValueError("spot market unavailable")
                book = exchange.fetch_order_book(market_symbol, limit=20)
                for size in EVALUATION_SIZES:
                    for direction, net in evaluate(book, fee, chain, contract, decimals, size=size):
                        if net > minimum_net_usd(size):
                        timestamp = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
                        rows.append([timestamp, name, chain, symbol, direction, round(net, 4), size])
            except Exception as exc:
                errors.append(f"{name} {symbol}: {type(exc).__name__}")
            time.sleep(0.3)

    is_new = not os.path.exists(LOG)
    with open(LOG, "a", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        if is_new:
            writer.writerow(["time_utc", "cex", "chain", "symbol", "direction", "net_usd"])
        writer.writerows(rows)

    if rows:
        telegram("🧪 PAPER AGENT — محاكاة فقط، لا توجد صفقات حقيقية أو تحويلات\n" + "\n".join(
            f"{row[3]} | {row[2]} | {row[1]} | {row[4]} | رأس المال: ${row[6]:.2f} | صافي تقديري: ${row[5]:.4f}"
            for row in rows
        ))
    print(f"paper-agent opportunities={len(rows)} errors={errors}")
    if errors and not rows:
        print("No confirmed paper opportunities; inspect errors above.")

if __name__ == "__main__":
    main()
