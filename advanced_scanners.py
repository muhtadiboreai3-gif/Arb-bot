"""Read-only advanced market discovery helpers.

Ticker-only routes are leads, never executable opportunities. They must be
confirmed with order-book depth, venue fees, balances and transfer constraints
before any notification or trading decision.
"""
from __future__ import annotations

from itertools import combinations
from typing import Any


def _number(value: Any) -> float:
    try:
        result = float(value)
        return result if result > 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _pair_parts(pair: str) -> tuple[str, str]:
    parts = str(pair or "").upper().split("/")
    if len(parts) != 2:
        return "", ""
    base, quote = parts
    # CCXT derivative symbols are not valid spot triangle legs.
    if ":" in quote or not base or not quote:
        return "", ""
    return base, quote


def triangular_ticker_leads(
    books: dict[str, dict[str, tuple]],
    quote_currencies: set[str] | None = None,
    fee_pct_by_exchange: dict[str, float] | None = None,
    minimum_net_pct: float = 0.0,
    limit: int = 100,
) -> list[dict]:
    """Find same-exchange three-market cycles using conservative bid/ask prices.

    The function deliberately returns *ticker leads* only. It does not claim
    depth, execution, transfer, or net profitability at a chosen trade size.
    """
    quotes = {str(item).upper() for item in (quote_currencies or {"USDT"})}
    fees = {str(k).lower(): max(0.0, float(v)) / 100.0
            for k, v in (fee_pct_by_exchange or {}).items()}
    leads: list[dict] = []
    for exchange_id, markets in books.items():
        fee = fees.get(str(exchange_id).lower(), 0.001)
        parsed = []
        for _symbol, row in (markets or {}).items():
            if not isinstance(row, (tuple, list)) or len(row) < 5:
                continue
            bid, ask, pair = _number(row[0]), _number(row[1]), str(row[4])
            base, quote = _pair_parts(pair)
            if base and quote and bid > 0 and ask >= bid:
                parsed.append((base, quote, bid, ask, pair))
        by_pair = {(base, quote): (bid, ask, pair)
                   for base, quote, bid, ask, pair in parsed}
        assets = sorted({asset for base, quote, *_ in parsed for asset in (base, quote)})
        for start_quote in sorted(quotes):
            for asset_a, asset_b in combinations(
                [asset for asset in assets if asset != start_quote], 2
            ):
                for first, second in ((asset_a, asset_b), (asset_b, asset_a)):
                    leg1 = by_pair.get((first, start_quote))
                    leg2_direct = by_pair.get((second, first))
                    leg2_inverse = by_pair.get((first, second))
                    leg3_direct = by_pair.get((second, start_quote))
                    leg3_inverse = by_pair.get((start_quote, second))
                    if not leg1 or not (leg2_direct or leg2_inverse) or not (leg3_direct or leg3_inverse):
                        continue
                    # Start with one unit of quote currency.
                    amount_a = (1.0 / leg1[1]) * (1.0 - fee)
                    if leg2_direct:
                        amount_b = (amount_a / leg2_direct[1]) * (1.0 - fee)
                        leg2_pair = leg2_direct[2]
                    else:
                        amount_b = amount_a * leg2_inverse[0] * (1.0 - fee)
                        leg2_pair = leg2_inverse[2]
                    if leg3_direct:
                        final_quote = amount_b * leg3_direct[0] * (1.0 - fee)
                        leg3_pair = leg3_direct[2]
                    else:
                        final_quote = (amount_b / leg3_inverse[1]) * (1.0 - fee)
                        leg3_pair = leg3_inverse[2]
                    net_pct = (final_quote - 1.0) * 100.0
                    if net_pct < float(minimum_net_pct):
                        continue
                    leads.append({
                        "exchange": exchange_id,
                        "start_quote": start_quote,
                        "route": [f"{first}/{start_quote}", leg2_pair, leg3_pair],
                        "net_pct_ticker_estimate": net_pct,
                        "classification": "ticker_lead_unconfirmed",
                    })
    leads.sort(key=lambda item: item["net_pct_ticker_estimate"], reverse=True)
    # De-duplicate equivalent paths caused by repeated symbols/market aliases.
    unique = []
    seen = set()
    for row in leads:
        key = (row["exchange"], tuple(row["route"]))
        if key in seen:
            continue
        seen.add(key)
        unique.append(row)
        if len(unique) >= max(1, int(limit)):
            break
    return unique
