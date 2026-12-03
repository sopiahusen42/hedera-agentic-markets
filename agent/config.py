"""Shared config for the LatchDCA Hedera agent.

Addresses are Hedera testnet entities (chainId 296) resolved 2026-12-03 against
https://docs.saucerswap.finance/developers/contracts and verified live through the
mirror node + HashIO. Secrets are read from env or .secrets/ and never printed.

Unit note: HBAR has 8 decimals on Hedera (1 HBAR = 1e8 tinybar), not 18.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SECRETS = ROOT / ".secrets"

HBAR_DECIMALS = 8
HBAR = 10**HBAR_DECIMALS  # 1 HBAR in tinybar
WEIBAR_PER_TINYBAR = 10**10
WEIBAR_PER_HBAR = 10**18


def _secret(name: str) -> str:
    env = os.environ.get(name)
    if env:
        return env.strip()
    stem = name.lower()
    for candidate in (stem, stem.replace("_", "-"), stem.replace("-", "_")):
        path = SECRETS / f"{candidate}.key"
        if path.exists():
            return path.read_text().strip()
    raise SystemExit(f"missing secret {name} (env or {SECRETS}/{stem}.key)")


@dataclass(frozen=True)
class Network:
    name: str = "hedera-testnet"
    chain_id: int = 296
    rpc: str = os.environ.get("HEDERA_RPC", "https://testnet.hashio.io/api")
    mirror: str = os.environ.get("HEDERA_MIRROR", "https://testnet.mirrornode.hedera.com/api/v1")


@dataclass(frozen=True)
class Route:
    """The single route the vault is allowed to trade. Immutable on-chain."""

    router: str = "0x0000000000000000000000000000000000159398"  # 0.0.1414040 SaucerSwapV2SwapRouter
    quoter: str = "0x00000000000000000000000000000000001535b2"  # 0.0.1390002 SaucerSwapV2QuoterV2
    whbar: str = "0x0000000000000000000000000000000000003ad2"  # 0.0.15058   (8 dec)
    sauce: str = "0x0000000000000000000000000000000000120f46"  # 0.0.1183558 (6 dec)
    fee: int = 3000  # 0.30% pool 0.0.2661057
    output_decimals: int = 6

    @property
    def path(self) -> str:
        """43-byte ABI path: token[20] + fee[3] + token[20], no 0x in the middle."""
        h = self.whbar.lower().replace("0x", "")
        s = self.sauce.lower().replace("0x", "")
        return h + f"{self.fee:06x}" + s


NETWORK = Network()
ROUTE = Route()

# Guardrail defaults, mirrored by the on-chain vault. Tinybar units.
BUDGET_TINYBAR = 5 * HBAR       # 5 HBAR total for the session
PER_TRADE_CAP_TINYBAR = 1 * HBAR  # 1 HBAR max per decision
MIN_TRADE_TINYBAR = HBAR // 10    # 0.1 HBAR dust floor
MIN_RATE = 45_000_000           # SAUCE raw per 1 HBAR floor (~live 52, ~15% headroom)
COOLDOWN_S = 60

LLM_BASE = os.environ.get("LATCHDCA_LLM_BASE", "http://127.0.0.1:20128/v1")
LLM_MODEL = os.environ.get("LATCHDCA_LLM_MODEL", "hms/deepseek-v4.1-flash-free")


def llm_key() -> str:
    """Bearer token for the local 9Router. Never logged, never written to state."""
    key = os.environ.get("LATCHDCA_LLM_KEY")
    if key:
        return key.strip()
    env_file = Path.home() / ".hermes" / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line.startswith("HERMES_PROVIDER_9ROUTER_") and "=" in line:
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("missing LLM key (LATCHDCA_LLM_KEY or ~/.hermes/.env 9router entry)")
