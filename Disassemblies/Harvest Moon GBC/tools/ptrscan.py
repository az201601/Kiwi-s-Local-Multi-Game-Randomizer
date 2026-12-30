#!/usr/bin/env python3
"""Scan the generated listings for 16-bit pointer tables in switchable banks.

Finds data runs that look like arrays of 16-bit in-bank pointers
($4000-$7FF8): at least 8 contiguous entries, >=10 entries total, and at
least 60% of consecutive deltas in [0, $400]. Prints bank, start address,
count, and first/last targets. This is how the message/dialog/cutscene
tables were inventoried (see README "Pointer tables").

Usage: python3 ptrscan.py [--min N] [--pct P]
Run from the repo root.
"""
import argparse
import pathlib
import re

LISTING_DIR = pathlib.Path(__file__).resolve().parent.parent / "listings"
ROW_RE = re.compile(r"^  ([0-9A-F]{4}): DB (.*)$")


def rows(path):
    for line in path.read_text().splitlines():
        m = ROW_RE.match(line)
        if not m:
            continue
        addr = int(m.group(1), 16)
        hexpart = m.group(2).split(";")[0].strip()
        bs = []
        for x in hexpart.split(","):
            x = x.strip()
            if x.startswith("$") and len(x) == 3:
                bs.append(int(x[1:], 16))
            else:
                bs = None
                break
        if bs:
            for i, b in enumerate(bs):
                yield addr + i, b


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--min", type=int, default=10, help="minimum table length")
    ap.add_argument("--pct", type=float, default=0.6, help="fraction of ascending deltas")
    args = ap.parse_args()

    for f in sorted(LISTING_DIR.glob("bank*.asm")):
        bank = int(f.stem[4:])
        if bank == 0:
            continue
        bytes_by_addr = dict(rows(f))
        addrs = sorted(bytes_by_addr)
        i = 0
        while i < len(addrs) - 15:
            a = addrs[i]
            if all(addrs[i + k] == a + k for k in range(16)):
                def ptr(k):
                    return bytes_by_addr[a + 2 * k] | (bytes_by_addr[a + 2 * k + 1] << 8)
                if all(0x4000 <= ptr(k) <= 0x7FF8 for k in range(8)):
                    n = 8
                    while (a + 2 * n + 1) in bytes_by_addr and 0x4000 <= ptr(n) <= 0x7FF8:
                        n += 1
                    if n >= args.min:
                        ps = [ptr(k) for k in range(n)]
                        asc = sum(1 for k in range(1, n) if 0 <= ps[k] - ps[k - 1] <= 0x400)
                        if asc >= (n - 1) * args.pct:
                            print(f"{f.stem}: ${a:04X} x{n} ptrs: "
                                  f"first=${ps[0]:04X} last=${ps[-1]:04X}")
                    i += 2 * n
                    continue
            i += 1


if __name__ == "__main__":
    main()
