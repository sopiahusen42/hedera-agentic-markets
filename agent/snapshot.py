"""Builds the market snapshot fed to the model. Only public, verifiable data."""
from __future__ import annotations

import statistics
from datetime import datetime, timezone

import chain
import market
from config import BUDGET_TINYBAR, HBAR, ROUTE


def snapshot(vault: str | None = None) -> dict:
    ladder = market.depth_probe()
    per_hbar = [q.sauce_per_hbar for q in ladder]
    small, large = per_hbar[0], per_hbar[-1]
    impact_bps = round((small - large) / small * 10_000, 1) if small else 0.0
    mid = statistics.median(per_hbar)

    snap = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "network": "hedera-testnet",
        "chain_id": 296,
        "block": chain.block_number(),
        "block_time": chain.block_timestamp(),
        "pair": "HBAR/SAUCE",
        "pool_fee_bps": ROUTE.fee // 100,
        "quotes": [
            {
                "hbar": q.hbar,
                "sauce_out": round(q.sauce, 4),
                "sauce_per_hbar": round(q.sauce_per_hbar, 2),
            }
            for q in ladder
        ],
        "baseline_sauce_per_hbar": round(mid, 2),
        "price_vs_baseline_pct": round((small - mid) / mid * 100, 3) if mid else 0.0,
        "depth_impact_bps_at_1hbar": impact_bps,
        "session_budget_tinybar": BUDGET_TINYBAR,
    }

    if vault:
        snap["vault"] = {
            "address": vault,
            "hbar_balance_tinybar": chain.balance_tinybar(vault),
            "sauce_held_raw": chain.erc20_balance(ROUTE.sauce, vault),
        }
    return snap


if __name__ == "__main__":
    import json

    print(json.dumps(snapshot(), indent=2))
