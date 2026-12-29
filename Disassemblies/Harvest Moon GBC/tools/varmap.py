#!/usr/bin/env python3
"""Build a variable reference map from the generated listings.

Scans all bank listings for absolute-address loads/stores and reports, per
address: total refs, reads (LD A,(addr) / LD HL,(addr) / etc), writes
(LD (addr),A ...), and which banks touch it. Also flags 16-bit pair usage
(consecutive addresses both referenced).

Usage: python3 varmap.py [--lo C000] [--hi C9FF] [--sort refs|addr]
Run from the repo root.
"""
import argparse
import pathlib
import re
import sys
from collections import defaultdict

LISTING_DIR = pathlib.Path(__file__).resolve().parent.parent / "listings"

# LD A, ($XXXX) | LD A,($XXXX) etc.
RE_READ8 = re.compile(r"^\s+[0-9A-F]{4}: (?:FA|F0) ..? ..?\s+LD (?:A, )?\(\$([0-9A-F]{4})\)")
# LD ($XXXX), A | LDH ($XXXX), A
RE_WRITE8 = re.compile(r"^\s+[0-9A-F]{4}: (?:EA|E0) ..? ..?\s+LD \(\$([0-9A-F]{4})\), (?:A|SP)")
# 16-bit direct: LD HL/BC/DE, ($XXXX)  (2A-style indirect is not counted)
RE_READ16 = re.compile(r"^\s+[0-9A-F]{4}: (?:2A|3A|1A|0A|1E ..|2E ..?)\s")
RE_READ16_ABS = re.compile(r"^\s+[0-9A-F]{4}: (?:ED|2A|FA) ... LD (?:HL|BC|DE|SP), \(\$([0-9A-F]{4})\)")
# LD ($XXXX), HL/BC/DE
RE_WRITE16 = re.compile(r"^\s+[0-9A-F]{4}: (?:22|32|12|02)\s+\S{2}\s\S{2}\s+LD \(\$([0-9A-F]{4})\), (?:HL|BC|DE|SP)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lo", type=lambda s: int(s, 16), default=0xB880)
    ap.add_argument("--hi", type=lambda s: int(s, 16), default=0xC9FF)
    ap.add_argument("--sort", choices=("refs", "addr"), default="refs")
    args = ap.parse_args()

    reads: dict[int, int] = defaultdict(int)
    writes: dict[int, int] = defaultdict(int)
    banks: dict[int, set[str]] = defaultdict(set)
    total = 0

    for path in sorted(LISTING_DIR.glob("bank*.asm")):
        bank = path.stem.replace("bank", "")
        for line in path.read_text().splitlines():
            if line.startswith("  ") is False:
                continue
            m = RE_READ8.match(line)
            if m:
                a = int(m.group(1), 16)
                if args.lo <= a <= args.hi:
                    reads[a] += 1
                    banks[a].add(bank)
                    total += 1
                continue
            m = RE_WRITE8.match(line)
            if m:
                a = int(m.group(1), 16)
                if args.lo <= a <= args.hi:
                    writes[a] += 1
                    banks[a].add(bank)
                    total += 1
                continue
            m = RE_READ16_ABS.match(line)
            if m:
                a = int(m.group(1), 16)
                if args.lo <= a <= args.hi:
                    reads[a] += 1
                    reads[a + 1] += 1
                    banks[a].add(bank)
                    banks[a + 1].add(bank)
                    total += 1
                continue
            m = RE_WRITE16.match(line)
            if m:
                a = int(m.group(1), 16)
                if args.lo <= a <= args.hi:
                    writes[a] += 1
                    writes[a + 1] += 1
                    banks[a].add(bank)
                    banks[a + 1].add(bank)
                    total += 1

    rows = []
    for a in sorted(set(reads) | set(writes)):
        rows.append((a, reads.get(a, 0), writes.get(a, 0), banks.get(a, set())))

    if args.sort == "refs":
        rows.sort(key=lambda r: (-(r[1] + r[2]), r[0]))
    else:
        rows.sort(key=lambda r: r[0])

    print(f"{'addr':>6}  {'reads':>5} {'writes':>6} {'total':>5}  banks")
    for a, r, w, bs in rows:
        n = r + w
        bl = ",".join(sorted(bs))
        print(f"${a:04X}  {r:>5} {w:>6} {n:>5}  {bl}")
    print(f"\n{total} absolute refs in ${args.lo:04X}-${args.hi:04X} across all banks")


if __name__ == "__main__":
    main()
