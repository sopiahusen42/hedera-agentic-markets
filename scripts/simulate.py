#!/usr/bin/env python3
"""Simulate one vault.execute() via eth_call before spending any HBAR.

Prints the decoded revert reason if it fails, so a broadcast is never the first
time we learn the trade is invalid.
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))

import brain  # noqa: E402
import chain  # noqa: E402
import executor  # noqa: E402
import snapshot as snap_mod  # noqa: E402
from config import ROUTE, WEIBAR_PER_TINYBAR  # noqa: E402

VAULT = "0x295026acfd7de322be3c0c12dd56e3fb33b1b141"


def main() -> int:
    acct = executor.account()
    vault = sys.argv[1] if len(sys.argv) > 1 else VAULT

    snap = snap_mod.snapshot(vault)
    decision = brain.decide(snap)
    print(json.dumps({"block": snap["block"], "decision": decision}, indent=2))
    if decision["action"] != "BUY":
        print("\nmodel chose HOLD; nothing to simulate")
        return 0

    amount = decision["amount_in_tinybar"]
    min_out = decision["min_out_raw"]
    seed = f"{snap['block']}:{decision['action']}:{amount}:{min_out}"
    decision_id = hashlib.sha256(seed.encode()).digest()
    deadline = chain.block_timestamp() + 300

    data = executor.encode_execute(decision_id, ROUTE.path, amount, min_out, deadline)
    print(f"\nvault      {vault}")
    print(f"amountIn   {amount} tinybar ({amount / 1e8:.4f} HBAR)")
    print(f"minOut     {min_out} raw SAUCE ({min_out / 1e6:.4f} SAUCE)")
    print(f"deadline   {deadline} (block {chain.block_timestamp()})")
    print(f"calldata   {len(data) // 2 - 1} bytes")

    call = {
        "from": acct.address,
        "to": vault,
        "data": data,
        # execute() is non-payable; the vault spends from its own funded balance.
    }
    try:
        out = chain.rpc("eth_call", [call, "latest"])
        print(f"\nSIMULATION OK -> {out}")
        print(f"amountOut   {int(out, 16)} raw SAUCE ({int(out, 16) / 1e6:.4f} SAUCE)")
    except Exception as exc:  # noqa: BLE001
        print(f"\nSIMULATION REVERTED: {exc}")
        return 2

    try:
        gas = int(chain.rpc("eth_estimateGas", [call]), 16)
        print(f"gas estimate {gas}")
    except Exception as exc:  # noqa: BLE001
        print(f"gas estimate failed: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
