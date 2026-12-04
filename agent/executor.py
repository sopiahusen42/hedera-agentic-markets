"""Signed transaction execution + the on-chain audit ledger."""
from __future__ import annotations

import json
import time
from pathlib import Path

from eth_account import Account
from eth_utils import keccak, to_checksum_address

from chain import rpc
from config import ROOT, WEIBAR_PER_TINYBAR, _secret

LEDGER = ROOT / "agent" / "state" / "decisions.jsonl"

EXECUTE_SIG = "execute(bytes32,bytes,uint256,uint256,uint256)"
CONFIGURE_SIG = (
    "configure(address,uint256,uint256,uint256,uint256,uint256,uint256)"
)


def selector(sig: str) -> str:
    return "0x" + keccak(text=sig).hex()[:8]


def encode_call(sig: str) -> str:
    """Calldata for a no-argument function, e.g. associateOutputToken() or revoke()."""
    return selector(sig)


def encode_configure(
    operator: str,
    budget: int,
    per_trade_cap: int,
    min_trade: int,
    min_rate: int,
    expires_at: int,
    cooldown: int,
) -> str:
    return (
        selector(CONFIGURE_SIG)
        + _addr_word(operator)
        + _word(budget)
        + _word(per_trade_cap)
        + _word(min_trade)
        + _word(min_rate)
        + _word(expires_at)
        + _word(cooldown)
    )


def _word(value: int) -> str:
    return f"{value:064x}"


def _addr_word(addr: str) -> str:
    return addr.lower().replace("0x", "").rjust(64, "0")


def encode_execute(decision_id: bytes, path: str | bytes, amount_in: int, min_out: int, deadline: int) -> str:
    if isinstance(path, (bytes, bytearray)):
        path_hex = bytes(path).hex()
    else:
        path_hex = path[2:] if path.startswith("0x") else path
    n = len(path_hex) // 2
    padded = path_hex.ljust((n + 31) // 32 * 64, "0")
    return (
        selector(EXECUTE_SIG)
        + decision_id.hex()
        + _word(0xA0)          # offset of bytes path (5 static words)
        + _word(amount_in)
        + _word(min_out)
        + _word(deadline)
        + _word(n)
        + padded
    )


def account() -> Account:
    return Account.from_key(_secret("TESTNET_OPERATOR"))


def send(to: str, data: str, value_tinybar: int = 0, gas: int | None = None) -> str:
    """Broadcast a transaction; callers provide HBAR value in tinybar."""
    acct = account()
    tx = {
        "data": data,
        "value": value_tinybar * WEIBAR_PER_TINYBAR,
        "chainId": 296,
        "nonce": int(rpc("eth_getTransactionCount", [acct.address, "pending"]), 16),
        "gasPrice": int(rpc("eth_gasPrice", []), 16) or 1_000_000_000,
    }
    if to and to != "0x":
        tx["to"] = to_checksum_address(to)
    tx["gas"] = gas or int(int(rpc("eth_estimateGas", [
        {k: (hex(v) if isinstance(v, int) else v) for k, v in tx.items() if k in ("to", "data", "value")}
        | {"from": acct.address}
    ]), 16) * 1.3)
    signed = acct.sign_transaction({**tx, "gasPrice": max(tx["gasPrice"], 1)})
    raw = signed.raw_transaction.hex()
    if not raw.startswith("0x"):
        raw = "0x" + raw
    return rpc("eth_sendRawTransaction", [raw])


def wait_receipt(tx_hash: str, timeout_s: int = 90) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        receipt = rpc("eth_getTransactionReceipt", [tx_hash])
        if receipt:
            return receipt
        time.sleep(2)
    raise TimeoutError(f"no receipt for {tx_hash}")


def append_ledger(record: dict) -> None:
    LEDGER.parent.mkdir(parents=True, exist_ok=True)
    with LEDGER.open("a") as fh:
        fh.write(json.dumps(record) + "\n")


def read_ledger() -> list[dict]:
    if not LEDGER.exists():
        return []
    return [json.loads(line) for line in LEDGER.read_text().splitlines() if line.strip()]
