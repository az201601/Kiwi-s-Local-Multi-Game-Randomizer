#!/usr/bin/env python3
"""Print a Game Boy ROM's header, checksums and bank table.

    python3 tools/rominfo.py "Harvest Moon GB (USA) (SGB Enhanced).gbc"
    python3 tools/rominfo.py ROM.gbc --banks

The `--banks` view prints each switchable bank's first few bytes.  Watch for the
"self-identifying bank" convention: many commercial games start every bank with
that bank's own number, which lets code recover the mapped bank with
`ld a,($4000)`.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gbdis.romfile import BANK_SIZE, Rom      # noqa: E402


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("rom")
    ap.add_argument("--banks", action="store_true", help="also print per-bank headers")
    args = ap.parse_args(argv)

    rom = Rom.load(args.rom)
    print(f"file               : {args.rom}")
    print(f"size               : {len(rom)} bytes, {rom.num_banks} banks")
    for line in rom.summary_lines():
        print(line)

    if args.banks:
        self_ids = []
        print("\nbank  first 8 bytes")
        for bank in range(1, rom.num_banks):
            first = rom.bank(bank)[:8]
            if first[0] == bank:
                self_ids.append(bank)
            print(f"{bank:5d}  " + " ".join(f"{b:02X}" for b in first))
        if len(self_ids) == rom.num_banks - 1:
            print(f"\nall {len(self_ids)} switchable banks begin with their own "
                  "bank number: `ld a,($4000)` reads the mapped bank back.")
        else:
            print(f"\n{len(self_ids)} of {rom.num_banks - 1} banks begin with "
                  "their own bank number.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
