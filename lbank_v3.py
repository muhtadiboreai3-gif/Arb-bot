"""LBank Spot V3 public market data; no credentials, trading or transfers."""
from __future__ import annotations

import threading
import time
from typing import Any

import requests


class LBankAPIError(RuntimeError):
    def __init__(self, code: Any):
        super().__init__(f"LBank API error code {code}")
        self.code = code


class LBankV3:
    id = "lbank"
    has = {"fetchTickers": True, "fetchOrderBook": True, "fetchCurrencies": False}

    def __init__(self, session=None):
        self.session = session or requests.Session()
        self.markets = {}
        self.currencies = {}
        self._next = 0.0
        self._lock = threading.Lock()

    def _post(self, path: str, data: dict):
        # The documented limit is 10 requests/second/IP. One shared 5/s limit
        # leaves headroom and never uses multiple IPs to bypass provider limits.
        with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next - now)
            if delay:
                time.sleep(delay)
            self._next = time.monotonic() + 0.2
        response = self.session.post(
            "https://openapi.lbank.com/api/v3/market/" + path,
            json=data,
            headers={"Content-Type": "application/json", "ex-timestamp": str(time.time_ns())},
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or payload.get("code") != 200:
            raise LBankAPIError(payload.get("code") if isinstance(payload, dict) else "invalid_response")
        return payload.get("data") or {}

    def load_markets(self):
        data = self._post("symbols", {"category": "spot"})
        rows = data.get("list") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise LBankAPIError("missing_symbols_list")
        markets = {}
        for row in rows:
            if not isinstance(row, dict) or str(row.get("category", "")).lower() != "spot":
                continue
            base = str(row.get("baseCoin") or "").upper()
            quote = str(row.get("quoteCoin") or "").upper()
            symbol = str(row.get("symbol") or "").lower()
            if not base or not quote or not symbol:
                continue
            pair = f"{base}/{quote}"
            markets[pair] = {"base": base, "quote": quote, "id": symbol, "spot": True,
                             "type": "spot", "active": row.get("status") == "online" and str(row.get("state")) == "1"}
        self.markets = markets
        return markets

    def fetch_tickers(self):
        data = self._post("tickers-full", {"category": "spot"})
        rows = data.get("list") if isinstance(data, dict) else None
        if not isinstance(rows, list):
            raise LBankAPIError("missing_ticker_list")
        by_id = {market["id"]: pair for pair, market in self.markets.items()}
        result = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            pair = by_id.get(str(row.get("s") or "").lower())
            if pair:
                # Missing bid/ask stay missing; no replacement by last trade.
                result[pair] = {"bid": row.get("b"), "ask": row.get("a"),
                                "last": row.get("c"), "quoteVolume": row.get("u"),
                                "baseVolume": row.get("v")}
        return result

    def fetch_order_book(self, pair: str, limit: int = 20):
        market = self.markets.get(pair)
        if not market:
            raise LBankAPIError("unknown_pair")
        data = self._post("depth", {"category": "spot", "symbol": market["id"], "depth": max(1, min(limit, 200))})
        if not isinstance(data, dict):
            raise LBankAPIError("missing_order_book")
        def levels(side):
            rows = data.get(side) or []
            return [[row.get("price"), row.get("quantity")] for row in rows if isinstance(row, dict)]
        return {"bids": levels("bids"), "asks": levels("asks"), "timestamp": data.get("snapshotTime")}
