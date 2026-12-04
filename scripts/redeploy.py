#!/usr/bin/env python3
"""Drain an old vault and redeploy the fixed contract, then verify association.

Step 1 withdraws every weibar from the old vault back to the operator.
Step 2 deploys the current artifact, associates SAUCE via the HTS precompile,
       configures the session and deposits the budget.
Step 3 proves the association by reading the mirror node association record,
       so "status 0x1" is never mistaken for "can actually hold SAUCE".
"""
from __future__ import annotations

import json
import sys
import time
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
    NETWORK,
    PER_TRADE_CAP_TINYBAR,
    ROOT,
    ROUTE,
    WEIBAR_PER_HBAR,
)

OLD_VAULT = "0x295026acfd7de322be3c0c12dd56e3fb33b1b141"
ARTIFACT = ROOT / "contracts" / "out" / "GuardedDcaVault.sol" / "GuardedDcaVault.json"
STATE = ROOT / "agent" / "state" / "vault.json"
SESSION_HOURS = 72


def word_addr(a: str) -> str:
    return a.lower().replace("0x", "").rjust(64, "0")


def weibar_of(addr: str) -> int:
    return int(chain.rpc("eth_getBalance", [addr, "latest"]), 16)


def drain_old() -> None:
    bal = weibar_of(OLD_VAULT)
    print(f"old vault     {OLD_VAULT}")
    print(f"old balance   {bal / WEIBAR_PER_HBAR:.8f} HBAR")
    if bal == 0:
        print("old vault already empty")
        return
    data = executor.selector("withdraw(uint256)") + f"{bal:064x}"
    tx = executor.send(OLD_VAULT, data)
    r = executor.wait_receipt(tx)
    print(f"withdraw      {r.get('status')} tx {tx}")
    if r.get("status") != "0x1":
        raise SystemExit("withdraw failed")
    print(f"old balance after: {weibar_of(OLD_VAULT) / WEIBAR_PER_HBAR:.8f} HBAR")


def deploy() -> str:
    art = json.loads(ARTIFACT.read_text())
    data = (
        art["bytecode"]["object"]
        + word_addr(ROUTE.router)
        + word_addr(ROUTE.whbar)
        + word_addr(ROUTE.sauce)
        + f"{ROUTE.fee:064x}"
    )
    print(f"\ninit code     {len(data) // 2} bytes")
    tx = executor.send("0x", data)
    r = executor.wait_receipt(tx, timeout_s=180)
    if r.get("status") != "0x1":
        raise SystemExit(f"deploy failed: {r}")
    vault = r["contractAddress"]
    print(f"deploy tx     {tx}")
    print(f"vault         {vault}  (gas {int(r['gasUsed'], 16)})")
    return vault


def setup(vault: str, operator: str) -> None:
    tx = executor.send(vault, executor.encode_call("associateOutputToken()"))
    r = executor.wait_receipt(tx)
    print(f"associate     {r.get('status')} tx {tx}")
    if r.get("status") != "0x1":
        raise SystemExit("associate reverted")

    expires = chain.block_timestamp() + SESSION_HOURS * 3600
    cfg = executor.encode_configure(
        operator,
        BUDGET_TINYBAR,
        PER_TRADE_CAP_TINYBAR,
        MIN_TRADE_TINYBAR,
        MIN_RATE,
        expires,
        COOLDOWN_S,
    )
    tx2 = executor.send(vault, cfg)
    r2 = executor.wait_receipt(tx2)
    print(f"configure     {r2.get('status')} tx {tx2}")
    if r2.get("status") != "0x1":
        raise SystemExit("configure reverted")

    tx3 = executor.send(vault, executor.encode_call("deposit()"), value_tinybar=BUDGET_TINYBAR)
    r3 = executor.wait_receipt(tx3)
    print(f"deposit       {r3.get('status')} tx {tx3}")
    if r3.get("status") != "0x1":
        raise SystemExit("deposit reverted")

    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(
        json.dumps(
            {
                "address": vault,
                "deploy_tx": tx if False else None,
                "associate_tx": tx,
                "configure_tx": tx2,
                "deposit_tx": tx3,
                "expires_at": expires,
            },
            indent=2,
        )
        + "\n"
    )


def verify_association(vault: str) -> None:
    """Ask the mirror node whether the vault really holds a SAUCE relationship."""
    contract_id = None
    for _ in range(10):
        try:
            import urllib.request

            req = urllib.request.Request(
                f"{NETWORK.mirror}/contracts/{vault}",
                headers={"user-agent": "Mozilla/5.0"},
            )
            body = json.loads(urllib.request.urlopen(req, timeout=30).read())
            contract_id = body.get("contract_id")
            if contract_id:
                break
        except Exception:  # noqa: BLE001
            pass
        time.sleep(3)

    print(f"\nmirror contract id  {contract_id}")
    if not contract_id:
        print("WARN: mirror has not indexed the contract yet")
        return

    import urllib.request

    url = f"{NETWORK.mirror}/accounts/{contract_id}/tokens?limit=50"
    req = urllib.request.Request(url, headers={"user-agent": "Mozilla/5.0"})
    body = json.loads(urllib.request.urlopen(req, timeout=30).read())
    tokens = [t.get("token_id") for t in body.get("tokens", [])]
    print(f"associated tokens  {tokens}")
    if "0.0.1183558" in tokens:
        print("VERIFIED: SAUCE (0.0.1183558) is associated with the vault")
    else:
        print("NOT ASSOCIATED: SAUCE missing from the vault's token list")


def main() -> int:
    acct = executor.account()
    print(f"operator      {acct.address}")
    print(f"balance       {chain.balance_tinybar(acct.address) / HBAR:.8f} HBAR")

    drain_old()
    vault = deploy()
    setup(vault, acct.address)
    verify_association(vault)

    print("\n--- read back ---")
    for name in ("owner", "operator", "budget", "perTradeCap", "minTrade", "minRate", "spent", "revoked"):
        try:
            raw = chain.eth_call(vault, executor.selector(f"{name}()"))
            print(f"  {name:<12} {int(raw, 16)}")
        except Exception as exc:  # noqa: BLE001
            print(f"  {name:<12} ERR {str(exc)[:70]}")
    print(f"  native       {weibar_of(vault) / WEIBAR_PER_HBAR:.8f} HBAR")
    print(f"  operator     {chain.balance_tinybar(acct.address) / HBAR:.8f} HBAR")
    print(f"\nvault.json -> {STATE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
