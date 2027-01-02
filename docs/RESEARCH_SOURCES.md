# Arbitrage research sources and integration map

This file records public research references used to improve Arb-bot. It is not an endorsement of any service and does not imply that a third-party signal is executable or profitable.

## Runtime rules

- Spot markets only. No futures, perpetuals, funding-rate trades, P2P fiat trades, order placement, wallet signing, or transfers.
- PAPER/read-only only. Public market data and unsigned quote endpoints only.
- Test capital: 10 USDT. Minimum estimated net return: 1% after modeled costs.
- A candidate is not "confirmed" until both sides have sufficient executable order-book/route depth, exact asset identity is matched, fees and gas are deducted, and the quote is refreshed.
- Unknown deposit/withdrawal status remains unknown; it must never be represented as open.
- Do not use private competitor databases, scrape behind logins, bypass rate limits, or copy proprietary code/data.

## Public market-data and quote APIs

| Source | Public documentation | Use in Arb-bot | Status / caveat |
|---|---|---|---|
| CCXT | https://docs.ccxt.com/docs/exchange-markets | Spot markets, tickers, order books, exchange metadata | Existing core dependency; each exchange is independently health-checked |
| CoinGecko | https://docs.coingecko.com/ | Coin identity, exchange tickers, contract metadata | Existing discovery source; API key/rate limits may apply |
| GeckoTerminal | https://api.geckoterminal.com/api/v2 | New pools, pool liquidity, DEX prices and history | Public API is rate-limited and cached; discovery only, not an execution quote |
| Birdeye | https://docs.birdeye.so/ | Solana token/pool discovery and market data | Optional API key; no dependency until configured |
| Jupiter | https://dev.jup.ag/docs | Solana swap quotes | Quote-only; validate mint, raw amounts, price impact and fees |
| KyberSwap | https://docs.kyberswap.com/ | EVM DEX route quotes | Existing route source; use exact token addresses and amounts |
| OpenOcean | https://docs.openocean.finance/ | Independent multi-chain route quote comparison | Quote endpoint only; no swap/transaction/signing endpoints |
| 1inch | https://business.1inch.com/portal/documentation/apis/swap/classic-swap/methods/v6.1/1/quote/method/get | Implemented optional unsigned `/quote` comparison via `ONEINCH_API_KEY`; exact token and amount validation | Never call `/swap`; API key and plan/rate limits apply |
| 0x | https://docs.0x.org/docs/introduction/quickstart/swap-tokens-with-0x-swap-api | Implemented optional indicative `/price` comparison via `ZEROX_API_KEY`; exact token and amount validation | `/price` is indicative, not a guaranteed fill; never call `/quote` or submit payloads |
| Odos | https://www.teapawt.net/odosprotocol | Retired; API and company-operated services shut down July 30, 2026; no runtime adapter | Explicitly excluded from active scanner; do not rely on the old V2/V3 endpoints |
| ParaSwap / Velora | https://www.velora.xyz/docs/api-reference/market/prices | Implemented optional `/prices` route quote | Quote-only; `VELORA_ENABLED=1`; never call transaction/build endpoints |
| GoPlus | https://docs.gopluslabs.io/ | Token security signals | Risk signal only; not proof of safety |
| Honeypot.is | https://docs.honeypot.is/ | Buy/sell simulation and honeypot checks | Chain/token coverage varies |
| TokenSniffer | https://tokensniffer.com/ | Contract risk research | API access may require a plan/key |

## Scanner products reviewed (research references, not API dependencies)

