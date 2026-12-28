#!/usr/bin/env python3
"""Disassemble a region of a Game Boy ROM.

Examples
--------
    # what the ROM actually is
    python3 tools/disasm_rom.py --rom "Harvest Moon GB (USA) (SGB Enhanced).gbc" --info

    # disassemble bank 0 into the project's disassembly folder
    python3 tools/disasm_rom.py --game "Disassemblies/Harvest Moon GBC/game.json" --all

    # poke at one spot on the terminal
    python3 tools/disasm_rom.py --rom ROM.gbc --bank 0 --listing --from 0x0150 --to 0x0200
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from typing import Dict, List, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gbdis.emit import emit_region                        # noqa: E402
from gbdis.romfile import BANK_SIZE, Rom                   # noqa: E402
from gbdis.trace import trace_region                       # noqa: E402
from gbdis.xrefs import Xref, discover_seeds, scan_xrefs   # noqa: E402

# The CPU's built-in entry points: RST vectors $00-$38 and the five interrupt
# vectors at $40/$48/$50/$58/$60.  Vectors that are pure $FF filler are skipped.
VECTOR_ADDRS = [0x00, 0x08, 0x10, 0x18, 0x20, 0x28, 0x30, 0x38,
                0x40, 0x48, 0x50, 0x58, 0x60]


def _int(value) -> int:
    if isinstance(value, int):
        return value
    return int(str(value), 0)


def load_json(path: Optional[str]) -> Dict:
    if not path:
        return {}
    with open(path, "r", encoding="utf-8") as fh:
        return json.load(fh)


def banner(rom: Rom) -> str:
    h = rom.header()
    return [
        "=" * 78,
        f"{h.title}",
        "=" * 78,
    ]


def region_bounds(bank: int, addr_from=None, addr_to=None):
    if bank == 0:
        start, end, base = 0, BANK_SIZE, 0x0000
    else:
        start, end, base = bank * BANK_SIZE, (bank + 1) * BANK_SIZE, 0x4000
    if addr_from is not None:
        start = (addr_from - base) + bank * BANK_SIZE
    if addr_to is not None:
        end = (addr_to - base) + bank * BANK_SIZE
    return start, end, base


def table_targets(rom: Rom, tables, bank: int, base: int, end_addr: int):
    """Targets listed in declared data tables, limited to ``bank``'s region."""
    out = []
    for table in tables:
        start = _int(table["start"])
        stop = _int(table["end"])
        width = int(table.get("entry_bytes", 3))
        addr = start
        while addr + width <= stop:
            entry = rom.data[addr:addr + width]
            target = entry[0] | (entry[1] << 8)
            entry_bank = entry[2] if width >= 3 else 0
            if entry_bank == bank and base <= target < end_addr:
                out.append(target)
            addr += width
    return out


def region_trace(rom: Rom, bank: int, seeds: List[int],
                 addr_from: Optional[int] = None, addr_to: Optional[int] = None,
                 vectors: bool = True, discover: bool = False,
                 rounds: int = 3, tables=()):
    """Trace a bank, optionally growing the seed set from declared tables."""
    start, end, base = region_bounds(bank, addr_from, addr_to)

    seeds = list(dict.fromkeys(seeds))
    if vectors and base == 0:
        for vec in VECTOR_ADDRS:
            if vec not in seeds and rom.data[vec] != 0xFF:
                seeds.append(vec)

    trace = trace_region(rom.data, start, end, seeds=seeds, addr_base=base)

    # Entries of a declared jump table are routine entry points by definition.
    from gbdis.xrefs import probe
    added = []
    for target in table_targets(rom, tables, bank, base, base + (end - start)):
        if target in trace.code or target in seeds:
            continue
        if probe(rom.data, target, start, end, base).ok:
            seeds.append(target)
            added.append(target)
    if added:
        print(f"  {len(added)} entry point(s) from declared tables: "
              + ", ".join(f"${a:04X}" for a in added[:12])
              + (" ..." if len(added) > 12 else ""))
        trace = trace_region(rom.data, start, end, seeds=seeds, addr_base=base)

    xrefs: Dict[int, List[Xref]] = {}
    if not discover:
        return trace, xrefs

    for _ in range(rounds):
        accepted, xrefs, _reasons = discover_seeds(
            rom.data, start, end, base, trace.code, lo=base, hi=base + (end - start))
        if not accepted:
            break
        print(f"  discovered {len(accepted)} new entry point(s) from xrefs: "
              + ", ".join(f"${a:04X}" for a in accepted[:12])
              + (" ..." if len(accepted) > 12 else ""))
        seeds.extend(accepted)
        trace = trace_region(rom.data, start, end, seeds=seeds, addr_base=base)

    if not xrefs:
        xrefs = scan_xrefs(rom.data, base, base + (end - start))
    return trace, xrefs


def auto_annotations(xrefs: Dict[int, List[Xref]], trace, limit: int = 6) -> Dict[int, List[str]]:
    """Comment lines describing where each traced routine is called from."""
    out: Dict[int, List[str]] = {}
    for target, refs in xrefs.items():
        if target not in trace.code:
            continue
        lines = ["referenced from:"]
        for ref in refs[:limit]:
            mark = "" if ref.addr in trace.code else " (not traced)"
            lines.append(f"    {ref.kind:<8} bank {ref.bank}:${ref.addr:04X}{mark}")
        if len(refs) > limit:
            lines.append(f"    ... and {len(refs) - limit} more")
        out[target] = lines
    return out


