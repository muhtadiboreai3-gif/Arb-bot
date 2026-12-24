"""Read-only EVM MEV observer.

This module watches pending transaction hashes from explicitly configured WebSocket
RPC endpoints. It does NOT decode arbitrary calldata into a profitable route, build
a backrun, sign, submit, replace, or reorder transactions. Alerts are leads for
subsequent independent quote/simulation, never trade instructions.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any

import requests
import websocket

TELEGRAM_API = "https://api.telegram.org/bot{token}/sendMessage"
DEFAULT_SELECTORS = {
    # Common swap entry points; selector match is a heuristic, not proof of a swap.
    "0x38ed1739": "UniswapV2-style swapExactTokensForTokens",
    "0x7ff36ab5": "UniswapV2-style swapExactETHForTokens",
    "0x18cbafe5": "UniswapV2-style swapExactTokensForETH",
    "0x04e45aaf": "UniswapV3-style exactInputSingle",
    "0xb858183f": "UniswapV3-style exactInput",
}
FLASH_LOAN_SELECTORS = {
    "0x42b0b77c": "Aave V3 flashLoanSimple",
    "0xab9c4b5d": "Aave V3 flashLoan (selector heuristic)",
}


def _json_env(name: str) -> dict[str, Any]:
    try:
        value = json.loads(os.getenv(name, "{}"))
        return value if isinstance(value, dict) else {}
    except (TypeError, json.JSONDecodeError):
        return {}


def classify_transaction(tx: dict[str, Any], router_addresses: set[str] | None = None) -> list[str]:
    data = str(tx.get("input") or tx.get("data") or "").lower()
    if not data.startswith("0x") or len(data) < 10:
        return []
    selector = data[:10]
    to = str(tx.get("to") or "").lower()
    labels: list[str] = []
    if selector in DEFAULT_SELECTORS and (not router_addresses or to in router_addresses):
        labels.append(DEFAULT_SELECTORS[selector])
    if selector in FLASH_LOAN_SELECTORS:
        labels.append(FLASH_LOAN_SELECTORS[selector])
    return labels


def estimate_gas_cost_native(tx: dict[str, Any], base_fee_wei: int = 0) -> float | None:
    """Rough upper-bound native-token fee estimate; not a USD conversion."""
    try:
        gas = int(tx.get("gas") or tx.get("gasLimit") or "0x0", 16) if isinstance(tx.get("gas") or tx.get("gasLimit"), str) else int(tx.get("gas") or tx.get("gasLimit") or 0)
        max_fee = tx.get("maxFeePerGas")
        gas_price = tx.get("gasPrice")
        if max_fee is not None:
            fee_wei = int(max_fee, 16) if isinstance(max_fee, str) else int(max_fee)
        elif gas_price is not None:
            fee_wei = int(gas_price, 16) if isinstance(gas_price, str) else int(gas_price)
        else:
            fee_wei = int(base_fee_wei)
        if gas <= 0 or fee_wei <= 0:
            return None
        return gas * fee_wei / 1e18
    except (TypeError, ValueError, OverflowError):
        return None


def simulate_call(rpc_url: str, call: dict[str, Any], block: str = "latest", timeout: int = 12) -> dict[str, Any]:
    """Read-only eth_call + eth_estimateGas; caller supplies exact candidate calldata."""
    if not isinstance(call, dict) or not call.get("to") or not call.get("data"):
        raise ValueError("simulation requires explicit to and data fields")
    session = requests.Session()

    def rpc(method: str, params: list[Any]) -> Any:
        response = session.post(
            rpc_url,
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
            timeout=timeout,
        )
        response.raise_for_status()
        body = response.json()
        if body.get("error"):
            raise RuntimeError(str(body["error"])[:500])
        if "result" not in body:
            raise RuntimeError("invalid JSON-RPC response")
        return body["result"]

    try:
        result = rpc("eth_call", [call, block])
        gas = rpc("eth_estimateGas", [call, block])
        return {"success": True, "return_data": result, "estimated_gas": int(gas, 16)}
    finally:
        session.close()


def send_telegram(text: str) -> bool:
    token, chat_id = os.getenv("TELEGRAM_TOKEN", "").strip(), os.getenv("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        return False
    response = requests.post(
        TELEGRAM_API.format(token=token),
        json={"chat_id": chat_id, "text": text, "disable_web_page_preview": True},
        timeout=15,
    )
    response.raise_for_status()
    return True


def watch_chain(chain: str, ws_url: str, rpc_url: str, seconds: int = 210) -> dict[str, int]:
    """Subscribe to pending hashes; fetch tx bodies over the paired HTTP RPC."""
    stats = {"pending_hashes": 0, "transactions_fetched": 0, "router_candidates": 0, "flashloan_calls": 0, "alerts_sent": 0, "errors": 0}
    routers_cfg = _json_env("MEV_ROUTER_ADDRESSES_JSON")
    routers = {str(x).lower() for x in routers_cfg.get(chain, []) if isinstance(x, str)}
    seen: set[str] = set()
    deadline = time.monotonic() + max(1, min(int(seconds), 230))
    request_id = 10
    ws = websocket.create_connection(ws_url, timeout=8, enable_multithread=True)
    try:
        ws.send(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "eth_subscribe", "params": ["newPendingTransactions"]}))
        subscribed = json.loads(ws.recv())
        if subscribed.get("error") or not subscribed.get("result"):
            raise RuntimeError("pending transaction subscription rejected")
        subscription_id = subscribed["result"]
        ws.settimeout(2)
        while time.monotonic() < deadline:
            try:
                message = json.loads(ws.recv())
            except websocket.WebSocketTimeoutException:
                continue
            except (json.JSONDecodeError, TypeError):
                stats["errors"] += 1
                continue
            params = message.get("params") or {}
            tx_hash = params.get("result") if params.get("subscription") == subscription_id else None
            if not isinstance(tx_hash, str) or tx_hash in seen:
                continue
            seen.add(tx_hash)
            stats["pending_hashes"] += 1
            request_id += 1
            try:
                response = requests.post(
                    rpc_url,
                    json={"jsonrpc": "2.0", "id": request_id, "method": "eth_getTransactionByHash", "params": [tx_hash]},
                    timeout=8,
                )
                response.raise_for_status()
                tx = (response.json() or {}).get("result")
                if not isinstance(tx, dict):
                    continue
                stats["transactions_fetched"] += 1
                labels = classify_transaction(tx, routers)
                if not labels:
                    continue
                is_flash = any("flashLoan" in label for label in labels)
                stats["flashloan_calls" if is_flash else "router_candidates"] += 1
                to = str(tx.get("to") or "unknown")
                gas_native = estimate_gas_cost_native(tx)
                fee_text = f" | سقف رسوم تقريبي: {gas_native:.8g} من العملة الأصلية" if gas_native is not None else ""
                kind = "استدعاء قرض لحظي محتمل" if is_flash else "معاملة DEX معلّقة مرشحة للتحليل"
                note = "لا يثبت هذا وجود ربح أو فرصة Backrun؛ يلزم فك calldata ومحاكاة مستقلة."
                alert = (
                    f"🔎 MEV Observer | {chain}\n{kind}\n"
                    f"التصنيف: {', '.join(labels)}\nالعقد المستهدف: {to}\n"
                    f"المعاملة: {tx_hash}{fee_text}\n{note}\n"
                    "وضع مراقبة فقط: لا توقيع ولا إرسال معاملات."
                )
                if send_telegram(alert):
                    stats["alerts_sent"] += 1
            except Exception:
                stats["errors"] += 1
    finally:
        try:
            if "subscription_id" in locals():
                ws.send(json.dumps({"jsonrpc": "2.0", "id": 2, "method": "eth_unsubscribe", "params": [subscription_id]}))
        except Exception:
            pass
        ws.close()
    return stats


def main() -> int:
    if os.getenv("MEV_ENABLED", "0").strip().lower() not in {"1", "true", "yes", "on"}:
        print("MEV observer disabled; set MEV_ENABLED=1 and configure WSS/HTTP RPC URLs.")
        return 0
    wss, https = _json_env("MEV_WSS_URLS_JSON"), _json_env("MEV_RPC_URLS_JSON")
    if not wss or not https:
        print("MEV observer skipped: MEV_WSS_URLS_JSON and MEV_RPC_URLS_JSON are required.")
        return 0
    duration = int(os.getenv("MEV_MONITOR_SECONDS", "180"))
    per_chain = max(10, min(45, duration // max(1, len(wss))))
    for chain, ws_url in wss.items():
        rpc_url = https.get(chain)
        if not isinstance(ws_url, str) or not ws_url.startswith("wss://") or not isinstance(rpc_url, str) or not rpc_url.startswith("https://"):
            print(f"{chain}: skipped (valid wss:// and https:// endpoints required)")
            continue
        try:
            stats = watch_chain(chain, ws_url, rpc_url, per_chain)
            print(f"{chain}: {json.dumps(stats, sort_keys=True)}")
        except Exception as exc:
            print(f"{chain}: observer error {type(exc).__name__}: {str(exc)[:180]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
