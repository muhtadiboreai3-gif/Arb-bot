"""Conservative deterministic risk-agent aggregator.

Inputs are normalized outputs from the existing GoPlus, Honeypot.is and
TokenSniffer parsers. Missing or inconclusive evidence is unknown, never clean.
This module never authorizes a trade or changes scanner eligibility.
"""
from __future__ import annotations
from typing import Any


def assess_security(goplus: dict | None, honeypot: dict | None,
                    tokensniffer: dict | None, owner_controls: dict | None = None) -> dict[str, Any]:
    sources = {"goplus": goplus, "honeypot": honeypot, "tokensniffer": tokensniffer}
    reasons: list[str] = []
    known = 0
    blocked = False
    for name, result in sources.items():
        if not isinstance(result, dict) or result.get("known") is not True:
            reasons.append(f"{name}: بيانات غير مكتملة")
            continue
        known += 1
        if result.get("blocked") is True:
            blocked = True
            reasons.append(f"{name}: إشارة خطر")
    controls = owner_controls if isinstance(owner_controls, dict) else {}
    control_keys = ("mintable", "blacklist", "pausable", "owner_can_change_tax")
    unknown_controls = [key for key in control_keys if not isinstance(controls.get(key), bool)]
    dangerous_controls = [key for key in control_keys if controls.get(key) is True]
    if unknown_controls:
        reasons.append("صلاحيات مالك العقد غير مكتملة")
    if dangerous_controls:
        blocked = True
        reasons.append("صلاحيات عالية الخطورة: " + ", ".join(dangerous_controls))
    confidence = round(100 * known / 3)
    if unknown_controls:
        confidence = min(confidence, 75)
    if blocked:
        confidence = min(confidence, 20)
    status = "blocked" if blocked else "incomplete" if known < 3 or unknown_controls else "reviewed_no_flags"
    return {"status":status,"confidence":confidence,"known_sources":known,
            "blocked":blocked,"reasons":reasons,
            "owner_controls_complete":not unknown_controls,
            "trade_authorized":False}
