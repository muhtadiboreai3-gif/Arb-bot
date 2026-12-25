"""BingX spot listing watcher — public data only, PAPER/read-only."""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import ccxt
import requests

STATE = Path("bingx_listings_state.json")
API = "https://open-api.bingx.com"
DEX = "https://api.dexscreener.com"
CHAINS = ("bsc", "base", "polygon", "arbitrum", "ethereum", "solana")
CHAIN_NAMES = {"bsc": "BSC", "base": "Base", "polygon": "Polygon", "arbitrum": "Arbitrum", "ethereum": "Ethereum", "solana": "Solana"}
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "Arb-bot-PAPER-listing-watcher/1.0"})
SYMBOL_RE = re.compile(r"\(([A-Z0-9]{2,15})\)|\b([A-Z0-9]{2,15})\s*/\s*USDT\b", re.I)
ADDRESS_RE = re.compile(r"0x[a-fA-F0-9]{40}|\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
DATE_RE = re.compile(r"\b(?:20\d{2}[-/]\d{1,2}[-/]\d{1,2}|\d{1,2}[-/]\d{1,2}[-/]\d{2,4})\s+(?:at\s+)?\d{1,2}:\d{2}(?:\s*(?:UTC|GMT|[AP]M))?\b", re.I)


class TextOnly(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def text(self) -> str:
        return " ".join(self.parts)


def clean_text(value: Any) -> str:
    parser = TextOnly()
    try:
        parser.feed(str(value or ""))
        return re.sub(r"\s+", " ", html.unescape(parser.text())).strip()
    except Exception:
        return re.sub(r"\s+", " ", str(value or "")).strip()


def get_json(url: str, params: dict | None = None) -> Any:
    response = SESSION.get(url, params=params, timeout=20)
    response.raise_for_status()
    payload = response.json()
    if isinstance(payload, dict) and payload.get("code") not in (None, 0, "0"):
        raise RuntimeError(f"API error {payload.get('code')}")
    return payload


def stable_id(item: dict) -> str:
    raw = "|".join(str(item.get(k) or "") for k in ("title", "url", "releaseTime"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def list_announcements() -> list[dict]:
    found: list[dict] = []
    # Official BingX public endpoint; no API key or signature.
    for content_type in ("SpotListing", "InnovationListing"):
        try:
            payload = get_json(API + "/openApi/content/v1/announcement",
                               {"contentType": content_type, "language": "en-us", "page": 1, "pageSize": 10})
            data = payload.get("data") if isinstance(payload, dict) else None
            rows = data.get("list", []) if isinstance(data, dict) else data
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, dict):
                    continue
                title, body = clean_text(row.get("title")), clean_text(row.get("content"))
                found.append({"id": stable_id(row), "title": title[:220], "content": body[:1600],
                              "url": str(row.get("url") or ""), "releaseTime": str(row.get("releaseTime") or ""),
                              "type": str(row.get("type") or content_type)})
        except Exception as exc:
            print(f"announcement source {content_type} unavailable: {type(exc).__name__}")
    return list({item["id"]: item for item in found}.values())


def extract_symbol(item: dict) -> str | None:
    text_value = (clean_text(item.get("title")) + " " + clean_text(item.get("content"))).upper()
    for first, second in SYMBOL_RE.findall(text_value):
        symbol = (first or second).upper()
        if symbol not in {"BINGX", "USDT", "USDC", "BTC", "ETH", "USD"}:
            return symbol
    match = re.search(r"\b(?:LIST|LISTING)\s+([A-Z0-9]{2,15})\s*(?:\(|/|ON\b)", text_value)
    return match.group(1) if match else None


def extract_contract(item: dict) -> str | None:
    return (ADDRESS_RE.search(clean_text(item.get("content"))) or [None])[0]


def extract_listing_time(item: dict) -> str:
    text_value = clean_text(item.get("content")) + " " + clean_text(item.get("title"))
    match = DATE_RE.search(text_value)
    return match.group(0) if match else (str(item.get("releaseTime") or "غير مذكور"))


def current_bingx_spot_markets() -> dict[str, dict]:
    exchange = ccxt.bingx({"enableRateLimit": True, "timeout": 25000})
    markets = exchange.load_markets()
    result: dict[str, dict] = {}
    for symbol, market in markets.items():
        if not isinstance(market, dict) or market.get("spot") is not True:
            continue
        if market.get("quote") != "USDT" or market.get("active") is False:
            continue
        market_id = str(market.get("id") or symbol)
        result[market_id] = {"symbol": symbol, "base": str(market.get("base") or ""), "id": market_id}
    return result


def dex_pairs_for_symbol(symbol: str, contract: str | None) -> list[dict]:
    if not symbol:
        return []
    try:
        payload = get_json(DEX + "/latest/dex/search", {"q": symbol})
    except Exception as exc:
        print(f"DexScreener search failed for {symbol}: {type(exc).__name__}")
        return []
    pairs = payload.get("pairs", []) if isinstance(payload, dict) else []
    if not isinstance(pairs, list):
        return []
    matched: list[dict] = []
    for pair in pairs:
        if not isinstance(pair, dict):
            continue
        chain = str(pair.get("chainId") or "").lower()
        if chain not in CHAINS:
            continue
        base, quote = pair.get("baseToken") or {}, pair.get("quoteToken") or {}
        base_symbol = str(base.get("symbol") or "").upper()
        base_address, quote_address = str(base.get("address") or ""), str(quote.get("address") or "")
        if contract:
            if base_address.lower() != contract.lower() and quote_address.lower() != contract.lower():
                continue
        elif base_symbol != symbol.upper():
            continue
        try:
            liquidity = float((pair.get("liquidity") or {}).get("usd") or 0)
        except (TypeError, ValueError):
            liquidity = 0.0
        try:
            volume24 = float((pair.get("volume") or {}).get("h24") or 0)
        except (TypeError, ValueError):
            volume24 = 0.0
        matched_address = base_address if (not contract or base_address.lower() == contract.lower()) else quote_address
        matched_price = pair.get("priceUsd")
        if contract and quote_address.lower() == contract.lower():
            try:
                native_price = float(pair.get("priceNative") or 0)
                matched_price = (float(pair.get("priceUsd") or 0) / native_price) if native_price > 0 else None
            except (TypeError, ValueError):
                matched_price = None
        matched.append({"dex": str(pair.get("dexId") or "DEX"), "chain": chain,
                        "chain_name": CHAIN_NAMES[chain], "price": str(matched_price or "غير متاح"),
                        "liquidity": liquidity, "volume24": volume24,
                        "address": matched_address, "url": str(pair.get("url") or "")})
    matched.sort(key=lambda p: (p["dex"].lower() not in {"pancakeswap", "pancake"}, -p["liquidity"]))
    return matched[:8]


def fmt_usd(value: float) -> str:
    return f"${value:,.2f}"


def format_alert(title: str, symbol: str | None, contract: str | None, listing_time: str,
                 source_url: str, pairs: list[dict], market: str = "") -> str:
    lines = ["🆕 إدراج BingX جديد — PAPER / قراءة فقط", f"الإعلان: {title[:220]}"]
    if symbol:
        lines.append(f"الرمز: {symbol}")
    if market:
        lines.append(f"سوق BingX الفوري: {market}")
    lines.append(f"موعد التداول المعلن/وقت النشر: {listing_time}")
    if contract:
        lines.append(f"العقد المذكور بالإعلان: {contract}")
    else:
        lines.append("⚠️ لا يوجد عقد رسمي واضح بالإعلان؛ البحث بالرمز فقط وقد تظهر عملات مقلدة بالاسم نفسه. لا تعتمد أي نتيجة قبل مطابقة العقد رسميًا.")
    if pairs:
        lines.append(f"مجمعات DEX المطابقة: {len(pairs)} — PancakeSwap له أولوية العرض")
        for pair in pairs:
            lines.append(f"• {pair['dex']} | {pair['chain_name']} | السعر: {pair['price']} USD | السيولة: {fmt_usd(pair['liquidity'])} | حجم 24س: {fmt_usd(pair['volume24'])}")
            if pair["address"]:
                lines.append(f"  العقد: {pair['address']}")
            if pair["url"]:
                lines.append(f"  المجمع: {pair['url']}")
    else:
        lines.append("لم يُعثر على مجمع مطابق حاليًا في الشبكات المدعومة.")
    if source_url:
        lines.append(f"مصدر BingX: {source_url}")
    lines.append("بيانات اكتشاف فقط وليست تأكيدًا لإمكانية التداول. لا أوامر ولا توقيع ولا تحويلات.")
    return "\n".join(lines)


def telegram(message: str) -> bool:
    token, chat = os.getenv("TELEGRAM_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat:
        print("Telegram credentials missing; message not sent.")
        return False
    response = SESSION.post(f"https://api.telegram.org/bot{token}/sendMessage",
                            data={"chat_id": chat, "text": message[:3900], "disable_web_page_preview": True},
                            timeout=20)
    response.raise_for_status()
    if response.json().get("ok") is not True:
        raise RuntimeError("Telegram rejected listing alert")
    return True


def load_state() -> dict:
    if not STATE.exists():
        return {}
    try:
        value = json.loads(STATE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(state: dict) -> None:
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(STATE)


def main() -> None:
    if os.getenv("PAUSED", "").strip() == "1":
        print("new listings watcher paused by PAUSED=1")
        return
    old = load_state()
    markets = current_bingx_spot_markets()
    announcements = list_announcements()
    old_markets, old_announcements = set(old.get("markets", [])), set(old.get("announcements", []))
    first_run = not bool(old)
    new_markets = [] if first_run else sorted(set(markets) - old_markets)
    new_announcements = [] if first_run else [a for a in announcements if a["id"] not in old_announcements]

    for market_id in new_markets:
        market = markets[market_id]
        symbol = market["base"].upper()
        pairs = dex_pairs_for_symbol(symbol, None)
        telegram(format_alert(f"تم رصد سوق فوري جديد على BingX: {market['symbol']}", symbol, None,
                              datetime.now(timezone.utc).isoformat(timespec="seconds"),
                              "https://bingx.com/en/spot", pairs, market=market["symbol"]))
        time.sleep(0.3)

    for item in new_announcements:
        symbol, contract = extract_symbol(item), extract_contract(item)
        pairs = dex_pairs_for_symbol(symbol, contract) if symbol else []
        telegram(format_alert(item["title"], symbol, contract, extract_listing_time(item),
                              item["url"], pairs))
        time.sleep(0.3)

    save_state({"updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "markets": sorted(set(markets) | old_markets),
                "announcements": sorted({a["id"] for a in announcements} | old_announcements)})
    print(f"first_run={first_run} spot_usdt_markets={len(markets)} new_markets={len(new_markets)} new_announcements={len(new_announcements)}")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"watcher failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        raise
