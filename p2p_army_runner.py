"""Scheduled read-only P2P.Army observer with a derived-signal cooldown."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

import arb_alert_bot as scanner
from p2p_army import scan_p2p_army, format_p2p_alert

STATE = Path(os.getenv("P2P_ARMY_STATE_FILE", "state/p2p_army_alerts.json"))
COOLDOWN = max(300, min(86400, int(os.getenv("P2P_ARMY_ALERT_COOLDOWN_SECONDS", "1800"))))


def load_state() -> dict:
    try:
        value = json.loads(STATE.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def save_state(value: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    temp = STATE.with_suffix(".tmp")
    temp.write_text(json.dumps(value, separators=(",", ":")), encoding="utf-8")
    temp.replace(STATE)


def main() -> int:
    if os.getenv("PAUSED", "").strip() == "1":
        print("P2P.Army observer paused")
        return 0
    rows, diagnostics = scan_p2p_army()
    print("P2P.Army diagnostics:", json.dumps(diagnostics, sort_keys=True))
    if not rows:
        return 0
    state = load_state()
    now = time.time()
    sent = state.get("sent") if isinstance(state.get("sent"), dict) else {}
    messages = []
    for row in rows[:5]:
        identity = "|".join(str(row.get(k, "")) for k in
                            ("asset", "fiat", "buy_market", "sell_market"))
        key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
        previous = sent.get(key, {})
        try:
            previous_ts = float(previous.get("ts", 0))
            previous_spread = float(previous.get("spread", 0))
        except (AttributeError, TypeError, ValueError):
            previous_ts, previous_spread = 0, 0
        spread = float(row.get("gross_spread_pct", 0))
        if now - previous_ts < COOLDOWN and abs(spread - previous_spread) < 0.25:
            continue
        messages.append(format_p2p_alert(row))
        sent[key] = {"ts": now, "spread": spread}
    cutoff = now - 7 * 86400
    state["sent"] = {k: v for k, v in sent.items()
                     if isinstance(v, dict) and float(v.get("ts", 0)) >= cutoff}
    if messages:
        scanner.send_alerts(messages)
        save_state(state)
    print(f"P2P.Army alerts_sent={len(messages)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
