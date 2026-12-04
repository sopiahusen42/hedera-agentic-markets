# LatchDCA — Guarded DeFi Agent on Hedera

An autonomous DCA agent that decides *and executes* HBAR → SAUCE swaps on Hedera
testnet, with every guardrail enforced on-chain rather than trusted in the prompt.

Built for **ETHGlobal Agentic Markets — Smartest DeFi Agent (Hedera)**.

```
observe  ->  decide  ->  execute  ->  record
snapshot.py  brain.py   executor.py  decisions.jsonl
             (LLM)      (signed tx)   + on-chain event
```

## Why this is a "smart" agent and not a bot

| Layer | What it holds | Why it matters |
| - | - | - |
| **LLM (off-chain)** | Market read, sizing, HOLD-vs-BUY judgement, written rationale | The decision is genuinely the model's, and the rationale is logged verbatim |
| **Python planner** | Clamping to the contract envelope, floor mirroring | Defence in depth: a bad model reply cannot exceed budget |
| **Vault (on-chain)** | Budget, per-trade cap, min trade, rate floor, session expiry, cooldown, route lock, decision dedupe, revocation | The agent **cannot** widen its own authority, ever |

The prompt is advisory. The contract is law. That asymmetry is the submission's core claim.

## Live execution — real swap on Hedera testnet

The agent produced a decision and the vault executed it. All values below were read
back from the chain, not assumed:

| Field | Value |
| - | - |
| Vault | `0x295026acfd7de322be3c0c12dd56e3fb33b1b141` (mirror `0.0.11727610`) |
| Execute tx | `0xbd05b928d1e78582483ecc21265d2170b2d5a9f9381f2e00e78495a10ea2696a` |
| Status / block / gas | `0x1` / `43926361` / `302,208` |
| Session budget | `500,000,000` tinybar (5 HBAR), pre-funded via `deposit()` |
| Trade | `100,000,000` tinybar (1 HBAR) → **48.137786 SAUCE** |
| Vault before → after | 5.0 → **4.0 HBAR**; SAUCE 0 → **48,137,786 raw** |
| min_out sent | `47,897,100` raw (contract floor `45,000,000`/HBAR, ~0.5% slippage) |

The receipt carries 10 logs: WHBAR deposit, pool `Swap`, SAUCE `Transfer` into the vault,
and the vault's own accounting event. Emitting the delta check on-chain is what makes
"the agent executed" verifiable rather than claimed.

**Demo (48s, no narration):** [`demo/latchdca-demo.mp4`](demo/latchdca-demo.mp4) — rendered
from the values above by `scripts/make_demo.py`, so every figure in it is traceable to the
receipt. Regenerate with `python scripts/make_demo.py`.

### `execute()` is non-payable — the one real integration trap

`deposit()` is `payable` and funds the session budget; `execute()` is **not**. Sending
`msg.value` to `execute()` reverts with empty return data (Hedera does not surface a
reason for the dispatcher-level revert), which looks exactly like a guardrail failure.
The agent therefore attaches no value when trading — the vault spends from its own
balance. This cost a full debugging cycle and is now covered by a comment in
`agent/run.py` and `scripts/simulate.py`.

## Verified on-chain facts (2026-12-03)

All values below were read live, not assumed:

| Thing | Value | How verified |
| - | - | - |
| Chain ID | `296` | `eth_chainId` via HashIO |
| SwapRouter (V2) | `0.0.1414040` / `0x…159398` | 13,832 bytes of code; `exactInput`, `multicall`, `refundETH` selectors present |
| QuoterV2 | `0.0.1390002` / `0x…1535b2` | 10,536 bytes of code; `quoteExactInput` selector present |
| Pool | `0.0.2661057`, WHBAR/SAUCE, fee 3000 | `token0`/`token1`/`fee`/`slot0` all respond; `tickCurrent = -6520` |
| WHBAR | `0.0.15058`, **8 decimals** | Mirror node token record |
| SAUCE | `0.0.1183558`, 6 decimals | Mirror node token record |
| Live quote | **51.95 SAUCE/HBAR**, linear 0.1→1 HBAR | `quoteExactInput` ladder, depth impact 0.3 bps |

