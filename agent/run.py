"""LatchDCA — one decision tick: observe, decide, execute, record.

Usage:
    python run.py --dry-run          # model decides, nothing is broadcast
    python run.py                    # full loop, requires a funded vault
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import brain
import chain
import executor
import market
from config import NETWORK, ROOT, ROUTE

VAULTS_FILE = ROOT / "agent" / "state" / "vault.json"


def load_vault() -> str | None:
    if VAULTS_FILE.exists():
        return json.loads(VAULTS_FILE.read_text())["address"]
    return os.environ.get("VAULT_ADDRESS")


def decision_id(snap: dict, decision: dict) -> bytes:
    import hashlib

    seed = f"{snap['block']}:{decision['action']}:{decision['amount_in_tinybar']}:{decision['min_out_raw']}"
    return hashlib.sha256(seed.encode()).digest()


def tick(dry_run: bool) -> dict:
    vault = load_vault()
    snap = __import__("snapshot").snapshot(vault)
    decision = brain.decide(snap)

    record = {
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "dry_run": dry_run,
        "block": snap["block"],
        "baseline_sauce_per_hbar": snap["baseline_sauce_per_hbar"],
        "decision": decision,
    }

    if decision["action"] == "HOLD" or dry_run or not vault:
        record["outcome"] = "skipped"
        record["skip_reason"] = (
            "dry-run" if dry_run else ("no vault configured" if not vault else "model said HOLD")
        )
        executor.append_ledger(record)
        return record

    did = decision_id(snap, decision)
    deadline = chain.block_timestamp() + 300
    data = executor.encode_execute(
        did, ROUTE.path, decision["amount_in_tinybar"], decision["min_out_raw"], deadline
    )
    try:
        # execute() is non-payable: the vault already holds the funded budget,
        # so no native value may be attached.
        tx = executor.send(vault, data)
        receipt = executor.wait_receipt(tx)
        record["outcome"] = "executed" if receipt.get("status") == "0x1" else "reverted"
        record["tx_hash"] = tx
        record["block_number"] = int(receipt["blockNumber"], 16)
        record["gas_used"] = int(receipt["gasUsed"], 16)
    except Exception as exc:  # noqa: BLE001 - surface the real chain error
        record["outcome"] = "error"
        record["error"] = str(exc)[:400]

    executor.append_ledger(record)
    return record


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--loops", type=int, default=1)
    ap.add_argument("--interval", type=int, default=0)
    args = ap.parse_args()

    for i in range(args.loops):
        rec = tick(args.dry_run)
        print(json.dumps(rec, indent=2))
        if i + 1 < args.loops:
            time.sleep(args.interval)
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    raise SystemExit(main())
