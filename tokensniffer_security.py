"""Strict parser for TokenSniffer v2 token responses."""
from __future__ import annotations
from typing import Any


def parse_tokensniffer_result(payload: Any, min_score: int = 60) -> dict[str, Any]:
    if not isinstance(payload, dict):
        return {"known": False, "blocked": True, "reason": "invalid_response"}
    if payload.get("status") != "ready":
        return {"known": False, "blocked": True, "reason": "analysis_not_ready"}
    if payload.get("message") not in (None, "OK"):
        return {"known": False, "blocked": True, "reason": "provider_error"}
    flagged = payload.get("is_flagged")
    suspect = payload.get("is_suspect")
    rugpull = payload.get("is_rugpull")
    metrics = payload.get("metrics")
    simulation = metrics.get("swap_simulation") if isinstance(metrics, dict) else None
    score = metrics.get("score") if isinstance(metrics, dict) else None
    sellable = simulation.get("is_sellable") if isinstance(simulation, dict) else None
    if not isinstance(flagged, bool) or not isinstance(suspect, bool) or not isinstance(rugpull, bool):
        return {"known": False, "blocked": True, "reason": "incomplete_security_data"}
    if not isinstance(score, (int, float)) or not 0 <= score <= 100 or not isinstance(sellable, bool):
        return {"known": False, "blocked": True, "reason": "incomplete_metrics"}
    exploits = payload.get("exploits", [])
    if not isinstance(exploits, list):
        return {"known": False, "blocked": True, "reason": "invalid_exploits"}
    blocked = flagged or suspect or rugpull or not sellable or score < max(0, min(100, int(min_score))) or bool(exploits)
    return {
        "known": True, "blocked": bool(blocked),
        "reason": "scam_or_risk_threshold" if blocked else "",
        "score": float(score), "is_flagged": flagged,
        "is_suspect": suspect, "is_rugpull": rugpull,
        "is_sellable": sellable, "exploits": exploits,
    }
