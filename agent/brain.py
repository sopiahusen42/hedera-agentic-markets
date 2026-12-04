"""The decision engine: an LLM picks HOLD or a bounded BUY and justifies it.

The model never sees private keys and cannot widen its own limits. It receives a
compact JSON market snapshot and must return JSON matching Decision, which is then
re-validated in Python *and* again on-chain by GuardedDcaVault.execute().
"""
from __future__ import annotations

import json
import re
import urllib.request

from config import (
    BUDGET_TINYBAR,
    HBAR,
    LLM_BASE,
    LLM_MODEL,
    MIN_RATE,
    MIN_TRADE_TINYBAR,
    PER_TRADE_CAP_TINYBAR,
    llm_key,
)

SYSTEM = """You are LatchDCA, a conservative DCA agent trading HBAR -> SAUCE on the
Hedera testnet through a guarded vault.

Units: all HBAR amounts are TINYBAR (1 HBAR = 100000000). min_out_raw is SAUCE
raw units with 6 decimals (1 SAUCE = 1000000).

Hard rules enforced by the contract, not by you:
- You may only choose action "HOLD" or "BUY".
- BUY size is capped at {cap} tinybar and the total session budget is {budget} tinybar.
- The contract rejects any trade whose output is below {min_rate} SAUCE-raw per
  1 HBAR of input, and rejects if the router returns less than min_out_raw.
- One route only: WHBAR -> SAUCE via the 0.30% pool.

Decide from the snapshot. Prefer HOLD when the trend is unclear, when short-term
price is above the longer baseline by more than ~1.5%, or when depth is thin.
Return ONLY compact JSON: {{"action":"HOLD|BUY","amount_in_tinybar":<tinybar int>,
"min_out_raw":<sauce raw int>,"confidence":<0..1>,"reason":"<=240 chars"}}"""


def _prompt(snapshot: dict) -> str:
    return SYSTEM.format(
        cap=PER_TRADE_CAP_TINYBAR, budget=BUDGET_TINYBAR, min_rate=MIN_RATE
    ) + "\n\nSNAPSHOT:\n" + json.dumps(snapshot, indent=2)


def _chat(messages: list[dict], temperature: float = 0.2) -> str:
    body = json.dumps(
        {
            "model": LLM_MODEL,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": 400,
            "stream": False,
        }
    ).encode()
    req = urllib.request.Request(
        LLM_BASE.rstrip("/") + "/chat/completions",
        data=body,
        headers={
            "content-type": "application/json",
            "authorization": f"Bearer {llm_key()}",
        },
    )
    with urllib.request.urlopen(req, timeout=120) as resp:
        payload = json.loads(resp.read())
    return payload["choices"][0]["message"]["content"]


def _salvage(text: str) -> dict:
    """Recover the decision fields from a reply that is truncated mid-string.

    The model sometimes stops inside ``reason`` so the object never closes.
    Pulling each known key with its own regex keeps a valid decision usable.
    """
    out: dict = {}
    for key in ("action", "amount_in_tinybar", "min_out_raw", "confidence"):
        pat = rf'"{key}"\s*:\s*(?:"([^"]*)"|([-0-9.]+))'
        m = re.search(pat, text)
        if not m:
            continue
        val = m.group(1) if m.group(1) is not None else m.group(2)
        out[key] = val
    m = re.search(r'"reason"\s*:\s*"((?:[^"\\]|\\.)*)', text)
    if m:
        out["reason"] = m.group(1)[:240]
    if not out:
        raise ValueError(f"no JSON object in model reply: {text[:200]}")
    return out


def _extract_json(text: str) -> dict:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    if fenced:
        text = fenced.group(1)
    else:
        start, end = text.find("{"), text.rfind("}")
        if start == -1:
            raise ValueError(f"no JSON object in model reply: {text[:200]}")
        text = text[start : end + 1] if end > start else text[start:]
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Truncated or otherwise malformed: fall back to per-field recovery.
        return _salvage(text)


def decide(snapshot: dict) -> dict:
    """Ask the model, then clamp whatever it says into the contract's envelope."""
    raw = _chat(
        [
            {"role": "system", "content": _prompt(snapshot)},
            {"role": "user", "content": "Return the decision JSON now."},
        ]
    )
    try:
        parsed = _extract_json(raw)
    except (ValueError, json.JSONDecodeError) as exc:
        return {
            "action": "HOLD",
            "amount_in_tinybar": 0,
            "min_out_raw": 0,
            "confidence": 0.0,
            "reason": f"unparseable model output, defaulting to HOLD ({exc})",
            "model_output": raw[:400],
        }

    action = str(parsed.get("action", "HOLD")).upper()
    if action not in ("HOLD", "BUY"):
        action = "HOLD"

    amount = int(parsed.get("amount_in_tinybar", parsed.get("amount_in_wei", 0)) or 0)
    min_out = int(parsed.get("min_out_raw") or 0)
    try:
        confidence = float(parsed.get("confidence") or 0)
    except (TypeError, ValueError):
        confidence = 0.0

    if action == "BUY":
        if amount < MIN_TRADE_TINYBAR:
            action = "HOLD"
            parsed["reason"] = f"clamped: size {amount} below dust floor"
        amount = min(amount, PER_TRADE_CAP_TINYBAR, BUDGET_TINYBAR)
        # Contract floor is (amountIn * MIN_RATE) / 1e8; mirror it exactly so the
        # decision can never be rejected for a floor we could have predicted.
        floor = amount * MIN_RATE // HBAR
        min_out = max(min_out, floor)

    return {
        "action": action,
        "amount_in_tinybar": amount if action == "BUY" else 0,
        "min_out_raw": min_out if action == "BUY" else 0,
        "confidence": round(max(0.0, min(1.0, confidence)), 3),
        "reason": str(parsed.get("reason", ""))[:240],
        "raw_model_confidence": parsed.get("confidence"),
        "model_output": raw[:400] if action != parsed.get("action") else None,
    }
