#!/usr/bin/env python3
"""Report cross-references into an address range, for vetting by hand.

A byte-pattern scan cannot tell a `call $2282` from two bytes of tile data, so
this tool prints the evidence and leaves the decision to a human: each candidate
target is shown with the bytes *around* each reference so you can see whether
the reference sits in real code.

Examples
--------
    # what calls into the fixed bank, most-referenced first
    python3 tools/xref_report.py --rom ROM.gbc --range 0x0000-0x4000 --top 40

    # what references one specific routine
    python3 tools/xref_report.py --rom ROM.gbc --target 0x2282 --context 8
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gbdis.romfile import BANK_SIZE, Rom        # noqa: E402
from gbdis.xrefs import scan_xrefs              # noqa: E402


def _int(value: str) -> int:
    return int(value, 0)


def parse_range(text: str):
    lo, _, hi = text.partition("-")
    return _int(lo), _int(hi or lo)


def hexdump(rom: Rom, bank: int, addr: int, context: int = 6) -> str:
    offset = bank * BANK_SIZE + (addr - (0x0000 if bank == 0 else 0x4000))
    start = max(bank * BANK_SIZE, offset - context)
    end = min((bank + 1) * BANK_SIZE, offset + 3 + context)
    before = " ".join(f"{b:02X}" for b in rom.data[start:offset])
    at = " ".join(f"{b:02X}" for b in rom.data[offset:offset + 3])
    after = " ".join(f"{b:02X}" for b in rom.data[offset + 3:end])
    return f"{before:>{context * 3}} [{at}] {after}"


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rom", required=True)
    ap.add_argument("--range", default="0x0000-0x4000")
    ap.add_argument("--target", type=_int, default=None)
    ap.add_argument("--top", type=int, default=25)
    ap.add_argument("--min-refs", type=int, default=1)
    ap.add_argument("--context", type=int, default=6)
    args = ap.parse_args(argv)

    rom = Rom.load(args.rom)
    lo, hi = parse_range(args.range)
    xrefs = scan_xrefs(rom.data, lo, hi)

    if args.target is not None:
        refs = xrefs.get(args.target, [])
        print(f"${args.target:04X}: {len(refs)} candidate reference(s)")
        for ref in refs:
            print(f"  bank {ref.bank:2d}:${ref.addr:04X}  {ref.kind:<8} "
                  f"{hexdump(rom, ref.bank, ref.addr, args.context)}")
        return 0

    ranked = sorted(xrefs.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    shown = 0
    for target, refs in ranked:
        if len(refs) < args.min_refs:
            continue
        banks = sorted({r.bank for r in refs})
        print(f"${target:04X}  {len(refs):3d} ref(s) from {len(banks):2d} bank(s)")
        for ref in refs[:3]:
            print(f"    bank {ref.bank:2d}:${ref.addr:04X}  {ref.kind:<8} "
                  f"{hexdump(rom, ref.bank, ref.addr, args.context)}")
        if len(refs) > 3:
            print(f"    ... {len(refs) - 3} more")
        shown += 1
        if shown >= args.top:
            break
    print(f"\n{len(xrefs)} distinct targets in ${lo:04X}-${hi - 1:04X}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
