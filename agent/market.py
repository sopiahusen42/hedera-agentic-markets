"""Live SaucerSwap V2 quoting straight from the Hedera testnet QuoterV2.

No SDK, no API key: `eth_call` against quoteExactInput on the quoter contract.
The 43-byte path is WHBAR -> fee -> SAUCE, exactly what the vault enforces.
Amounts are tinybar (8 decimals) in, SAUCE raw (6 decimals) out.
"""
from __future__ import annotations

from dataclasses import dataclass

from chain import eth_call
from config import HBAR, ROUTE

QUOTE_SELECTOR = "0xcdca1753"  # quoteExactInput(bytes,uint256)


def _word(value: int) -> str:
    return f"{value:064x}"


def encode_quote(path: str, amount_in: int) -> str:
    path_hex = path[2:] if path.startswith("0x") else path
    n_bytes = len(path_hex) // 2
    padded = path_hex.ljust((n_bytes + 31) // 32 * 64, "0")
    return (
        QUOTE_SELECTOR
        + _word(0x40)          # offset of `bytes path`
        + _word(amount_in)     # amountIn (tinybar)
        + _word(n_bytes)       # path length
        + padded               # path payload, right-padded
    )


@dataclass(frozen=True)
class Quote:
    amount_in_tinybar: int
    amount_out_raw: int
    output_decimals: int = ROUTE.output_decimals

    @property
    def hbar(self) -> float:
        return self.amount_in_tinybar / HBAR

    @property
    def sauce(self) -> float:
        return self.amount_out_raw / 10**self.output_decimals

    @property
    def sauce_per_hbar(self) -> float:
        return self.sauce / self.hbar if self.hbar else 0.0


def quote(amount_in_tinybar: int) -> Quote:
    raw = eth_call(ROUTE.quoter, encode_quote(ROUTE.path, amount_in_tinybar))
    body = raw[2:] if raw.startswith("0x") else raw
    if len(body) < 64:
        raise RuntimeError(f"empty quote response: {raw!r}")
    out = int(body[:64], 16)
    return Quote(amount_in_tinybar=amount_in_tinybar, amount_out_raw=out)


def depth_probe() -> list[Quote]:
    """Quote a ladder of sizes to expose slippage / pool depth to the agent."""
    return [quote(int(h * HBAR)) for h in (0.1, 0.25, 0.5, 1.0)]
