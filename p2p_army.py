"""Read-only P2P.Army spread observer. Uses derived aggregates only; never redistributes raw ads."""
from __future__ import annotations

import os
import time
from typing import Any

import requests

BASE_URL = "https://p2p.army/v1/api"
TIMEOUT = max(5, min(30, int(os.getenv("P2P_ARMY_TIMEOUT", "15"))))


def _csv(name: str, default: str) -> list[str]:
    return list(dict.fromkeys(x.strip() for x in os.getenv(name, default).split(",") if x.strip()))


def _number(value: Any) -> float:
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else 0.0
    except (TypeError, ValueError):
        return 0.0


def _post(session: requests.Session, endpoint: str, payload: dict, api_key: str) -> dict:
    response = session.post(
        f"{BASE_URL}/{endpoint}",
        json=payload,
        headers={"X-APIKEY": api_key, "Accept": "application/json"},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    body = response.json()
    if not isinstance(body, dict) or int(_number(body.get("status"))) != 1:
        raise ValueError(f"P2P.Army {endpoint} returned an unsuccessful response")
    return body


def _fresh_ads(body: dict, side: str, now: float, max_age: int) -> list[dict]:
    rows = body.get("ads")
    if not isinstance(rows, list):
        return []
    result = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        price = _number(row.get("price"))
        amount = _number(row.get("surplus_amount"))
        stamp = _number(row.get("updated_at"))
        if price <= 0 or amount <= 0 or stamp <= 0 or now - stamp > max_age or stamp > now + 60:
            continue
        result.append({
            "market": str(row.get("market") or "").strip().lower(),
            "side": side,
            "price": price,
            "amount": amount,
            "fiat_capacity": _number(row.get("surplus_fiat")) or price * amount,
            "min_fiat": _number(row.get("min_fiat")),
            "max_fiat": _number(row.get("max_fiat")),
            "updated_at": stamp,
            "merchant": bool(row.get("is_merchant")),
            "orders": int(_number(row.get("user_orders"))),
            "completion_rate": _number(row.get("user_rate")),
        })
    return result


def find_cross_market_spreads(
    sell_ads: list[dict], buy_ads: list[dict], min_spread_pct: float = 0.5
) -> list[dict]:
    """Buy the asset from a SELL ad, then sell it into a BUY ad on another market."""
    opportunities = []
    for entry in sell_ads:
        for exit_ in buy_ads:
            if not entry.get("market") or entry.get("market") == exit_.get("market"):
                continue
            buy_price, sell_price = _number(entry.get("price")), _number(exit_.get("price"))
            if buy_price <= 0 or sell_price <= buy_price:
                continue
            spread = (sell_price / buy_price - 1.0) * 100.0
            if spread < min_spread_pct:
                continue
            capacity = min(
                _number(entry.get("fiat_capacity")),
                _number(exit_.get("fiat_capacity")),
            )
            # A zero/missing cap remains unknown; do not invent executable size.
            opportunities.append({
                "asset": str(entry.get("asset") or exit_.get("asset") or "USDT"),
                "fiat": str(entry.get("fiat") or exit_.get("fiat") or ""),
                "buy_market": entry["market"],
                "sell_market": exit_["market"],
                "buy_price": buy_price,
                "sell_price": sell_price,
                "gross_spread_pct": spread,
                "matched_fiat_capacity": capacity,
                "observed_at": min(_number(entry.get("updated_at")), _number(exit_.get("updated_at"))),
            })
    opportunities.sort(key=lambda x: (x["gross_spread_pct"], x["matched_fiat_capacity"]), reverse=True)
    # Keep one best route per asset/fiat/venue pair.
    seen = set()
    unique = []
    for item in opportunities:
        key = (item["asset"], item["fiat"], item["buy_market"], item["sell_market"])
        if key not in seen:
            seen.add(key)
            unique.append(item)
    return unique[:20]


def scan_p2p_army(session: requests.Session | None = None) -> tuple[list[dict], dict]:
    """Fetch configured P2P books. No API key means a clean no-op."""
    api_key = os.getenv("P2P_ARMY_API_KEY", "").strip()
    if not api_key:
        return [], {"enabled": False, "reason": "P2P_ARMY_API_KEY_missing", "books": 0}
    markets = [x.lower() for x in _csv("P2P_ARMY_MARKETS", "binance,bybit,okx,bitget,bingx,kucoin,mexc,huobi")]
    fiats = [x.upper() for x in _csv("P2P_ARMY_FIATS", "EGP")]
    assets = [x.upper() for x in _csv("P2P_ARMY_ASSETS", "USDT")]
    limit = max(1, min(50, int(os.getenv("P2P_ARMY_AD_LIMIT", "20"))))
    max_age = max(30, min(900, int(os.getenv("P2P_ARMY_MAX_AGE_SECONDS", "180"))))
    minimum = max(0.0, _number(os.getenv("P2P_ARMY_MIN_GROSS_SPREAD_PCT", "0.5")))
    client = session or requests.Session()
    now = time.time()
    sell_ads, buy_ads = [], []
    errors = 0
    for market in markets:
        for fiat in fiats:
            for asset in assets:
                for side, target in (("SELL", sell_ads), ("BUY", buy_ads)):
                    try:
                        body = _post(client, "get_p2p_order_book", {
                            "market": market, "fiat": fiat, "asset": asset,
                            "side": side, "limit": limit,
                        }, api_key)
                        rows = _fresh_ads(body, side, now, max_age)
                        for row in rows:
                            row["asset"], row["fiat"] = asset, fiat
                            target.append(row)
                    except Exception as exc:
                        errors += 1
                        print(f"P2P.Army {market}/{asset}/{fiat}/{side} unavailable: {type(exc).__name__}")
    found = find_cross_market_spreads(sell_ads, buy_ads, minimum)
    return found, {
        "enabled": True, "markets": len(markets), "fiats": len(fiats),
        "assets": len(assets), "books": len(markets) * len(fiats) * len(assets) * 2,
        "sell_ads": len(sell_ads), "buy_ads": len(buy_ads),
        "errors": errors, "opportunities": len(found),
    }


def format_p2p_alert(item: dict) -> str:
    capacity = _number(item.get("matched_fiat_capacity"))
    capacity_line = f"السعة الإعلانية المشتركة الظاهرة: {capacity:,.2f} {item.get('fiat')}" if capacity > 0 else "السعة الإعلانية المشتركة: غير معروفة"
    return "\n".join([
        "🟦 مراقبة P2P — إشارة فرق أسعار (PAPER فقط)",
        f"الأصل: {item.get('asset')} | العملة المحلية: {item.get('fiat')}",
        f"شراء من إعلان بيع على: {item.get('buy_market')}",
        f"بيع إلى إعلان شراء على: {item.get('sell_market')}",
        f"سعر الشراء: {item.get('buy_price')} | سعر البيع: {item.get('sell_price')}",
        f"الفارق الإجمالي قبل الرسوم: +{_number(item.get('gross_spread_pct')):.2f}%",
        capacity_line,
        "المصدر: P2P.Army — بيانات مجمعة مشتقة؛ لا تُعاد مشاركة تفاصيل الإعلانات الخام.",
        "⚠️ ليست فرصة Spot CEX/DEX مؤكدة: لا تشمل رسوم الدفع/التحويل أو حدود الحساب أو مخاطر الطرف المقابل أو زمن التسوية. لا أوامر ولا تحويلات.",
        "https://p2p.army",
    ])
