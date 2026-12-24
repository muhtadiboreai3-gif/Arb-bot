"""Read-only helpers for opening a verified PancakeSwap pair in Bitget Wallet."""
from __future__ import annotations

from urllib.parse import urlencode


_PANCAKE_CHAIN = {
    "bsc": "bsc",
    "ethereum": "ethereum",
}
_BITGET_CHAIN = {
    "bsc": "bnb",
    "ethereum": "eth",
}


def is_pancakeswap_pool(pool: object) -> bool:
    """Return True only when the indexed DEX identifier names PancakeSwap."""
    if not isinstance(pool, dict):
        return False
    dex_id = str(pool.get("dex") or pool.get("dexId") or "").strip().lower()
    return "pancakeswap" in dex_id.replace("-", "").replace("_", "")


def bitget_wallet_pancakeswap_url(chain: str, pool: object, direction: str, chain_config: dict) -> str:
    """Build a Bitget Wallet DApp deeplink; never creates calldata or signs/sends."""
    if not is_pancakeswap_pool(pool) or not isinstance(pool, dict):
        return ""
    network = str(chain or "").lower()
    pancake_chain = _PANCAKE_CHAIN.get(network)
    bitget_chain = _BITGET_CHAIN.get(network)
    token = str(pool.get("addr") or "").strip()
    stable = str((chain_config or {}).get("stable_address") or "").strip()
    if not pancake_chain or not bitget_chain or not token or not stable:
        return ""
    if direction == "dex2cex":
        input_currency, output_currency = stable, token
    elif direction == "cex2dex":
        input_currency, output_currency = token, stable
    else:
        return ""
    dapp_url = "https://pancakeswap.finance/swap?" + urlencode({
        "chain": pancake_chain,
        "inputCurrency": input_currency,
        "outputCurrency": output_currency,
    })
    # Android officially supports the HTTPS universal link.
    return "https://bkcode.vip?" + urlencode({
        "action": "dapp",
        "url": dapp_url,
        "_needChain": "bnb" if bitget_chain == "bnb" else "eth",
    })