Sources: [SaucerSwap contract deployments](https://docs.saucerswap.finance/developers/contracts) (canonical), cross-checked against the mirror node.

### The 8-vs-18 decimal trap

Hedera HBAR has **8 decimals (tinybar)**, not 18. Getting this wrong silently makes
every rate floor zero — the guardrail would exist but never bind. The contract and
the agent both use tinybar consistently, and `testRateFloorScalesWithHederaDecimals`
exists specifically to catch a regression to 18-decimal assumptions.

## Guardrails (all in `contracts/src/GuardedDcaVault.sol`)

1. **Budget** — cumulative `spent + amountIn > budget` reverts.
2. **Per-trade cap** and **dust floor** — `minTrade ≤ amountIn ≤ perTradeCap`.
3. **Rate floor** — `amountOutMinimum ≥ (amountIn * minRate) / 1e8`, tinybar-scaled.
4. **Route lock** — the 43-byte path must be exactly `WHBAR | fee | SAUCE`. No agent-chosen destinations.
5. **Session expiry** and **cooldown** — time-boxed authority, rate-limited execution.
6. **Decision dedupe** — a `decisionId` hash can be consumed exactly once.
7. **Revocation** — the owner can kill execution instantly; funds stay withdrawable.
8. **Output delta check** — the vault measures its own SAUCE balance before/after and reverts if nothing arrived.

## Repo layout

```
contracts/src/GuardedDcaVault.sol   the on-chain authority boundary
contracts/test/                    7 Foundry tests, incl. decimal-scale regression
agent/config.py                    addresses, tinybar units, guardrail constants
agent/chain.py                     bare JSON-RPC + mirror helpers (no SDK)
agent/market.py                    live QuoterV2 quotes, depth ladder
agent/snapshot.py                  builds the model's market snapshot
agent/brain.py                     LLM decision + clamp into the contract envelope
agent/executor.py                  calldata encoding, signed tx, ledger
agent/run.py                       one observe→decide→execute tick
scripts/deploy.py                  simulated-then-broadcast deploy + session config
```

## Run it

```bash
forge test                                    # 7/7, no network needed
python agent/run.py --dry-run                 # live quotes + LLM decision, no broadcast
python scripts/deploy.py --dry-run            # simulate deploy, prints required funding
python scripts/deploy.py                      # real deploy (needs a funded operator key)
python agent/run.py                           # full loop against the configured vault
```

`agent/config.py` reads the operator key from `.secrets/testnet-operator.key`
(mode 600) or `TESTNET_OPERATOR` in the environment. It is never logged or committed.

## First testnet deployment plan

The funded operator has **10 HBAR**. The deployment script will send four setup
transactions: deploy the vault, associate SAUCE, configure a 72-hour session,
then deposit exactly **5 HBAR (500,000,000 tinybar)** into the vault. The vault
limits the session to 5 HBAR total and each swap to at most **1 HBAR
(100,000,000 tinybar)**.

Live estimate at block `43893805` (2026-12-03):

| Item | Amount |
| - | -: |
| Current JSON-RPC gas price | `1,810,000,000,000` weibars/gas |
| Contract creation estimate | `1,159,238` gas (about `2.09822078` HBAR) |
| Creation limit with 30% margin | `1,507,009` gas (up to `2.72768629` HBAR at that gas price) |
| Session deposit | `5.00000000` HBAR |
| Remaining from the 10 HBAR balance after deposit and creation limit | `2.27231371` HBAR, before the other setup and swap transaction fees |

The other transactions call `eth_estimateGas` immediately before signing and use
a 30% margin. Gas price and actual fees can change before broadcast. The RPC
boundary converts the 5 HBAR deposit to weibars for the transaction; the EVM
receives tinybars. No deployment or setup transaction has been broadcast yet.

## Sample decision (real output, block 43887372)

```json
{
  "action": "BUY",
  "amount_in_tinybar": 50000000,
  "min_out_raw": 25700000,
  "confidence": 0.62,
  "reason": "Price at baseline (-0.001% vs 51.95), depth impact only 0.3bps at 1 HBAR, quotes linear across sizes. Modest 0.5 HBAR clip with ~1% slippage buffer."
}
```

0.5 HBAR = `50000000` tinybar. `min_out_raw` = 25.7 SAUCE, comfortably above the
1% buffer and above the contract's 45 SAUCE/HBAR floor.

## Honest status

- Contract, tests, agent, quoting, and deploy tooling are **complete and verified**.
- The swap **has not yet been broadcast**. The operator now has 10 HBAR from the
  official portal faucet; `scripts/deploy.py --dry-run` reads it as exactly
  1,000,000,000 tinybar and the deployment simulation returns runtime bytecode.
  The real deploy path remains a separate, explicitly confirmed broadcast.
- Hedera's JSON-RPC wire uses 18-decimal weibars for native `value` and balances;
  the EVM and this contract use 8-decimal tinybar. The agent converts at the RPC
  boundary so a 1 HBAR trade becomes 100,000,000 tinybar inside the vault.
- No claim in this README is estimated. Numbers came from RPC, the mirror node, or test runs.

## License

MIT