- P2P Army: https://p2p.army/en/cc/arb_signals — exchange filtering, order-book volume, profit filters, transfer and fee context. P2P fiat signals are excluded from this Spot scanner.
- SpreadScan: https://spreadscan.com/ — CEX-CEX, CEX-DEX, triangular and P2P calculators; includes signal-history concepts. Its public example may be illustrative.
- Moonhunter: https://moonhunter.io/ — CEX-CEX depth, fees, transfer status and executable-size workflow.
- DexCexRadar: https://dexcexradar.com/arbitrage/ — CEX/DEX discovery reference; verify live availability and API access independently.
- VoltArb: https://voltarb.com/ — spread/route research reference; treat displayed examples as estimates unless independently verified.
- ArbitrageScanner: https://arbitragescanner.io/ — commercial signal service; no private feed assumed or scraped.
- Genesis Arbitrage: https://genesisarbitrage.com/en/api/docs — research reference; no API assumed without official credentials/docs.
- Crypto Spread: https://crypto-spread.com/en/ — comparison/reference source.
- Hummingbot: https://hummingbot.org/ and https://skills.hummingbot.org/skill/find-arbitrage-opps — open-source connector and cross-venue price-comparison methodology. Do not import its execution capabilities into this PAPER-only project.
- BJF Crypto Arbitrage Scanner and CexDexSpreadScanner Telegram: community/reference projects only; verify repository ownership, maintenance, licensing and public API before integration.

## Video and real-world case-study references

- ArbitrageScanner channel: https://www.youtube.com/@ArbitrageScanner
- Scanner setup/review video: https://www.youtube.com/watch?v=jXRlasU3OPI
- Channel includes case-study titles such as "Spot and Futures Arbitrage: +$990 Net on EVAA (Real Trade)" and other client-result claims. These are publisher claims, not independently audited fills; futures examples are out of scope for Arb-bot.
- Research paper / case study: search for Kaiko's CEX-DEX arbitrage research and independently validate methodology, sample window, fees, gas and execution assumptions before using any reported return.

## Open-source projects to inspect (do not copy code without license review)

- https://github.com/KVasquesMoviaUTN/cex-dex-arbitrage-challenge
- https://github.com/ericeric0101/DexCex_bot
- https://github.com/LinUxTo5re/all_in_one_code_4_all_exchanges-cex-dex
- https://github.com/arbincept/bsc-arbitrage-scanner
- https://github.com/almienava/crypto-arbitrage-scanner
- https://github.com/BitMorphX/crypto_arbitrage_tracker_alert

## Required validation pipeline

1. Discover a symbol/contract from independent sources.
2. Match the exact asset identity and chain; symbol-only matches are never enough.
3. Confirm both venues are active Spot markets.
4. Fetch fresh CEX order books and DEX aggregator quotes for the same notional.
5. Walk order-book levels and account for partial fills, taker fees, DEX fees, gas, slippage and transfer/rebalance costs.
6. For transfer arbitrage, confirm the same network is enabled for deposits and withdrawals on both venues. If unknown, mark the route unconfirmed.
7. For pre-funded arbitrage, record that inventory must already exist on both venues and include rebalancing cost in the economic result.
8. Re-quote after a short delay and record whether the opportunity survived.
9. Report estimated net percentage and net USD separately, plus data age, quote sources and rejection reasons.

## Video and research case studies

- Kaiko CEX-DEX case study: https://www.kaiko.com/resources/developing-and-backtesting-dex-cex-crypto-arbitrage-trading-strategies — reports a historical backtest of 19 trades over 28 days and an 8.5% return on $200,000 deployed. The authors warn about competition, slippage, gas and execution assumptions; this is not a forecast or proof of current profitability.
- VoltArb product walkthrough: https://www.youtube.com/watch?v=YGtm5-3Jwc8 — publisher demonstration includes futures material; only Spot order-book/depth/fee/transfer-check methodology is relevant here.
- ArbitrageScanner walkthrough: https://www.youtube.com/watch?v=jXRlasU3OPI — product tutorial and publisher-reported client cases; not independent verification of returns.

## Current repository integration notes

The repository already contains CoinCarp discovery, optional Genesis discovery, Birdeye trending-token discovery, GoPlus/Honeypot/TokenSniffer security checks, KyberSwap and Jupiter quote paths, optional OpenOcean quote comparison, and optional 1inch `/quote`, 0x `/price`, and Velora `/prices` read-only comparisons. Odos is excluded because its services shut down July 30, 2026. These enrich discovery and cross-checking; they do not bypass exact-contract, Spot-market, depth, cost and risk checks. Verify provider plans and response schemas against current official documentation before enabling new endpoints.

## Not implemented merely by being listed here

A website or video does not automatically provide an API. Paid/private signal feeds, P2P listings, futures strategies, trade execution, account balances, transfers, and wallet signing remain out of scope unless separately reviewed and explicitly approved.
