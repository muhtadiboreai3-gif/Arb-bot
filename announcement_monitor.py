"""Read-only official exchange announcement monitors for OKX and Bybit."""
from __future__ import annotations
import re
from typing import Any
import requests
from context_agent import record_announcement

OKX_URL = "https://www.okx.com/api/v5/support/announcements"
BYBIT_URL = "https://api.bybit.com/v5/announcements/index"
HEADERS = {"User-Agent": "arb-alert/5.0", "Accept": "application/json"}
RELEVANT = re.compile(r"listing|delisting|deposit|withdraw|suspension|maintenance|network upgrade|wallet|trading halt|spot trading|hack|exploit|security incident|breach|token unlock|vesting", re.I)
LISTING = re.compile(r"listing|available for spot trading|spot trading", re.I)
DELIST = re.compile(r"delisting|delisted|remove from spot|trading suspension", re.I)
SYMBOL = re.compile(r"\(([A-Z0-9]{2,12})\)")


def classify_announcement(title: str, description: str = "") -> str:
    text = f"{title} {description}"
    if DELIST.search(text):
        return "delisting_or_suspension"
    if LISTING.search(text):
        return "spot_listing_candidate"
    if RELEVANT.search(text):
        return "wallet_or_maintenance"
    return ""


def _rows(exchange: str, payload: Any) -> list[dict]:
    if not isinstance(payload, dict):
        return []
    if exchange == "okx":
        if str(payload.get("code")) != "0":
            return []
        data = payload.get("data") or []
        details = data[0].get("details", []) if data and isinstance(data[0], dict) else []
        return [x for x in details if isinstance(x, dict)]
    if exchange == "bybit":
        if int(payload.get("retCode", -1)) != 0:
            return []
        result = payload.get("result") or {}
        rows = result.get("list", []) if isinstance(result, dict) else []
        return [x for x in rows if isinstance(x, dict)]
    return []


def fetch_official_announcements(state: dict[str, Any], http_get=requests.get) -> tuple[list[str], list[str]]:
    seen = state.get("official_exchange_announcement_seen")
    first_run = not isinstance(seen, list)
    known = {str(x) for x in seen} if isinstance(seen, list) else set()
    observed = set(known)
    alerts: list[str] = []
    listing_symbols: list[str] = []
    sources = (
        ("okx", OKX_URL, {"page": "1"}),
        ("bybit", BYBIT_URL, {"locale": "en-US", "page": 1, "limit": 20}),
    )
    for exchange, url, params in sources:
        try:
            response = http_get(url, params=params, headers=HEADERS, timeout=12)
            response.raise_for_status()
            for row in _rows(exchange, response.json()):
                title = str(row.get("title") or "").strip()
                description = str(row.get("description") or "").strip()
                link = str(row.get("url") or "").strip()
                if exchange == "okx":
                    stamp = str(row.get("pTime") or row.get("businessPTime") or "")
                    category = str(row.get("annType") or "")
                else:
                    stamp = str(row.get("publishTime") or row.get("dateTimestamp") or "")
                    obj = row.get("type") or {}
                    category = str(obj.get("key") or "") if isinstance(obj, dict) else ""
                kind = classify_announcement(title, description + " " + category)
                record_announcement(exchange, title, description + " " + category, stamp, link)
                if not title or not kind:
                    continue
                key = f"{exchange}:{link or title}:{stamp}"
                observed.add(key)
                if kind == "spot_listing_candidate":
                    for symbol in SYMBOL.findall(title + " " + description):
                        if symbol not in {"USDT", "USDC", "BTC", "ETH"} and symbol not in listing_symbols:
                            listing_symbols.append(symbol)
                if not first_run and key not in known:
                    label = {
                        "spot_listing_candidate": "مرشح إعلان إدراج Spot",
                        "delisting_or_suspension": "إعلان شطب أو إيقاف محتمل",
                        "wallet_or_maintenance": "إعلان صيانة أو حالة إيداع/سحب",
                    }[kind]
                    message = f"📢 {label} — {exchange.upper()}\n{title}"
                    if category:
                        message += f"\nالتصنيف الرسمي: {category}"
                    if stamp:
                        message += f"\nوقت النشر: {stamp}"
                    if link:
                        message += f"\n{link}"
                    message += "\n⚠️ راجع نص الإعلان والشبكة والوقت؛ هذا ليس تأكيداً لتوفر الإيداع أو السحب."
                    alerts.append(message)
        except Exception as exc:
            print(f"{exchange.upper()} official announcements unavailable ({type(exc).__name__})")
    state["official_exchange_announcement_seen"] = list(observed)[-600:]
    return alerts, listing_symbols
