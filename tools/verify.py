#!/usr/bin/env python3
"""Check disassembly hypotheses against a real emulator (PyBoy).

The disassembler can tell you what the bytes say; it cannot tell you which path
the game actually takes.  This tool boots the ROM headless and reports:

  * the value of any RAM/IO address after N frames (``--watch``)
  * how many times any ROM address executed (``--hooks``)
  * the order those addresses executed in (``--hook-log``)

which is how the annotations in ``Disassemblies/*/NOTES.md`` were verified.

PyBoy is an optional development dependency, not needed to build or run the
randomizer:

    pip install pyboy            # or: pip install --break-system-packages pyboy

Examples
--------
    python3 tools/verify.py --rom ROM.gbc --frames 200 --watch 0xDFF7,0xC0BB,0xFF40
    python3 tools/verify.py --rom ROM.gbc --frames 200 --hooks 0x04C7,0x2195
    python3 tools/verify.py --rom ROM.gbc --hooks 0x25C5,0x25C8,0x25CB --hook-log 40
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from typing import List, Optional


def _int_list(text: str) -> List[int]:
    out = []
    for part in text.split(","):
        part = part.strip()
        if part:
            out.append(int(part, 0))
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rom", required=True)
    ap.add_argument("--frames", type=int, default=200)
    ap.add_argument("--watch", default="", help="comma separated addresses to dump at the end")
    ap.add_argument("--hooks", default="", help="comma separated ROM addresses to count executions of")
    ap.add_argument("--hook-bank", type=int, default=0, help="ROM bank for the hook addresses")
    ap.add_argument("--hook-log", type=int, default=0, help="print the first N hook hits in order")
    ap.add_argument("--sprites", action="store_true", help="also dump the OAM DMA source buffer")
    args = ap.parse_args(argv)

    try:
        from pyboy import PyBoy
    except ImportError:
        print("PyBoy is not installed.  pip install pyboy", file=sys.stderr)
        return 2

    hook_addrs = _int_list(args.hooks)
    watch_addrs = _int_list(args.watch)
    counts: Counter = Counter()
    log: List[str] = []
    frame = 0

    pb = PyBoy(args.rom, window="null", sound_emulated=False)

    def make_hook(addr: int):
        def hook(_context) -> None:
            counts[addr] += 1
            if len(log) < args.hook_log:
                log.append(f"frame {frame:5d}  ${addr:04X}")
        return hook

    for addr in hook_addrs:
        pb.hook_register(args.hook_bank, addr, make_hook(addr), None)

    for frame in range(args.frames):
        pb.tick(1, False)

    for addr in watch_addrs:
        value = pb.memory[addr]
        print(f"${addr:04X} = ${value:02X}  ({value}, {value:08b}b)")

    for addr in hook_addrs:
        print(f"${addr:04X}: {counts[addr]} execution(s)")

    if args.hook_log:
        print("\nfirst hits, in order:")
        for line in log:
            print("  " + line)

    if args.sprites:
        oam = [pb.memory[0xC000 + i] for i in range(160)]
        print("OAM buffer $C000 (first 32 bytes):", " ".join(f"{b:02X}" for b in oam[:32]))

    pb.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
