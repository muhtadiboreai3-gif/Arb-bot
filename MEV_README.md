# MEV Intelligence Observer (read-only)

This is an **optional, separate observer** for the existing alert-only arbitrage scanner.
It never signs or submits transactions and does not attempt sandwich attacks, frontrunning,
or transaction replacement.

## What is included

- EVM pending-transaction hash subscriptions over explicitly configured WebSocket RPCs.
- Fetches transaction details through paired HTTPS JSON-RPC endpoints.
- Heuristic identification of common Uniswap V2/V3-style swap selectors and Aave V3
  flash-loan entry points. A selector match is only a lead, not proof of a successful swap.
- Approximate maximum gas-cost display in the chain's native asset (not USD and not a
  profitability calculation).
- A read-only simulation helper using `eth_call` and `eth_estimateGas` for a caller-supplied
  candidate call. Simulation is not an execution guarantee.
- Telegram alerts clearly marked as unverified candidates.

## Important limits

This observer does **not** decode every router ABI, calculate route-level backrun profit,
construct flash-loan arbitrage transactions, verify builder inclusion, or execute bundles.
A profitable flash-loan or backrun system needs audited chain-specific contracts/adapters,
DEX state decoding, exact quote simulation against the target block, builder/relay integration,
and independent security review. Those pieces are intentionally not faked by this monitor.

Solana is not included in this EVM mempool observer: ordinary Solana RPC does not expose a
public EVM-style pending-transaction subscription. Existing Jupiter quote scanning remains
unchanged.

## Configuration

Enable only after obtaining trusted endpoints:

- `MEV_ENABLED=1`
- `MEV_WSS_URLS_JSON`: JSON object mapping EVM chain names to `wss://` endpoints.
- `MEV_RPC_URLS_JSON`: matching JSON object mapping chains to HTTPS JSON-RPC endpoints.
- `MEV_ROUTER_ADDRESSES_JSON` (optional): JSON object mapping chains to arrays of router
  addresses. If a chain has an allowlist, swap-selector matches must target an address in it.
- Existing `TELEGRAM_TOKEN` and `TELEGRAM_CHAT_ID` secrets are used for alerts.
- `MEV_MONITOR_SECONDS` defaults to 210 seconds (maximum 230 per chain).

Example values (use provider URLs from your own RPC account; never commit credentials):

```json
MEV_WSS_URLS_JSON={"ethereum":"wss://YOUR_PROVIDER/PROJECT"}
MEV_RPC_URLS_JSON={"ethereum":"https://YOUR_PROVIDER/PROJECT"}
MEV_ROUTER_ADDRESSES_JSON={"ethereum":["0xYourTrustedRouterAddress"]}
```

## Running

```bash
pip install websocket-client requests
python mev_intelligence.py
python -m unittest discover -s tests -p 'test_mev_intelligence.py' -v
```

The GitHub Actions workflow runs this observer on a five-minute schedule for up to four
minutes. For truly continuous low-latency monitoring, use a persistent worker with reliable
WebSocket RPC service; GitHub Actions is best-effort and may start late.
