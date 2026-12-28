"""Render a traced region of a ROM as an rgbasm-compatible `.asm` file."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional

from .disasm import Instruction, format_insn
from .trace import TraceResult

DEFAULT_DATA_PER_LINE = 8


@dataclass
class DataTable:
    """A span of data that is really a table of (address, bank) pairs.

    The commonest instance in this game is the `rst $08` far-call table: the
    byte stream is a run of little-endian 16-bit targets each followed by a ROM
    bank number, and the caller indexes it with A.
    """

    start: int
    end: int
    entry_bytes: int = 3
    comment: str = ""

def _hexbytes(raw: bytes) -> str:
    return " ".join(f"{b:02X}" for b in raw)


def _ascii_preview(raw: bytes) -> str:
    return "".join(chr(raw[i]) if 0x20 <= raw[i] < 0x7F else "." for i in range(len(raw)))


def _normalise_annotations(annotations: Optional[Dict[object, object]]) -> Dict[int, List[str]]:
    out: Dict[int, List[str]] = {}
    if not annotations:
        return out
    for key, value in annotations.items():
        addr = int(key, 16) if isinstance(key, str) else int(key)
        lines = [value] if isinstance(value, str) else list(value)
        out[addr] = lines
    return out


def _normalise_symbols(symbols: Optional[Dict[object, object]]) -> Dict[int, str]:
    out: Dict[int, str] = {}
    if not symbols:
        return out
    for key, value in symbols.items():
        addr = int(key, 16) if isinstance(key, str) else int(key)
        out[addr] = str(value)
    return out


def _parse_tables(tables: Optional[Iterable[object]]) -> List[DataTable]:
    out: List[DataTable] = []
    for spec in tables or []:
        if isinstance(spec, DataTable):
            out.append(spec)
            continue
        out.append(DataTable(
            start=int(spec["start"], 0) if isinstance(spec["start"], str) else int(spec["start"]),
            end=int(spec["end"], 0) if isinstance(spec["end"], str) else int(spec["end"]),
            entry_bytes=int(spec.get("entry_bytes", 3)),
            comment=spec.get("comment", ""),
        ))
    return sorted(out, key=lambda t: t.start)


def emit_region(
    rom_data: bytes,
    trace: TraceResult,
    *,
    bank: int,
    symbols: Optional[Dict[object, object]] = None,
    annotations: Optional[Dict[object, object]] = None,
    tables: Optional[Iterable[object]] = None,
    section_name: Optional[str] = None,
    header_lines: Iterable[str] = (),
    data_per_line: int = DEFAULT_DATA_PER_LINE,
) -> str:
    """Produce the assembly text for one traced region."""
    syms = _normalise_symbols(symbols)
    notes = _normalise_annotations(annotations)
    table_list = _parse_tables(tables)
    base = trace.addr_base
    region_end = base + (trace.end - trace.start)
    out: List[str] = []
    used_names: Dict[str, int] = {}

    def label_for(addr: int) -> str:
        name = syms.get(addr)
        if name is None:
            name = f"loc_{addr:04X}"
        if name in used_names:
            used_names[name] += 1
            return f"{name}_{used_names[name]}"
        used_names[name] = 1
        return name

    def rom_bytes(addr: int, length: int) -> bytes:
        start = trace.start + (addr - base)
        return rom_data[start:start + length]

    out.extend(f"; {line}" if line else ";" for line in header_lines)
    out.append("")
    if bank == 0:
        out.append(f'SECTION "{section_name or "Bank 0"}", ROM0')
    else:
        out.append(f'SECTION "{section_name or f"Bank {bank}"}", ROMX[$4000], BANK[{bank}]')
    out.append("")

    labels = set(trace.labels) | set(trace.block_starts) | set(syms)
    code_addrs = sorted(a for a in trace.code if base <= a < region_end)

    data_run: List[int] = []
    data_run_start = base
    data_run_labelled = False

    def flush_data(end_addr: int) -> None:
        nonlocal data_run, data_run_labelled
        if not data_run:
            return
        out.append("")
        out.append(f"; data ${data_run_start:04X}-${end_addr - 1:04X} ({len(data_run)} bytes)")
        if not data_run_labelled:
            out.append(f"{label_for(data_run_start)}:")
        for i in range(0, len(data_run), data_per_line):
            chunk = bytes(data_run[i:i + data_per_line])
            body = ", ".join(f"${b:02X}" for b in chunk)
            out.append(f"    db {body}".ljust(48) + f"; |{_ascii_preview(chunk)}|")
        data_run = []
        data_run_labelled = False

    def emit_table(table: DataTable) -> None:
        out.append("")
        if table.comment:
            out.append(f"; {table.comment}")
        out.append(f"; table ${table.start:04X}-${table.end - 1:04X}, "
                   f"{table.entry_bytes} byte entries")
        out.append(f"{label_for(table.start)}:")
        addr = table.start
        index = 0
        while addr < table.end:
            if addr + table.entry_bytes > table.end:
                # trailing bytes that do not fill an entry
                chunk = rom_bytes(addr, table.end - addr)
                body = ", ".join(f"${b:02X}" for b in chunk)
                out.append(f"    db {body}".ljust(40) + f"; ${addr:04X}: trailing bytes")
                break
            entry = rom_bytes(addr, table.entry_bytes)
            target = entry[0] | (entry[1] << 8)
            entry_bank = entry[2] if table.entry_bytes >= 3 else 0
            note = ""
            if target in syms:
                note = f" -> {syms[target]}"
            elif target in trace.code:
                note = " -> traced"
            body = ", ".join(f"${b:02X}" for b in entry)
            out.append(f"    db {body}".ljust(40)
                       + f"; ${addr:04X} [{index:2d}] ${target:04X} bank {entry_bank}{note}")
            addr += table.entry_bytes
            index += 1

    def table_at(addr: int) -> Optional[DataTable]:
        for table in table_list:
            if table.start <= addr < table.end:
                return table
        return None

    addr = base
    pending_code = list(code_addrs)
    code_set = set(code_addrs)

    while addr < region_end:
        table = table_at(addr)
        if table is not None:
            flush_data(addr)
            if addr in labels:
                out.append("")
            emit_table(table)
            addr = table.end
            continue

        while pending_code and pending_code[0] < addr:
            pending_code.pop(0)   # overlapping decode: keep the first one

        if addr in code_set and trace.code[addr].addr == addr and (
                not pending_code or pending_code[0] == addr):
            flush_data(addr)
            if addr in labels:
                out.append("")
                out.append(f"{label_for(addr)}:")
            for note in notes.get(addr, []):
                out.append(f"; {note}" if note else ";")
            ins: Instruction = trace.code[addr]
            text = format_insn(ins) if not ins.is_illegal else f"db ${ins.raw[0]:02X}"
            comment = f"${addr:04X}: {_hexbytes(ins.raw)}"
            out.append(f"    {text}".ljust(40) + f"; {comment}")
            addr = ins.end
            pending_code.pop(0)
            continue

        # A named address always starts a fresh data block, so hand-written
        # symbols (header fields, table bases, ...) get their own label.
        if addr in syms:
            flush_data(addr)
            out.append("")
            out.append(f"{label_for(addr)}:")
            for note in notes.get(addr, []):
                out.append(f"; {note}" if note else ";")
            data_run_start = addr
            data_run_labelled = True

        # plain data byte
        if not data_run:
            data_run_start = addr
        data_run.append(rom_bytes(addr, 1)[0])
        addr += 1

    flush_data(region_end)
    out.append("")
    return "\n".join(out) + "\n"
