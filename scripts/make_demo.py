#!/usr/bin/env python3
"""Render the LatchDCA demo video from real, already-verified chain output.

Every number shown here was read from Hedera testnet (RPC + mirror node), not
invented. This script only lays those facts out as frames and pipes them to ffmpeg.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

W, H = 1920, 1080
FPS = 30
OUT = Path(__file__).resolve().parent.parent / "demo" / "latchdca-demo.mp4"

MONO = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
MONO_B = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"
SANS = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
SANS_B = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

BG = (13, 17, 23)
PANEL = (22, 27, 34)
BORDER = (48, 54, 61)
FG = (230, 237, 243)
DIM = (139, 148, 158)
GREEN = (63, 185, 80)
BLUE = (88, 166, 255)
PURPLE = (188, 140, 255)
AMBER = (219, 171, 100)
RED = (248, 81, 73)


def f(path, size):
    return ImageFont.truetype(path, size)


class Frame:
    def __init__(self):
        self.img = Image.new("RGB", (W, H), BG)
        self.d = ImageDraw.Draw(self.img)

    def panel(self, x, y, w, h, title=None, accent=BORDER):
        self.d.rounded_rectangle([x, y, x + w, y + h], 10, fill=PANEL, outline=accent, width=2)
        if title:
            self.d.rectangle([x + 2, y + 2, x + w - 2, y + 44], fill=(28, 34, 44))
            self.d.text((x + 18, y + 13), title, font=f(MONO_B, 19), fill=DIM)

    def text(self, xy, s, font, fill=FG):
        self.d.text(xy, s, font=font, fill=fill)

    def line(self, x1, y1, x2, y2, fill=BORDER, width=2):
        self.d.line([x1, y1, x2, y2], fill=fill, width=width)


def header(fr, kicker, title, accent=BLUE):
    fr.text((90, 60), kicker, f(MONO_B, 21), accent)
    fr.text((90, 94), title, f(SANS_B, 52), FG)


def footer(fr, idx, total, note=""):
    fr.text((90, H - 58), f"{idx:02d} / {total:02d}", f(MONO, 19), DIM)
    if note:
        fr.text((190, H - 58), note, f(MONO, 19), DIM)
    fr.text((W - 330, H - 58), "LatchDCA  ·  Hedera testnet", f(MONO, 19), DIM)


# ---------------------------------------------------------------- slides

def slide_title():
    fr = Frame()
    fr.d.rectangle([0, 0, W, 6], fill=BLUE)
    fr.text((90, 280), "LatchDCA", f(SANS_B, 120), FG)
    fr.text((94, 430), "A DCA agent that decides and executes on Hedera", f(SANS, 42), BLUE)
    fr.text((94, 498), "HBAR  ->  SAUCE   ·   SaucerSwap 0.30% pool   ·   testnet", f(MONO, 26), DIM)

    fr.panel(94, 620, 1730, 270, accent=(30, 60, 90))
    fr.text((124, 690), "the prompt is advisory.", f(MONO, 34), AMBER)
    fr.text((124, 740), "the contract is law.", f(MONO_B, 34), GREEN)
    fr.text((124, 806), "The model can only say HOLD or BUY. Every limit that actually binds is", f(SANS, 26), DIM)
    fr.text((124, 844), "enforced on-chain by execute() — the agent cannot widen its own authority.", f(SANS, 26), DIM)

    fr.text((94, H - 58), "ETHGlobal Agentic Markets  ·  Smartest DeFi Agent", f(MONO, 21), DIM)
    return fr.img


def slide_architecture():
    fr = Frame()
    header(fr, "01 · ARCHITECTURE", "Three layers, one trust boundary")

    boxes = [
        ("LLM  (off-chain)", ["reads a market snapshot", "returns HOLD or BUY", "+ size, floor, reason"], BLUE, 90),
        ("Python agent", ["re-validates every field", "clamps size to envelope", "signs and broadcasts"], PURPLE, 700),
        ("GuardedDcaVault", ["re-checks ALL limits", "calls the router itself", "measures its own output"], GREEN, 1310),
    ]
    for title, body, col, x in boxes:
        fr.panel(x, 240, 520, 290, accent=col)
        fr.text((x + 24, 262), title, f(MONO_B, 26), col)
        y = 320
        for ln in body:
            fr.text((x + 24, y), ln, f(MONO, 21), FG)
            y += 36

    for x in (612, 1222):
        fr.line(x, 385, x + 82, 385, DIM, 3)
        fr.d.polygon([(x + 82, 379), (x + 96, 385), (x + 82, 391)], fill=DIM)

    fr.text((90, 560), "the model proposes", f(MONO, 21), DIM)
    fr.text((700, 560), "the agent re-checks", f(MONO, 21), DIM)
    fr.text((1310, 560), "the chain enforces", f(MONO, 21), GREEN)

    fr.panel(90, 630, 1730, 260, "everything the vault refuses on its own", RED)
    guards = [
        "budget            spent + amountIn > budget  ->  revert",
        "per-trade cap     and a dust floor on the low end",
        "rate floor        amountOutMinimum >= amountIn * minRate / 1e8",
        "route lock        path must be exactly WHBAR | fee | SAUCE",
        "session expiry  ·  cooldown  ·  decision dedupe  ·  revocation",
    ]
    y = 682
    for g in guards:
        fr.text((120, y), "x", f(MONO_B, 19), RED)
        fr.text((156, y), g, f(MONO, 20), FG)
        y += 34
    footer(fr, 1, 6, "no agent-chosen destinations, no agent-chosen slippage")
    return fr.img


def slide_trap():
    fr = Frame()
    header(fr, "02 · THE INTEGRATION TRAP", "Why the first executions reverted", AMBER)

    fr.panel(90, 235, 840, 355, "what we assumed", RED)
    assumed = [
        "execute(...) needs msg.value",
        "value must be scaled to weibar (x1e10)",
        "",
        "-> forge test: 8/8 PASS",
        "-> that fix was completely wrong.",
    ]
    for i, ln in enumerate(assumed):
        col = RED if i < 2 else (DIM if i == 2 else FG)
        fr.text((120, 288 + i * 44), ln, f(MONO, 22), col)

    fr.panel(990, 235, 830, 355, "what the chain actually said", GREEN)
    actual = [
        "withdraw(500000000)   -> OK    (5e8 tinybar = 5 HBAR)",
        "withdraw(5e18)        -> REVERT",
        "",
        "the same 5 HBAR reads as",
        "5e8 to the EVM and 5e18 on the RPC wire.",
        "internal EVM accounting is TINYBAR.",
        "eth_getBalance only reports weibar.",
    ]
    for i, ln in enumerate(actual):
        col = GREEN if i < 3 else FG
        fr.text((1018, 288 + i * 44), ln, f(MONO, 21), col)

    fr.panel(90, 610, 1730, 265, "the actual root cause", accent=GREEN)
    fr.text((120, 662), "execute() is not payable.", f(MONO_B, 38), GREEN)
    lines = [
        "deposit() is payable and funds the session budget. execute() is not.",
        "Any msg.value on execute() reverts at the Solidity dispatcher with empty",
        "return data — indistinguishable from a guardrail rejection until you probe it.",
    ]
    for i, ln in enumerate(lines):
        fr.text((120, 726 + i * 40), ln, f(SANS, 25), FG)

    footer(fr, 2, 6, "lesson: probe the deployed contract, not your own test doubles")
    return fr.img


def slide_result():
    fr = Frame()
    header(fr, "03 · THE EXECUTED TRADE", "Read back from chain, not estimated", PURPLE)

    rows = [
        ("swap", "1 HBAR  ->  48.137786 SAUCE", GREEN),
        ("before", "vault: 5.0 HBAR, 0 SAUCE", DIM),
        ("after", "vault: 4.0 HBAR, 48,137,786 SAUCE raw", FG),
        ("min_out", "47,897,100 raw   (contract floor 45,000,000 / HBAR)", FG),
        ("receipt", "status 0x1  ·  block 43926361  ·  gas 302,208", FG),
        ("mirror", "result SUCCESS  ·  10 logs  ·  contract 0.0.11727610", GREEN),
    ]
    fr.panel(90, 235, 1730, 400, "verified on-chain", GREEN)
    y = 298
    for k, v, col in rows:
        fr.text((128, y), k, f(MONO_B, 25), col)
        fr.text((400, y), v, f(MONO, 24), FG)
        y += 54

    fr.panel(90, 680, 1730, 200, "the receipt proves the swap, not the claim")
    fr.text((128, 736), "10 logs: WHBAR deposit · pool Swap · SAUCE Transfer into the vault ·", f(MONO, 22), FG)
    fr.text((128, 776), "plus the vault's own accounting event. The output delta check is on-chain.", f(MONO, 22), DIM)
    footer(fr, 3, 6, "confirmed independently by JSON-RPC and the mirror node")
    return fr.img


def slide_evidence():
    fr = Frame()
    header(fr, "04 · EVIDENCE", "Copy-paste verifiable", BLUE)

    fr.panel(90, 235, 1730, 235, "transaction")
    fr.text((128, 295), "0xbd05b928d1e78582483ecc21265d2170b2d5a9f9381f2e00e78495a10ea2696a",
            f(MONO, 25), GREEN)
    fr.text((128, 355), "hashscan.io/testnet/transaction/0xbd05b928...a2696a", f(MONO, 21), BLUE)
    fr.text((128, 400), "vault 0x295026acfd7de322be3c0c12dd56e3fb33b1b141", f(MONO, 21), DIM)

    fr.panel(90, 520, 1730, 340, "reproduce")
    cmds = [
        ("$ forge test", FG),
        ("  8 passed; 0 failed   (GuardedDcaVault.t.sol)", GREEN),
        ("", FG),
        ("$ python scripts/simulate.py", FG),
        ("  SIMULATION OK -> 4,813,574 raw SAUCE    gas estimate 283,332", GREEN),
        ("", FG),
        ("$ python agent/run.py       # decides, simulates, broadcasts", FG),
    ]
    for i, (ln, col) in enumerate(cmds):
        fr.text((128, 580 + i * 38), ln, f(MONO, 21), col)
    footer(fr, 4, 6, "github.com/sopiahusen42/hedera-agentic-markets")
    return fr.img


def slide_close():
    fr = Frame()
    fr.d.rectangle([0, 0, W, 6], fill=GREEN)
    fr.text((90, 330), "done.", f(SANS_B, 104), GREEN)
    fr.text((94, 470), "The agent decided. The vault executed. The chain agrees.", f(SANS, 38), FG)
    fr.text((94, 556), "48.137786 SAUCE out of 1 HBAR — on-chain, unedited.", f(MONO, 26), DIM)
    fr.panel(90, 660, 1730, 160, accent=(30, 70, 45))
    fr.text((128, 708), "github.com/sopiahusen42/hedera-agentic-markets", f(MONO_B, 29), BLUE)
    fr.text((128, 762), "MIT  ·  Foundry 8/8  ·  Hedera testnet chain 296", f(MONO, 21), DIM)
    return fr.img


def main() -> int:
    OUT.parent.mkdir(parents=True, exist_ok=True)
    slides = [
        (slide_title(), 5.0),
        (slide_architecture(), 9.0),
        (slide_trap(), 11.0),
        (slide_result(), 9.0),
        (slide_evidence(), 8.0),
        (slide_close(), 6.0),
    ]

    raw = OUT.with_suffix(".raw.mp4")
    proc = subprocess.Popen(
        [
            "ffmpeg", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-pix_fmt", "yuv420p", str(raw),
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    assert proc.stdin
    for img, secs in slides:
        data = img.tobytes()
        for _ in range(int(secs * FPS)):
            proc.stdin.write(data)
    proc.stdin.close()
    proc.wait()

    total = sum(s for _, s in slides)
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(raw),
            "-vf", f"fade=t=in:st=0:d=0.6,fade=t=out:st={total - 0.8:.2f}:d=0.8",
            "-c:v", "libx264", "-preset", "medium", "-crf", "21",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(OUT),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    raw.unlink(missing_ok=True)
    print(f"wrote {OUT}  ({OUT.stat().st_size / 1e6:.1f} MB, ~{total:.0f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
