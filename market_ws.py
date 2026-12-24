"""Public WebSocket top-of-book cache for Binance, OKX and Bybit.

This feed is market-data-only. It does not authenticate, trade, sign, or transfer.
It is an independent cache/diagnostic component; the deterministic scanner must
not treat a missing or stale websocket quote as a valid executable price.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

import websocket

CACHE_PATH = Path(os.getenv("ARB_WS_CACHE_PATH", "state/ws_top_of_book.json"))
MAX_SYMBOLS = max(1, min(100, int(os.getenv("WS_MAX_SYMBOLS", "40"))))
STALE_AFTER = max(2, int(os.getenv("WS_STALE_AFTER_SECONDS", "8")))
_LOCK = threading.Lock()
_BOOKS: dict[str, dict[str, Any]] = {}
_BYBIT_DEPTH: dict[str, dict[str, dict[float, float]]] = {}
_DISK_CACHE: dict[str, dict[str, Any]] = {}
_DISK_MTIME = 0.0


def _symbols() -> list[str]:
    raw = os.getenv("WS_SYMBOLS", "BTC/USDT,ETH/USDT,BNB/USDT")
    symbols_file = os.getenv("ARB_WS_SYMBOLS_FILE", "state/ws_symbols.txt")
    try:
        file_values = Path(symbols_file).read_text(encoding="utf-8").splitlines()
        if file_values:
            raw = ",".join(file_values)
    except OSError:
        pass
    values = []
    for item in raw.replace("\\n", ",").split(","):
        symbol = item.strip().upper().replace("-", "/").replace("_", "/")
        if "/" in symbol and symbol not in values:
            values.append(symbol)
    return values[:MAX_SYMBOLS]


def _save(exchange: str, symbol: str, bid: Any, ask: Any) -> None:
    try:
        b, a = float(bid), float(ask)
        if b <= 0 or a <= 0 or b > a:
            return
    except (TypeError, ValueError):
        return
    key = f"{exchange}:{symbol}"
    with _LOCK:
        _BOOKS[key] = {"exchange": exchange, "symbol": symbol, "bid": b,
                       "ask": a, "ts": time.time()}
        snapshot = dict(_BOOKS)
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_PATH.with_name(CACHE_PATH.name + f".{exchange}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(snapshot, separators=(",", ":")), encoding="utf-8")
        tmp.replace(CACHE_PATH)


def get_cached_book(exchange: str, symbol: str, max_age: int | None = None) -> dict[str, Any] | None:
    """Return a fresh local quote, otherwise None; never silently fall back."""
    age_limit = STALE_AFTER if max_age is None else max(1, int(max_age))
    key = f"{exchange.lower()}:{symbol.upper()}"
    with _LOCK:
        row = _BOOKS.get(key)
        if not row or time.time() - float(row["ts"]) > age_limit:
            return None
        return dict(row)


def _save_depth(exchange: str, symbol: str, bids: list, asks: list) -> None:
    def normalize(levels):
        out = []
        for level in levels or []:
            try:
                price, qty = float(level[0]), float(level[1])
                if price > 0 and qty > 0:
                    out.append([price, qty])
            except (TypeError, ValueError, IndexError):
                continue
        return out
    bid_rows, ask_rows = normalize(bids), normalize(asks)
    bid_rows.sort(key=lambda x: x[0], reverse=True)
    ask_rows.sort(key=lambda x: x[0])
    if not bid_rows or not ask_rows or bid_rows[0][0] > ask_rows[0][0]:
        return
    key = f"{exchange}:{symbol}"
    with _LOCK:
        _BOOKS[key] = {"exchange": exchange, "symbol": symbol,
                       "bid": bid_rows[0][0], "ask": ask_rows[0][0],
                       "bids": bid_rows, "asks": ask_rows, "ts": time.time()}
        snapshot = dict(_BOOKS)
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CACHE_PATH.with_name(CACHE_PATH.name + f".{exchange}.{threading.get_ident()}.tmp")
        tmp.write_text(json.dumps(snapshot, separators=(",", ":")), encoding="utf-8")
        tmp.replace(CACHE_PATH)


def get_cached_depth(exchange: str, symbol: str, max_age: int | None = None) -> dict[str, Any] | None:
    """Read a fresh depth snapshot written by the separate WebSocket service."""
    global _DISK_MTIME, _DISK_CACHE
    age_limit = STALE_AFTER if max_age is None else max(1, int(max_age))
    try:
        mtime = CACHE_PATH.stat().st_mtime
        if mtime != _DISK_MTIME:
            data = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                _DISK_CACHE = data
                _DISK_MTIME = mtime
        key = f"{exchange.lower()}:{symbol.upper()}"
        row = _DISK_CACHE.get(key)
        if not isinstance(row, dict) or time.time() - float(row.get("ts", 0)) > age_limit:
            return None
        if not row.get("bids") or not row.get("asks"):
            return None
        return dict(row)
    except (OSError, ValueError, TypeError):
        return None


def vwap_quote(levels: list, quote_amount: float) -> float | None:
    """VWAP for spending/receiving a fixed quote-currency amount."""
    remaining, base_filled = float(quote_amount), 0.0
    if remaining <= 0:
        return None
    for price, quantity in levels or []:
        take = min(remaining, float(price) * float(quantity))
        if price <= 0 or quantity <= 0 or take <= 0:
            continue
        base_filled += take / float(price)
        remaining -= take
        if remaining <= max(1e-8, quote_amount * 1e-8):
            break
    return quote_amount / base_filled if base_filled > 0 and remaining <= max(1e-8, quote_amount * 1e-8) else None


def vwap_base(levels: list, base_amount: float) -> float | None:
    """VWAP for selling an exact base-asset quantity."""
    remaining, proceeds = float(base_amount), 0.0
    if remaining <= 0:
        return None
    for price, quantity in levels or []:
        take = min(remaining, float(quantity))
        if price > 0 and take > 0:
            proceeds += take * float(price)
            remaining -= take
        if remaining <= max(1e-12, base_amount * 1e-8):
            break
    return proceeds / base_amount if proceeds > 0 and remaining <= max(1e-12, base_amount * 1e-8) else None


def _binance(symbols: list[str]) -> None:
    streams = "/".join(s.replace("/", "").lower() + "@depth20@100ms" for s in symbols)
    url = "wss://stream.binance.com:9443/stream?streams=" + streams

    def on_message(_ws, message):
        body = json.loads(message).get("data", {})
        market = str(body.get("s", ""))
        if market.endswith("USDT"):
            symbol = market[:-4] + "/USDT"
            _save_depth("binance", symbol, body.get("bids", []), body.get("asks", []))

    websocket.WebSocketApp(url, on_message=on_message).run_forever(ping_interval=20, ping_timeout=10)


def _okx(symbols: list[str]) -> None:
    args = [{"channel": "books5", "instId": s.replace("/", "-")} for s in symbols]
    def on_open(ws):
        ws.send(json.dumps({"op": "subscribe", "args": args}))
    def on_message(_ws, message):
        body = json.loads(message)
        arg = body.get("arg", {})
        rows = body.get("data", [])
        if not rows:
            return
        levels = rows[0]
        symbol = str(arg.get("instId", "")).replace("-", "/")
        bids, asks = levels.get("bids", []), levels.get("asks", [])
        if bids and asks:
            _save_depth("okx", symbol, bids, asks)
    websocket.WebSocketApp("wss://ws.okx.com:8443/ws/v5/public",
                           on_open=on_open, on_message=on_message).run_forever(
                               ping_interval=20, ping_timeout=10)


def _bybit(symbols: list[str]) -> None:
    args = ["orderbook.50." + s.replace("/", "") for s in symbols]
    def on_open(ws):
        ws.send(json.dumps({"op": "subscribe", "args": args}))
    def on_message(_ws, message):
        body = json.loads(message)
        data = body.get("data", {})
        topic = str(body.get("topic", ""))
        symbol = topic.rsplit(".", 1)[-1]
        if not symbol:
            return
        market_symbol = symbol[:-4] + "/USDT" if symbol.endswith("USDT") else symbol
        key = f"bybit:{market_symbol}"
        book_type = body.get("type")
        with _LOCK:
            if book_type == "snapshot":
                _BYBIT_DEPTH[key] = {"bids": {}, "asks": {}}
            elif key not in _BYBIT_DEPTH:
                return
            book = _BYBIT_DEPTH[key]
            for side, target in (("b", book["bids"]), ("a", book["asks"])):
                for level in data.get(side, []):
                    try:
                        price, qty = float(level[0]), float(level[1])
                    except (TypeError, ValueError, IndexError):
                        continue
                    if qty <= 0:
                        target.pop(price, None)
                    elif price > 0:
                        target[price] = qty
            bids = [[p, q] for p, q in sorted(book["bids"].items(), reverse=True)[:50]]
            asks = [[p, q] for p, q in sorted(book["asks"].items())[:50]]
        if bids and asks:
            _save_depth("bybit", market_symbol, bids, asks)
    websocket.WebSocketApp("wss://stream.bybit.com/v5/public/spot",
                           on_open=on_open, on_message=on_message).run_forever(
                               ping_interval=20, ping_timeout=10)


def _worker(name: str, connect, symbols: list[str]) -> None:
    delay = 1
    while True:
        try:
            connect(symbols)
            delay = 1
        except Exception as exc:
            print(f"ws_{name}_error: {type(exc).__name__}", flush=True)
        time.sleep(delay)
        delay = min(30, delay * 2)


def main() -> None:
    symbols_file = Path(os.getenv("ARB_WS_SYMBOLS_FILE", "state/ws_symbols.txt"))
    # Give the scanner sidecar time to publish its first ranked market watchlist.
    deadline = time.time() + 180
    while not symbols_file.exists() and time.time() < deadline:
        time.sleep(5)
    symbols = _symbols()
    if not symbols:
        raise SystemExit("Set WS_SYMBOLS or let the scanner publish state/ws_symbols.txt")
    for name, connector in (("binance", _binance), ("okx", _okx), ("bybit", _bybit)):
        threading.Thread(target=_worker, args=(name, connector, symbols),
                         name=f"ws-{name}", daemon=True).start()
    print(f"WebSocket top-of-book streams started for {len(symbols)} symbols", flush=True)
    while True:
        time.sleep(60)


if __name__ == "__main__":
    main()
