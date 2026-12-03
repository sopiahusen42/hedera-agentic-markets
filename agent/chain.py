"""Thin JSON-RPC helpers so the agent has no heavyweight chain dependency."""
from __future__ import annotations

import json
import urllib.request

from config import NETWORK, WEIBAR_PER_TINYBAR


def rpc(method: str, params: list) -> object:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(
        NETWORK.rpc,
        data=body,
        headers={
            "content-type": "application/json",
            "accept": "application/json",
            "user-agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read())
    if "error" in payload:
        raise RuntimeError(f"{method}: {payload['error']}")
    return payload["result"]


def mirror(path: str) -> dict:
    req = urllib.request.Request(
        NETWORK.mirror + path, headers={"user-agent": "latchdca-agent/1.0"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read())


def block_number() -> int:
    return int(rpc("eth_blockNumber", []), 16)


def block_timestamp() -> int:
    blk = rpc("eth_getBlockByNumber", ["latest", False])
    return int(blk["timestamp"], 16)


def balance_weibar(address: str) -> int:
    """eth_getBalance is returned by Hedera JSON-RPC in weibars (18 decimals)."""
    return int(rpc("eth_getBalance", [address, "latest"]), 16)


def balance_tinybar(address: str) -> int:
    """Convert the JSON-RPC wire balance to the EVM/Hedera tinybar unit."""
    return balance_weibar(address) // WEIBAR_PER_TINYBAR


def eth_call_creation(data: str, value_tinybar: int = 0) -> str:
    """Simulate contract creation; omit `to` as required by eth_call."""
    return rpc(
        "eth_call",
        [{"data": data, "value": hex(value_tinybar * WEIBAR_PER_TINYBAR)}, "latest"],
    )


def eth_call(to: str, data: str, value_tinybar: int = 0) -> str:
    """Read-only call; convert EVM tinybar value to the RPC wire unit."""
    return rpc(
        "eth_call",
        [
            {
                "to": to,
                "data": data,
                "value": hex(value_tinybar * WEIBAR_PER_TINYBAR),
            },
            "latest",
        ],
    )


def erc20_balance(token: str, holder: str) -> int:
    data = "0x70a08231" + holder.lower().replace("0x", "").rjust(64, "0")
    return int(eth_call(token, data), 16)
