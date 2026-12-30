#!/usr/bin/env python3
"""
Recursive-traversal SM83 disassembler for Harvest Moon GBC — stdlib only, offline.

Unlike a linear sweep (which desyncs the moment it hits a data table), this
traces control flow from known entry points (reset vectors, interrupt vectors,
RST dispatch tables) and marks only bytes that are actually executed as code.
Everything else is emitted as data (DB rows), so the listing is always in sync.

Bank model
----------
  bank 0      : $0000-$3FFF  (fixed)
  bank N (N>0): $4000-$7FFF  (switchable window)

A 16-bit jump/call target below $4000 is bank 0. A target in $4000-$7FFF is
the *currently mapped* bank: inside bank N it is bank N; inside bank 0 it is
ambiguous and is recorded as an external "window" reference.

RST $00 / RST $08
-----------------
These are the game's banked-call conventions:
  RST $00 -> $2160 : jump through an inline table of 2-byte addresses
  RST $08 -> $216C : call through an inline table of 3-byte entries (addr lo,
                     addr hi, bank). The table sits immediately after the RST
                     instruction (the CPU return address points at it).
Both tables are parsed and every entry is followed, which is how this tool
reaches code living in other banks.

Usage:
    python3 disasm.py <rom> --bank 0 --out listing.asm
    python3 disasm.py <rom> --bank 0            # prints to stdout
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from collections import deque

sys.path.insert(0, str(pathlib.Path(__file__).parent))
from sm83 import BANK_SIZE, disassemble_one, Instruction  # noqa: E402


# ---------------------------------------------------------------------------
# ROM access
# ---------------------------------------------------------------------------

class Rom:
    def __init__(self, data: bytes):
        self.data = data
        self.size = len(data)
        self.num_banks = max(1, len(data) // BANK_SIZE)

    def read_byte(self, bank: int, addr: int) -> int:
        if bank == 0:
            if not (0x0000 <= addr <= 0x3FFF):
                raise IndexError(f"bank 0 addr ${addr:04X}")
            off = addr
        else:
            if not (0x4000 <= addr <= 0x7FFF):
                raise IndexError(f"bank {bank} addr ${addr:04X}")
            off = bank * BANK_SIZE + (addr - 0x4000)
        if off >= self.size:
            raise IndexError(f"read past ROM: bank {bank} ${addr:04X}")
        return self.data[off]

    def read(self, bank: int, addr: int, n: int) -> bytes:
        return bytes(self.read_byte(bank, addr + i) for i in range(n))

    def window(self, bank: int, addr: int, n: int = 4) -> bytes:
        """Read up to n bytes, stopping at the end of the region."""
        out = bytearray()
        for i in range(n):
            try:
                out.append(self.read_byte(bank, addr + i))
            except IndexError:
                break
        return bytes(out)

    def region_bounds(self, bank: int) -> tuple[int, int]:
        return (0x0000, 0x3FFF) if bank == 0 else (0x4000, 0x7FFF)


# ---------------------------------------------------------------------------
# Target parsing
# ---------------------------------------------------------------------------

def parse_target(ins: Instruction) -> int | None:
    """Extract a 16-bit absolute target from a JP/CALL/JR operand string."""
    ops = ins.operands
    # strip condition prefix ("NZ, $1234")
    if "," in ops:
        ops = ops.split(",", 1)[1].strip()
    ops = ops.strip()
    if ops.startswith("$"):
        try:
            return int(ops[1:], 16)
        except ValueError:
            return None
    return None


def parse_jr_offset(ins: Instruction) -> int | None:
    ops = ins.operands
    if "," in ops:
        ops = ops.split(",", 1)[1].strip()
    if ops.startswith("$"):
        try:
            return int(ops[1:], 16)
        except ValueError:
            return None
    return None


def bank_of_target(bank: int, target: int) -> int | None:
    """Bank for a 16-bit target. None = switchable window, ambiguous from bank 0."""
    if target < 0x4000:
        return 0
    if target <= 0x7FFF:
        return bank if bank != 0 else None
    return None


# ---------------------------------------------------------------------------
# Traversal
# ---------------------------------------------------------------------------

class TraceResult:
    def __init__(self):
        self.code: dict[int, Instruction] = {}     # addr -> Instruction (per bank)
        self.labels: set[int] = set()              # addresses that are jump/call targets
        # (from_bank, from_addr, target_bank, target); target_bank None = switchable window
        self.extern: list[tuple[int, int, int | None, int]] = []
        self.tables: list[tuple[int, int, str]] = []  # (addr, count, kind) data tables
        self.island_addrs: set[int] = set()           # addrs found by code-island detection


def _table_entries(rom: Rom, bank: int, addr: int, size: int, limit: int = 0x200):
    """Read consecutive table entries of `size` bytes.

    Stops at $FF fill, at the region end, or at the first entry that cannot be
    valid (address outside $0000-$7FFF, or bank >= ROM bank count). That last
    check is what keeps a dispatch table from swallowing the code after it.
    """
    entries = []
    a = addr
    for _ in range(limit):
        try:
            raw = rom.read(bank, a, size)
        except IndexError:
            break
        if len(raw) < size:
            break
        if raw == b"\xFF" * size:
            break
        if size == 3:
            tgt = raw[0] | (raw[1] << 8)
            tb = raw[2]
            if tgt >= 0x8000 or tb >= rom.num_banks:
                break
        elif size == 2:
            tgt = raw[0] | (raw[1] << 8)
            # RST $00 tables are intra-bank jump tables; a target far from the
            # table means we have run off the end into following code.
            if tgt >= 0x8000 or abs(tgt - addr) > 0x2000:
                break
        entries.append((a, raw))
        a += size
    return entries


def trace(rom: Rom, bank: int, seeds: list[int], max_ins: int = 200000) -> TraceResult:
    res = TraceResult()
    lo, hi = rom.region_bounds(bank)
    seen: set[int] = set()
    queue: deque[int] = deque(seeds)
    # avoid seeding outside region
    queue = deque(a for a in seeds if lo <= a <= hi)

    while queue and len(res.code) < max_ins:
        addr = queue.popleft()
        if addr in seen:
            continue
        if not (lo <= addr <= hi):
            continue
        seen.add(addr)
        try:
            window = rom.window(bank, addr, 4)
            ins = disassemble_one(window, 0, addr)
        except (IndexError, ValueError):
            continue
        res.code[addr] = ins
        nxt = addr + ins.length
        mn = ins.mnemonic
        ops = ins.operands

        def enqueue(target_bank: int | None, target: int):
            if target_bank is None:
                # $4000-$7FFF target from bank 0: the mapped bank is unknown
                res.extern.append((bank, addr, None, target))
                return
            if target_bank == bank:
                if lo <= target <= hi:
                    res.labels.add(target)
                    queue.append(target)
            else:
                res.extern.append((bank, addr, target_bank, target))

        if mn == "RST" and ops in ("$00", "$08"):
            # inline dispatch table immediately after the RST
            tbl_addr = nxt
            if ops == "$00":
                entries = _table_entries(rom, bank, tbl_addr, 2)
                kind = "RST00_jump_table"
                for off, raw in entries:
                    tgt = raw[0] | (raw[1] << 8)
                    enqueue(bank_of_target(bank, tgt), tgt)
            else:
                entries = _table_entries(rom, bank, tbl_addr, 3)
                kind = "RST08_call_table"
                for off, raw in entries:
                    tgt = raw[0] | (raw[1] << 8)
                    tbank = raw[2]
                    if tbank >= rom.num_banks:
                        continue
                    enqueue(tbank, tgt)
            if entries:
                res.tables.append((tbl_addr, len(entries), kind))
                # mark table bytes as data: they are not executed
                end = entries[-1][0] + (2 if ops == "$00" else 3)
                for d in range(tbl_addr, end):
                    res.code.pop(d, None)
            # RST routines do not fall through
            continue

        if mn == "JP":
            if ops == "(HL)":
                continue
            tgt = parse_target(ins)
            if tgt is None:
                continue
            enqueue(bank_of_target(bank, tgt), tgt)
            if ops.startswith("NZ") or ops.startswith("Z") or ops.startswith("NC") or ops.startswith("C"):
                queue.append(nxt)  # conditional: fall through
            continue  # unconditional JP: no fall-through

        if mn == "JR":
            # operands hold the resolved absolute target; the raw byte is the
            # signed offset from the next instruction.
            if len(ins.raw) < 2:
                continue
            rel = ins.raw[1]
            rel = rel - 256 if rel >= 128 else rel
            dest = (nxt + rel) & 0xFFFF
            enqueue(bank_of_target(bank, dest), dest)
            if ops.startswith("NZ") or ops.startswith("Z") or ops.startswith("NC") or ops.startswith("C"):
                queue.append(nxt)  # conditional: fall through
            # unconditional JR: no fall-through
            continue

        if mn == "CALL":
            tgt = parse_target(ins)
            if tgt is not None:
                enqueue(bank_of_target(bank, tgt), tgt)
            queue.append(nxt)
            continue

        if mn in ("RET", "RETI"):
            # conditional RET (RET NZ/Z/NC/C) falls through when not taken
            if ops.startswith("NZ") or ops.startswith("Z") or ops.startswith("NC") or ops.startswith("C"):
                queue.append(nxt)
            continue

        if mn in ("HALT", "STOP"):
            queue.append(nxt)
            continue

        # default: fall through
        queue.append(nxt)

    return res


def _try_sweep(rom: Rom, bank: int, start: int, end: int):
    """Linear-sweep a region; return (instructions, tables) only if it decodes
    cleanly (no invalid opcodes, exact coverage, ends on a control transfer).

    Inline RST $00 / RST $08 dispatch tables are skipped as data (not decoded
    as code) and reported, so code after a table stays in sync.
    """
    ins_list: list[Instruction] = []
    tables: list[tuple[int, int, str]] = []
    a = start
    while a < end:
        try:
            ins = disassemble_one(rom.window(bank, a, 4), 0, a)
        except (IndexError, ValueError):
            return None
        if ins.mnemonic == "DB":
            return None
        ins_list.append(ins)
        if ins.mnemonic == "RST" and ins.operands in ("$00", "$08"):
            size = 2 if ins.operands == "$00" else 3
            tbl_addr = a + ins.length
            entries = _table_entries(rom, bank, tbl_addr, size)
            if entries:
                kind = "RST00_jump_table" if size == 2 else "RST08_call_table"
                tables.append((tbl_addr, len(entries), kind))
                a = entries[-1][0] + size
                continue
        a += ins.length
    if a != end or not ins_list:
        return None
    if ins_list[-1].mnemonic not in ("RET", "RETI", "JP", "JR", "HALT", "STOP"):
        return None
    return ins_list, tables


def find_islands(rom: Rom, bank: int, code: dict[int, Instruction]):
    """Find untraced regions that decode as clean code (reached only via
    indirect calls / function pointers, so the recursive trace cannot see them).

    Returns (islands, tables): islands maps addr -> Instruction; tables is a
    list of (addr, count, kind) for dispatch tables found inside islands.
    """
    lo, hi = rom.region_bounds(bank)
    islands: dict[int, Instruction] = {}
    tables: list[tuple[int, int, str]] = []
    a = lo
    while a <= hi:
        if a in code:
            a += 1
            continue
        s = a
        while a <= hi and a not in code:
            a += 1
        e = a
        if e - s >= 8:
            swept = _try_sweep(rom, bank, s, e)
            if swept:
                ins_list, tbls = swept
                for ins in ins_list:
                    islands[ins.addr] = ins
                tables.extend(tbls)
    return islands, tables


def trace_all(rom: Rom, bank0_seeds: list[int], max_rounds: int = 60):
    """Iterate per-bank traces until the cross-bank call graph stops growing.

    Returns (results, seeds): results[bank] = TraceResult, seeds[bank] = seed list.
    """
    seeds: dict[int, list[int]] = {b: [] for b in range(rom.num_banks)}
    seeds[0] = list(bank0_seeds)
    results: dict[int, TraceResult] = {}
    for _ in range(max_rounds):
        changed = False
        for bank in range(rom.num_banks):
            if not seeds[bank]:
                continue
            res = trace(rom, bank, seeds[bank])
            results[bank] = res
            for fb, fa, tb, t in res.extern:
                if tb is not None and tb != fb and t not in seeds[tb]:
                    seeds[tb].append(t)
                    changed = True
        if not changed:
            break
    for bank in range(rom.num_banks):
        if bank not in results and seeds[bank]:
            results[bank] = trace(rom, bank, seeds[bank])
    # code islands: regions the control-flow trace cannot reach
    for bank, res in results.items():
        islands, itables = find_islands(rom, bank, res.code)
        res.island_addrs = set(islands.keys())
        for a, ins in islands.items():
            res.code[a] = ins
        res.tables.extend(itables)
    return results, seeds


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------

def render(rom: Rom, bank: int, res: TraceResult, symbols: dict[int, str],
           header_note: str = "", data_hints: dict[int, tuple[int, str]] | None = None,
           hw_names: dict[int, str] | None = None) -> str:
    lo, hi = rom.region_bounds(bank)
    code = res.code
    labels = res.labels
    data_hints = data_hints or {}
    hw_names = hw_names or {}
    out: list[str] = []

    out.append("; " + "=" * 74)
    out.append(f"; Bank {bank}  (${lo:04X}-${hi:04X})")
    if header_note:
        out.append(f"; {header_note}")
    out.append("; Generated by disasm.py (recursive traversal) — do not edit by hand.")
    out.append("; " + "=" * 74)
    out.append("")

    # group code addresses into runs so we can label block boundaries
    addr = lo
    prev_island = False
    while addr <= hi:
        if addr in code:
            ins = code[addr]
            is_isl = addr in res.island_addrs
            if is_isl and not prev_island:
                out.append("; --- code island (reached via indirect/function-pointer call) ---")
            prev_island = is_isl
            label = symbols.get(addr, "")
            if not label and addr in labels:
                label = f"loc_{addr:04X}"
            if label:
                out.append(f"{label}:")
            line = f"  {ins.addr:04X}: {ins.bytes_str():<11} {ins.text}"
            if ins.comment:
                line += f"\t; {ins.comment}"
            # annotate absolute LD targets with hardware register names
            line = _annotate_hw(line, ins, hw_names)
            out.append(line)
            addr += ins.length
        else:
            # data run: gather consecutive bytes
            start = addr
            while addr <= hi and addr not in code:
                addr += 1
            end = addr  # exclusive
            if start in data_hints:
                size, kind = data_hints[start]
                end = min(hi + 1, start + size)
                out.extend(_render_table(rom, bank, start, size, kind, symbols, labels))
                addr = end
                out.append("")
                continue
            out.append(f"; data ${start:04X}-${end-1:04X} ({end-start} bytes)")
            for row in range(start, end, 16):
                chunk = rom.read(bank, row, min(16, end - row))
                hexs = ", ".join(f"${b:02X}" for b in chunk)
                asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
                out.append(f"  {row:04X}: DB {hexs:<47} ; {asc}")
            out.append("")
            prev_island = False
    return "\n".join(out) + "\n"


def _annotate_hw(line: str, ins: Instruction, hw_names: dict[int, str]) -> str:
    """Append `; <name>` when an instruction touches a known hardware address."""
    if not hw_names:
        return line
    ops = ins.operands
    if "$" not in ops:
        return line
    # absolute address operands
    for token in ops.replace(",", " ").split():
        if token.startswith("$"):
            try:
                v = int(token[1:], 16)
            except ValueError:
                continue
            name = hw_names.get(v)
            if name:
                return line + f"\t; {name}"
    return line


def _render_table(rom: Rom, bank: int, start: int, size: int, kind: str,
                  symbols: dict[int, str], labels: set[int]) -> list[str]:
    """Render a recognised data table (RST dispatch, jump table, etc.)."""
    lines: list[str] = []
    n = size
    if kind == "rst08":
        count = n // 3
        lines.append(f"; RST $08 banked-call table @ ${start:04X} ({count} entries: addr lo, addr hi, bank)")
        for i in range(count):
            a = start + i * 3
            raw = rom.read(bank, a, 3)
            if len(raw) < 3:
                break
            tgt = raw[0] | (raw[1] << 8)
            tb = raw[2]
            nm = symbols.get(tgt)
            extra = f"  ; {nm}" if nm else ""
            lines.append(f"  {a:04X}: DB ${raw[0]:02X}, ${raw[1]:02X}, ${raw[2]:02X}"
                         f"   ; [{i:02X}] -> ${tgt:04X} bank {tb}{extra}")
    elif kind == "rst00":
        count = n // 2
        lines.append(f"; RST $00 jump table @ ${start:04X} ({count} entries: addr lo, addr hi)")
        for i in range(count):
            a = start + i * 2
            raw = rom.read(bank, a, 2)
            if len(raw) < 2:
                break
            tgt = raw[0] | (raw[1] << 8)
            nm = symbols.get(tgt)
            extra = f"  ; {nm}" if nm else ""
            lines.append(f"  {a:04X}: DB ${raw[0]:02X}, ${raw[1]:02X}"
                         f"   ; [{i:02X}] -> ${tgt:04X}{extra}")
    else:
        lines.append(f"; {kind} @ ${start:04X} ({n} bytes)")
        for i in range(0, n, 16):
            chunk = rom.read(bank, start + i, min(16, n - i))
            hexs = ", ".join(f"${b:02X}" for b in chunk)
            asc = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
            lines.append(f"  {start+i:04X}: DB {hexs:<47} ; {asc}")
    return lines


# ---------------------------------------------------------------------------
# Curated symbols (bank 0)
# ---------------------------------------------------------------------------

# Well-established hardware registers (Pan Docs names).
HW_NAMES: dict[int, str] = {
    0x0000: "P1",
    0x0001: "SB",
    0x0002: "SC",
    0x0004: "DIV",
    0x0005: "TIMA",
    0x0006: "TMA",
    0x0007: "TAC",
    0x000F: "IF",
    0x0040: "LCDC",
    0x0041: "STAT",
    0x0042: "SCY",
    0x0043: "SCX",
    0x0044: "LY",
    0x0045: "LYC",
    0x0046: "DMA",
    0x0047: "BGP",
    0x0048: "OBP0",
    0x0049: "OBP1",
    0x004A: "WY",
    0x004B: "WX",
    0x00FF: "IE",
    0x4000: "MBC3_bank_lo",
    0x2000: "MBC3_ram_enable",
    0x2100: "MBC3_bank_hi",
    0x6000: "MBC3_ram_bank",
}

# Game-specific HRAM ($FF80-$FFFE) usage inferred from bank 0. Names are
# descriptive guesses, not yet verified against a datacube/symbol file.
HRAM_NAMES: dict[int, str] = {
    0x008A: "joy_state",
    0x008B: "joy_pressed",
    0x008C: "joy_prev",
    0x008D: "vblank_count",
    0x0095: "hram_95",
    0x0096: "hram_96",
    0x0097: "hram_97",
    0x0099: "oam_write_index",
    0x009D: "rng_state",       # indexed through the 256-byte s-box at $0B46
    0x009A: "hram_9a",
    0x009B: "oam_attr_flags",
    0x00A4: "far_bank",
    0x00A5: "far_bank_save",
    0x00A6: "mul_scratch_a6",
    0x00A7: "mul_scratch_a7",
    0x00A8: "mul_scratch_a8",
    0x00A9: "obj_record_id",   # object state echoed during hitbox checks (bank4)
    0x00AA: "obj_slot_index",  # interactable slot index 0-3 (bank4)
    0x00F0: "hram_f0",
    0x00F1: "hram_f1",
    0x00F2: "hram_f2",
    0x00F3: "hram_f3",
    0x00F4: "hram_f4",
    0x00F5: "hram_f5",
}

# Game-specific SRAM ($A000-$BFFF, cartridge RAM) names. The save image lives
# roughly in $B880-$BA55; the time/calendar counters are at $B880-$B885.
SRAM_NAMES: dict[int, str] = {
    0xB880: "time_subtick",
    0xB881: "time_tick2",
    0xB882: "time_hour",
    0xB883: "time_day",
    0xB884: "time_season",
    0xB885: "time_year",
    0xB912: "season_data_12",
    0xB913: "season_data_13",
    0xB914: "day_data_14",
    0xB915: "hour_data_15",
    0xB917: "hour_data_17",
    0xB918: "hour_data_18",
    0xB919: "day_data_19",
    0xB91A: "day_data_1a",
    0xBA40: "ba40_flag",
    0xBA41: "ba41_flag",
    0xBA10: "ba10_worktime",   # 16-bit accumulated day-elapsed (bank2 init adds)
    0xBA12: "channel_scratch", # 22-byte swap area; scratch[0] = slot type id 0-3
    0xBA1D: "timer_event_id",  # written when a slot countdown expires ($01/$06)
    0xBA1E: "timer_event_p1",  # param, armed as $3C
    0xBA1F: "timer_event_p2",
    0xB943: "b943_flag",
    0xB944: "b944_flag",
    0xB93D: "shipped_income",  # pending 16-bit credit; added into money, then zeroed
    0xB93E: "shipped_income_hi",
    0xB8FC: "misc_income",     # pending 16-bit credit applied at morning routine
    0xB8FD: "misc_income_hi",
    0xB9D7: "fishing_score",   # fishing minigame accumulator 0-99 (+10 catch, -10 miss)
    0xB9D9: "fishing_strikes", # consecutive misses 0-4 in the minigame (bank14 $46CF)
    0xB924: "b924_event",      # event result triple written at day-9 event (bank2 $4713)
    0xB9A1: "b9a1_state",      # hi/lo nibbles drive mode-3 branch selection
    0xB9A2: "b9a2_state",
    0xB9A7: "interact0_state", # 12-byte-stride records; byte0 $01/$FF = inactive
    0xB9B3: "interact1_state",
    0xB9BF: "interact2_state",
    0xB9CB: "interact3_state",
    0xB8DB: "obj_behavior",    # bank08 steering: chooses behavior branch (tentative)
    0xB8DB: "obj_behavior",    # bank08 steering: chooses behavior branch (tentative)
    0xB8EA: "game_phase",      # $2 = final evaluation phase (bank2 $4528)
    0xB8EB: "final_deadline",  # final-phase deadline day; $80 = none
    0xB89F: "weather_variant", # tile/table selector; copied to weather at morning
    0xB8A0: "weather_today",   # 0 clear, 1-3 rain/snow (auto-waters soil)
    0xB8A1: "contest_day",     # contest day armed at day 28 (RNG/30, bank2 $5C54)
    0xB8A2: "storm_day",       # typhoon scheduler: armed 9 (non-spring) / 29->next
    0xB89C: "b89c_flag",       # gates stamina/final checks (bank2 $44F7)
    0xB8EC: "global_gate",     # read in 21 banks, almost never written
    0xB8F8: "cycle_tbl_0",     # 3-entry table cycled by index $B8FB
    0xB8F9: "cycle_tbl_1",
    0xB8FA: "cycle_tbl_2",
    0xB8EF: "money",           # 24-bit little-endian; 500 G at new game
    0xB8F0: "money_mid",
    0xB8F1: "money_hi",
    0xB8FB: "cycle_idx",
    0xB88C: "b88c_flag",       # selects movement/option variant (bank33 $452B)
    0xB88D: "stamina_class",   # $01 tired / $11 ok; drives stamina system (tentative)
    0xB8EA: "stamina_gate",    # checked with stamina_class at map-mode start (tentative)
    0xBA43: "ba43_state",      # ==2 keeps stamina_class low (tentative)
    0xB89F: "event_day_a",     # seasonal-event scheduled days (see bank02 $46E4)
    0xB8A0: "event_day_b",
    0xB8A1: "event_day_c",
    0xB8A2: "event_day_d",     # $80 = idle; event fires when time_day == value
    0xBA08: "event_flag_08",
    0xBA09: "event_flag_09",
    0xBA0A: "event_flag_0a",
    0xBA0C: "event_flag_0c",   # bit7/bit6 tested by farm mode
    0xBA0D: "event_flag_0d",   # bit0 set by the day-9 event
    0xB90C: "map_width",       # map geometry triplet: width tiles (see bank01 $5A83)
    0xB90D: "map_off_hi",      # 16-bit offset used with map_width
    0xB90E: "map_off_lo",
    0xB949: "b949_rec0",       # records at stride $16: $B949/$B95F/$B975/$B98B
    0xB95F: "b949_rec1",
    0xB975: "b949_rec2",
    0xB98B: "b949_rec3",
    0xBA4F: "season_data_4f",
    0xBA50: "season_data_50",
    0xBA51: "season_data_51",
    0xBA52: "season_data_52",
    0xBA53: "day_data_53",
    0xBA54: "day_data_54",
}

# Game-specific WRAM ($C000-$DFFF) names observed in bank 0.
RAM_NAMES: dict[int, str] = {
    0xC000: "shadow_oam",      # 40 sprites x 4 bytes, DMA'd each VBlank
    0xC0A0: "wram_c0a0",
    0xC0A2: "wram_c0a2",
    0xC0A6: "boot_done",
    0xC0A7: "far_index",
    0xC0A8: "frame_lo",
    0xC0A9: "frame_hi",
    0xC0BA: "tick",
    0xC0BB: "boot_flag",
    0xC0BC: "boot_arg",
    0xC606: "player_x",        # 16-bit: $C606/$C607
    0xC607: "player_x_hi",
    0xC608: "player_y",        # 16-bit: $C608/$C609
    0xC609: "player_y_hi",
    0xC60A: "player_scr_x",
    0xC60B: "player_scr_y",
    0xC60D: "player_facing",
    0xC806: "camera_x",        # 16-bit: player_x - $60 (bank33 $5522)
    0xC807: "camera_x_hi",
    0xC808: "camera_y",        # 16-bit
    0xC809: "camera_y_hi",
    0xC7A0: "obj_target_active", # object-AI scratch: 0 = no steering target
    0xC7A6: "obj_target_x",    # 16-bit steering target X (bank08 $5A38)
    0xC7A7: "obj_target_x_hi",
    0xC7A8: "obj_target_y",
    0xC7A9: "obj_target_y_hi",
    0xC90D: "scene_gate",      # nonzero while a scene/effect is running (tentative)
    0xC90F: "stamina_return_mode", # collapse path: copied into $CB50 (tentative)
    0xC910: "stamina_b",       # armed $05/$01/$00 alongside stamina_hours (tentative)
    0xC911: "stamina_hours",   # work-hours left today; init $18/$13; 0 = collapse (tentative)
    0xC912: "scene_state",     # top-level scene/effect id ($08 common; $60/$3C/$40/$10 effect ids) (tentative)
    0xC600: "object_pool",     # 24 records x 32 bytes
    0xCB59: "obj_field_0e",
    0xCB4B: "obj_field_10",
    0xCB33: "interact_state",   # farm A-press interaction sub-state (bank2 $5913)
    0xCB8D: "last_counter_used", # id of the counter consume_random_counter hit
    0xCB90: "daily_request",    # scheduled request id armed at fixed hours
    0xCB73: "fade_countdown",   # screen fade counter (bank2 $5356)
    0xCB76: "grass_var_active",
    0xCB77: "grass_var_idx",
    0xCB78: "grass_var_req",
    0xCB4E: "cb4e_gate",
    0xCB4F: "scene_transition", # $1D while a mode change is in progress (tentative)
    0xCB50: "mode_override",    # next mode delta written by collapse/event paths (tentative)
    0xCB62: "timer_slot_index", # round-robin 0-3: which 22-byte slot runs this frame
    0xCC2A: "slot_swap_scratch", # 32-byte swap target for object-pool records
    0xCC24: "active_slot",      # $FF = idle; else index of slot with running timer
    0xCC25: "slot_countdown",   # decremented by slot_timer_tick; 0 = finished
    0xC500: "tile_stream_buf",
    0xCB4C: "cb4c",
    0xCB52: "cb52",
    0xCB53: "cb53",
    0xCB54: "cb54",
    0xCB55: "cb55",
    0xCB56: "cb56",
    0xCB57: "cb57",
    0xCB58: "cb58",
    0xCB5D: "cb5d",
    0xCB5E: "cb5e",
    0xCB5F: "cb5f",
    0xCB75: "cb75",
    0xCBEE: "cbee",
    0xCBEF: "cbef",
    0xCBF0: "cbf0",
    0xCBF1: "cbf1",
    0xCBF2: "cbf2",
    0xCBF3: "cbf3",
    0xCBF4: "cbf4",
    0xCBF5: "cbf5",
    0xCC1B: "cc1b",
    0xCCCA: "money_scratch",   # 3-byte copy of money for decimal conversion
    0xCCCD: "money_digits",    # decimal digit bytes from money_to_digits
    0xCC16: "menu_state",
    0xCC17: "menu_cursor",     # selection index (x8 into page table bank03 $4380)
    0xCC18: "menu_field_18",
    0xCC19: "menu_field_19",
    0xCC1A: "menu_field_1a",
    0xDD00: "dd00",
    0xD397: "sound_mask",
    0xD3A0: "sound_key_lo",
    0xD3A1: "sound_key_hi",
    0xD3A2: "sound_key_state",
    0xD3A3: "sound_seq",
    0xD3A4: "sound_bank?",
    0xD39D: "sound_idx",
    0xD39E: "sound_cur",
    0xDFF7: "boot_magic",
}

# Merge hardware + game HRAM/WRAM/SRAM names for annotation.
ALL_HW_NAMES = {**HW_NAMES, **HRAM_NAMES, **RAM_NAMES, **SRAM_NAMES}

BANK0_SYMBOLS: dict[int, str] = {
    0x0000: "rst_00",       # RST $00 vector -> $2160 jump-table dispatcher
    0x0008: "rst_08",       # RST $08 vector -> $216C call-table dispatcher
    0x0010: "rst_10",
    0x0018: "rst_18",
    0x0020: "rst_20",
    0x0028: "rst_28",
    0x0030: "rst_30",
    0x0038: "rst_38",       # HL += A helper
    0x0040: "vblank",       # VBlank interrupt
    0x0048: "stat",         # STAT interrupt
    0x0050: "timer",        # Timer interrupt
    0x0058: "serial",       # Serial interrupt
    0x0060: "joypad",       # Joypad interrupt
    0x0061: "joypad_read",  # manual joypad read (called from boot)
    0x0100: "header_entry",
    0x0150: "entry",
    0x0278: "boot_dispatch",
    0x2160: "rst00_dispatch",   # jump via inline 2-byte table
    0x216C: "rst08_dispatch",   # call via inline 3-byte (addr,bank) table
    0x217F: "far_call",         # bank-switch trampoline: A=bank, HL=addr
    0x2194: "far_call_jump",
    0x2195: "read_joypad",
    0x2242: "install_oam_dma_stub",  # copies 10-byte DMA routine ($2250) to HRAM $FF80
    0x225A: "wait_vbl",
    0x2273: "set_lcdc",
    0x2279: "set_ie",
    0x2282: "memset",           # HL=ptr, BC=len, fills with 0
    0x228A: "clear_wram_9BFF",
    0x229E: "clear_wram_9FFF",
    0x22AD: "decode_tile_stream",
    0x22D9: "tile_stream_done",
    0x22F8: "copy_mem",
    0x22FF: "copy_mem_bc",
    0x2308: "copy_mem_bank",
    0x231D: "copy_mem_bank2",
    0x2334: "copy_mem_rle",
    0x23E9: "sgb_send_packets",
    0x2424: "delay",
    0x2430: "sgb_detect",
    0x2527: "sound_init",
    0x2569: "sound_set",
    0x263A: "sound_update",
    0x25C5: "sound_far",
    0x25CE: "sound_load",
    0x04C7: "vblank_handler",
    0x055C: "vblank_exit",
    0x0561: "vblank_counter_tick",
    0x056C: "mode_dispatch",
    0x0673: "time_tick",
    0x070B: "set_hour_data",
    0x07AB: "set_day_data",
    0x08B7: "set_season_data",
    0x09C9: "div_hl_a",
    0x0A19: "mul_bc_a",
    0x0A2D: "apply_scroll_window",
    0x0A3E: "lookup_u16_table",
    0x0A47: "lookup_u24_table",
    0x0A55: "apply_palettes",
    0x0A62: "copy_tilemap_rows",
    0x0A69: "copy_tilemap_row",
    0x0A78: "copy_map_stream",
    0x0B0E: "rng_mix_9c",       # per-frame: $FF9C = $FF9C*5 + $11
    0x0B1D: "rng_draw_9c",      # $FF9C = sbox[$FF9C] + (frame_count | 1)
    0x0B37: "rng_sbox_ff9d",    # $FF9D = sbox[$FF9D] (256-byte table at $0B46)
    0x19F7: "stat_spend_level", # $B8ED -= B; per-level table $1ABA[$B904*4]
    0x1AE6: "stat_add_clamped", # $B8ED += B, clamped to max $B8EE
    0x1AFE: "stat_gain_event",  # via $CB8D 1/3/5 -> stat +30/20
    0x0D22: "load_save_header",
    0x0D90: "save_slot_time_sram",  # $C902-$C905 -> SRAM $B886-$B889
    0x20DE: "build_oam_sprite",     # HL=template, B/C=tile offsets -> shadow OAM
    0x2D67: "update_object_pool",   # 24 objects x 32 bytes at $C600
    0x2DA4: "object_type_dispatch", # RST08 per-type update via table $2DA7
    0x2DF2: "update_object_attrs",
    0x33C4: "frame_input_tick",    # countdown $CD26; latch joypad into $CD24
    0x36F4: "scene_state_step",     # tentative: runs state from banked table $3421
    0x3CF8: "dialog_frame_update",  # tentative: $CB52/$CB56/$CB57 dialog state
    0x0C46: "mul_step_8x16",
    0x0B37: "rng_sbox_step",        # $FF9D = rng_table[$FF9D]
    0x0C98: "mul_16x16",
    0x0CBB: "add_16_hl",
    0x0CCE: "add_bc_hl16",          # 16-bit add used to move player position
    0x0CD5: "rtc_reset",            # clears MBC3 RTC registers ($08-$0C)
    0x323D: "clear_shadow_oam",     # fills $C000-$C09F with 0
    0x3268: "money_to_digits",      # 24-bit $B8EF-$B8F1 -> decimal at $CCCD+
}


BANK0_SEEDS = [0x0000, 0x0008, 0x0010, 0x0018, 0x0020, 0x0028, 0x0030, 0x0038,
               0x0040, 0x0048, 0x0050, 0x0058, 0x0060, 0x0061, 0x0100, 0x0150]


# Symbols for non-zero banks (mode-dispatch handlers etc.)
BANK_SYMBOLS: dict[int, dict[int, str]] = {
    1: {0x41E2: "mode01_handler", 0x4A92: "player_walk_probe",
        0x7821: "daily_schedule_arm",   # arms $CB90 at fixed hours
        0x78E7: "daily_request_run",    # runs the pending $CB90 request
        0x79ED: "delayed_action_run"},  # executes queued $B88C action after $CBF6 delay
    35: {0x4001: "slot_screen_init"},  # paired mode hosting the 4-slot timers
    8: {0x5A38: "obj_type05_follow"},   # steering toward $C7A6/$C7A8 target
    9: {0x4754: "draw_money_hud", 0x4794: "draw_money_digit"},
    2: {0x52A0: "mode02_handler", 0x42B8: "draw_date_hud",
        0x4001: "farm_screen_init", 0x41DC: "copy_tile_block",
        0x4464: "time_catchup_newyear", 0x44D5: "day_tick_reset6",
        0x44F7: "final_phase_check", 0x4533: "newyear_stamina_reset",
        0x46E4: "season_event_step",
        0x4742: "season_event_step2", 0x5356: "fade_update",
        0x5C27: "arm_random_event_days",
        0x5913: "farm_interact_dispatch", 0x5E51: "grass_variant_step",
        0x5FC1: "consume_random_counter",
        0x4EE1: "sram_field_scan",      # daily pass over SRAM $A000-$B87F
        0x4F68: "field_record_growth"},  # advances crop stage hi $11/$12
    3: {0x4128: "mode03_handler",
        0x4186: "slot_dispatch",      # LD A,($CB62); RST $00 -> 4 slot handlers
        0x4195: "slot0_step", 0x41D1: "slot1_step",
        0x420D: "slot2_step", 0x4249: "slot3_step",
        0x6702: "slot_timer_tick", 0x68E6: "slot_finish"},
    4: {0x4121: "mode04_handler", 0x4752: "obj_hitbox_check",
        0x4889: "obj_near_flag_set"},
    5: {0x40C8: "mode05_handler"},
    6: {0x40B9: "mode06_handler", 0x40C5: "mode06_body"},
    9: {0x40C6: "mode13_handler", 0x40D2: "mode13_body"},
    14: {0x4140: "mode08_handler", 0x55DB: "mode09_handler",
         0x5BED: "mode0A_handler", 0x6296: "mode0B_handler",
         0x6792: "mode0C_handler"},
    15: {0x6480: "mode0F_handler"},
    16: {0x5067: "mode0D_handler", 0x507B: "mode0E_handler"},
    29: {0x40A4: "mode10_handler", 0x4458: "mode11_handler",
         0x47E2: "mode12_handler", 0x533D: "mode1C_handler",
         0x4113: "mode29_common"},
    61: {0x51D9: "new_game_init_save", 0x4C88: "shop_slot_lookup"},
}


def symbols_for(bank: int) -> dict[int, str]:
    if bank == 0:
        return BANK0_SYMBOLS
    return BANK_SYMBOLS.get(bank, {})


def render_bank(rom: Rom, bank: int, res: TraceResult, syms: dict[int, str],
                out_path: str | None) -> str:
    data_hints: dict[int, tuple[int, str]] = {}
    for tbl_addr, count, kind in res.tables:
        if kind == "RST08_call_table":
            data_hints[tbl_addr] = (count * 3, "rst08")
        elif kind == "RST00_jump_table":
            data_hints[tbl_addr] = (count * 2, "rst00")
    text = render(rom, bank, res, syms,
                  header_note="recursive traversal from reset/interrupt vectors and far-call tables",
                  data_hints=data_hints, hw_names=ALL_HW_NAMES)
    if out_path:
        pathlib.Path(out_path).write_text(text)
    return text


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rom")
    ap.add_argument("--bank", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--all", action="store_true", help="trace every bank reachable via far calls")
    ap.add_argument("--outdir", default=None, help="directory for per-bank listings with --all")
    ap.add_argument("--out", default=None)
    args = ap.parse_args()

    rom = Rom(pathlib.Path(args.rom).read_bytes())

    if args.all:
        results, seeds = trace_all(rom, BANK0_SEEDS)
        outdir = pathlib.Path(args.outdir) if args.outdir else pathlib.Path(".")
        outdir.mkdir(parents=True, exist_ok=True)
        total = 0
        for bank in sorted(results):
            res = results[bank]
            syms = symbols_for(bank)
            path = outdir / f"bank{bank:02d}.asm"
            render_bank(rom, bank, res, syms, str(path))
            total += len(res.code)
            print(f"bank {bank:02d}: {len(res.code):5d} ins  {len(res.labels):4d} labels  "
                  f"{len(res.extern):4d} extern  -> {path}")
        print(f"total: {total} instructions across {len(results)} banks")
        return

    lo, hi = rom.region_bounds(args.bank)
    seeds = BANK0_SEEDS if args.bank == 0 else [lo]
    res = trace(rom, args.bank, seeds)
    syms = symbols_for(bank=args.bank)
    text = render_bank(rom, args.bank, res, syms, args.out)
    if args.out:
        print(f"wrote {args.out}: {len(res.code)} instructions, "
              f"{len(res.labels)} labels, {len(res.extern)} external refs")
    else:
        sys.stdout.write(text)


if __name__ == "__main__":
    main()