def linear_listing(rom: Rom, bank: int, lo: int, hi: int) -> str:
    """Straight linear sweep of an address range, for eyeballing a code dump."""
    from gbdis.disasm import decode, format_insn

    out = []
    base = 0x0000 if bank == 0 else 0x4000
    addr = lo
    while addr < hi:
        offset = bank * BANK_SIZE + (addr - base)
        ins = decode(rom.data, offset, addr=addr)
        raw = " ".join(f"{b:02X}" for b in ins.raw)
        out.append(f"{addr:04X}  {raw:<12} {format_insn(ins):<30}")
        addr += max(1, ins.length)
    return "\n".join(out)


def describe(trace, bank: int) -> str:
    return (
        f"bank {bank}: code {trace.code_bytes} bytes "
        f"({trace.coverage * 100:.1f}% of region), "
        f"data {trace.data_bytes} bytes, "
        f"{len(trace.code)} instructions, "
        f"{len(trace.labels)} labels, "
        f"{len(trace.invalid)} invalid, "
        f"{len(trace.externals)} external targets"
    )


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--game", help="game config json (rom/symbols/annotations/regions)")
    ap.add_argument("--rom", help="path to the .gbc file")
    ap.add_argument("--info", action="store_true", help="print ROM header info and exit")
    ap.add_argument("--bank", type=lambda s: int(s, 0), help="bank number to disassemble")
    ap.add_argument("--all", action="store_true", help="disassemble every region in the game config")
    ap.add_argument("--out", help="write .asm here (default: alongside the game config)")
    ap.add_argument("--listing", action="store_true", help="print a listing to stdout")
    ap.add_argument("--from", dest="addr_from", type=lambda s: int(s, 0))
    ap.add_argument("--to", dest="addr_to", type=lambda s: int(s, 0))
    ap.add_argument("--seeds", default=None,
                    help="comma separated CPU addresses to start tracing from")
    ap.add_argument("--no-vectors", action="store_true",
                    help="do not seed the RST/interrupt vectors")
    ap.add_argument("--discover", action="store_true",
                    help="grow the seed set from a ROM-wide xref scan (very noisy: "
                         "vet the candidates with tools/xref_report.py first)")
    ap.add_argument("--no-comments", action="store_true",
                    help="do not emit automatic xref comments")
    args = ap.parse_args(argv)

    game: Dict = load_json(args.game)
    game_dir = os.path.dirname(os.path.abspath(args.game)) if args.game else "."
    rom_path = args.rom or (os.path.join(game_dir, game["rom"]) if game.get("rom") else None)
    if not rom_path:
        ap.error("need --rom or a game config with a 'rom' field")

    rom = Rom.load(rom_path)

    if args.info:
        print("\n".join(banner(rom)))
        for line in rom.summary_lines():
            print(line)
        return 0

    symbols = load_json(os.path.join(game_dir, game["symbols"])) if game.get("symbols") else {}
    annotations = (load_json(os.path.join(game_dir, game["annotations"]))
                   if game.get("annotations") else {})

    regions = game.get("regions") or []
    if args.all:
        if not regions:
            ap.error("game config has no regions")
    elif args.bank is not None:
        seeds = ([_int(s) for s in args.seeds.split(",")] if args.seeds
                 else [_int(s) for s in (game.get("default_seeds") or ["0x0100"])])
        regions = [{"bank": args.bank, "seeds": seeds,
                    "out": args.out, "section": f"Bank {args.bank}"}]
    else:
        ap.error("choose --bank N, --all, or --info")

    for region in regions:
        bank = _int(region["bank"])
        seeds = [_int(s) for s in region.get("seeds", game.get("default_seeds", ["0x0100"]))]
        tables = region.get("tables", [])
        start, end, base = region_bounds(bank, args.addr_from, args.addr_to)
        trace, xrefs = region_trace(rom, bank, seeds, args.addr_from, args.addr_to,
                                    vectors=not args.no_vectors,
                                    discover=args.discover,
                                    tables=tables)
        print(describe(trace, bank))

        if args.listing:
            lo = args.addr_from if args.addr_from is not None else base
            hi = args.addr_to if args.addr_to is not None else base + (end - start)
            print(linear_listing(rom, bank, lo, hi))

        out_path = region.get("out")
        if out_path and not args.listing:
            if not os.path.isabs(out_path):
                out_path = os.path.join(game_dir, out_path)
            merged = dict(auto_annotations(xrefs, trace)) if not args.no_comments else {}
            for key, value in annotations.items():
                addr = int(key, 16) if isinstance(key, str) else int(key)
                merged.setdefault(addr, [])
                merged[addr] = list(value) + merged[addr]

            text = emit_region(
                rom.data, trace,
                bank=bank,
                symbols=symbols,
                annotations=merged,
                tables=tables,
                section_name=region.get("section"),
                header_lines=region.get("header", []),
            )
            os.makedirs(os.path.dirname(out_path), exist_ok=True)
            with open(out_path, "w", encoding="utf-8") as fh:
                fh.write(text)
            print(f"wrote {out_path} ({len(text.splitlines())} lines)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
