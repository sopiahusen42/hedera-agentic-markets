#!/usr/bin/env python3
"""Deploy GuardedDcaVault to Hedera testnet and wire up a session.

Usage:
    python scripts/deploy.py --dry-run          # simulate only, no broadcast
    python scripts/deploy.py                    # broadcast for real

The operator key is read from .secrets/testnet-operator.key (mode 600) and is
never printed. The deploy transaction is simulated first via eth_call, so a
revert is caught before any HBAR is spent.

After deploy it:
  1. associates the SAUCE token with the vault (HTS requirement)
  2. configures the operator session (budget/cap/floor/expiry/cooldown)
  3. writes agent/state/vault.json so run.py picks it up
  4. prints a verification block read back from the chain
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "agent"))

import chain  # noqa: E402
import executor  # noqa: E402
from config import (  # noqa: E402
    BUDGET_TINYBAR,
    COOLDOWN_S,
    HBAR,
    MIN_RATE,
    MIN_TRADE_TINYBAR,
    PER_TRADE_CAP_TINYBAR,
    ROOT,
    ROUTE,
)

ARTIFACT = ROOT / "contracts" / "out" / "GuardedDcaVault.sol" / "GuardedDcaVault.json"
STATE = ROOT / "agent" / "state" / "vault.json"
SESSION_HOURS = 72


def load_bytecode() -> str:
    return json.loads(ARTIFACT.read_text())["bytecode"]["object"]


def ctor_args() -> str:
    def word(addr: str) -> str:
        return addr.lower().replace("0x", "").rjust(64, "0")

    return word(ROUTE.router) + word(ROUTE.whbar) + word(ROUTE.sauce) + f"{ROUTE.fee:064x}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="simulate, do not broadcast")
    ap.add_argument("--existing-vault", help="resume setup for an already-deployed vault; never deploy again")
    args = ap.parse_args()

    acct = executor.account()
    bal = chain.balance_tinybar(acct.address)
    print(f"operator      {acct.address}")
    print(f"balance       {bal / HBAR:.8f} HBAR ({bal} tinybar)")
    print(f"router        {ROUTE.router}  (0.0.1414040)")
    print(f"quoter        {ROUTE.quoter}  (0.0.1390002)")
    print(f"route         WHBAR -> SAUCE fee {ROUTE.fee}")

    if bal == 0:
        print("\nABORT: operator has no HBAR. Fund it from a human faucet first.")
        print(f"  address to paste: {acct.address}")
        return 2

    tx = None
    if args.existing_vault:
        vault = args.existing_vault
        code = chain.rpc("eth_getCode", [vault, "latest"])
        if not code or code == "0x":
            print("ABORT: existing-vault address has no contract code")
            return 3
        owner = "0x" + chain.eth_call(vault, executor.selector("owner()"))[2:][-40:]
        if owner.lower() != acct.address.lower():
            print("ABORT: existing vault owner does not match operator key")
            return 3
        print(f"resume vault  {vault}")
    else:
        data = load_bytecode() + ctor_args()
        print(f"\ninit code     {len(data) // 2} bytes")

        # Simulate the deployment so a revert never burns gas.
        try:
            predicted = chain.eth_call_creation(data)
            print(f"simulation    ok, returned {len(predicted) // 2 - 1} runtime bytes")
        except Exception as exc:  # noqa: BLE001
            print(f"simulation    FAILED: {exc}")
            return 3

        if args.dry_run:
            print("\ndry-run: not broadcasting.")
            return 0

        # Estimate on this live network immediately before signing; executor adds
        # a 30% margin so the key is not charged for a stale fixed gas ceiling.
        tx = executor.send("0x", data)
        print(f"deploy tx     {tx}")
        receipt = executor.wait_receipt(tx, timeout_s=180)
        if receipt.get("status") != "0x1":
            print(f"deploy FAILED: {receipt}")
            return 4
        vault = receipt["contractAddress"]
        gas = int(receipt["gasUsed"], 16)
        print(f"vault         {vault}  (gas {gas})")

    # HTS tokens must be associated before the vault can hold them.
    assoc = executor.encode_call("associateOutputToken()")
    try:
        tx2 = executor.send(vault, assoc)
        r2 = executor.wait_receipt(tx2)
        print(f"associate     {r2.get('status')} tx {tx2}")
        if r2.get("status") != "0x1":
            print("associate FAILED: vault cannot receive SAUCE")
            return 5
    except Exception as exc:  # noqa: BLE001
        print(f"associate FAILED: {str(exc)[:200]}")
        return 5

    now = chain.block_timestamp()
    expires = now + SESSION_HOURS * 3600
    cfg = executor.encode_configure(
        acct.address,
        BUDGET_TINYBAR,
        PER_TRADE_CAP_TINYBAR,
        MIN_TRADE_TINYBAR,
        MIN_RATE,
        expires,
        COOLDOWN_S,
    )
    tx3 = executor.send(vault, cfg)
    r3 = executor.wait_receipt(tx3)
    print(f"configure     {r3.get('status')} tx {tx3}")
    if r3.get("status") != "0x1":
        print("configure FAILED: session was not installed")
        return 6

    # Fund the vault with the session budget. The owner can withdraw unused HBAR.
    tx4 = executor.send(
        vault,
        executor.encode_call("deposit()"),
        value_tinybar=BUDGET_TINYBAR,
    )
    r4 = executor.wait_receipt(tx4)
    print(f"deposit       {r4.get('status')} tx {tx4}")
    if r4.get("status") != "0x1":
        print("deposit FAILED: vault has no execution budget")
        return 7

    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps(
            {
                "address": vault,
                "deployed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "deploy_tx": tx,
                "configure_tx": tx3,
                "deposit_tx": tx4,
                "expires_at": expires,
            },
            indent=2,
        )
        + "\n"
    )

    print("\n--- read back from chain ---")
    abi = json.loads(ARTIFACT.read_text())["abi"]
    getters = [
        f["name"]
        for f in abi
        if f.get("type") == "function"
        and not f.get("inputs")
        and f["stateMutability"] in ("view", "pure")
        and f["outputs"][0]["type"] in ("address", "uint256", "bool")
    ]
    for name in getters:
        try:
            val = chain.eth_call(vault, executor.selector(f"{name}()"))
            body = val[2:]
            kind = next(f["outputs"][0]["type"] for f in abi if f.get("name") == name)
            if kind == "address":
                shown = "0x" + body[24:64]
            elif kind == "bool":
                shown = str(int(body[:64], 16) != 0)
            else:
                shown = str(int(body[:64], 16))
            print(f"  {name:<16} {shown}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {name:<16} ERR {str(exc)[:80]}")

    print(f"\nvault.json written -> {STATE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
