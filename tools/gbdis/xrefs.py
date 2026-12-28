"""Cross-reference discovery.

Code in the fixed bank ($0000-$3FFF) is reachable from *any* ROM bank with a
plain ``call``/``jp``, so tracing the fixed bank alone finds only a fraction of
it.  This module does the opposite direction of the usual search: it scans the
whole ROM for ``call``/``jp``/``jr``-style references that point into a given
address range, and reports where each one was seen.

That is a heuristic - a 16-bit immediate inside tile data can look exactly like
a ``call`` - so every candidate is passed through :func:`probe`, which checks
that the target decodes as a plausible routine (terminates in a return or a
tail call, no unused opcodes, no overlap with instructions we already know).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Set, Tuple

from .disasm import Instruction, decode


# Opcodes that take a 16-bit absolute target in the low half of the ROM.
#   C3 jp a16      C2/CA/D2/DA jp cc,a16      CD call a16     C4/CC/D4/DC call cc,a16
ABS_TARGET_OPS: Dict[int, str] = {
    0xC3: "jp",
    0xC2: "jp nz",
    0xCA: "jp z",
    0xD2: "jp nc",
    0xDA: "jp c",
    0xCD: "call",
    0xC4: "call nz",
    0xCC: "call z",
    0xD4: "call nc",
    0xDC: "call c",
}


@dataclass
class Xref:
    target: int
    bank: int
    addr: int      # CPU address of the referencing opcode
    kind: str      # "jp", "call", "jp nz", ...

    def __str__(self) -> str:
        return f"bank {self.bank}:${self.addr:04X} {self.kind}"


def cpu_addr(bank: int, offset: int) -> int:
    """CPU address of a file offset inside a ROM image."""
    if bank == 0:
        return offset
    return 0x4000 + (offset - bank * 0x4000)


def scan_xrefs(rom_data: bytes, lo: int, hi: int) -> Dict[int, List[Xref]]:
    """All references anywhere in the ROM whose target is in ``[lo, hi)``.

    Only the fixed bank can legitimately be referenced from anywhere; for the
    switchable window the target depends on which bank is mapped, which needs
    bank-switch analysis (not implemented yet), so callers should keep ``hi``
    at or below $4000.
    """
    out: Dict[int, List[Xref]] = {}
    bank_size = 0x4000
    for bank in range(len(rom_data) // bank_size):
        base = bank * bank_size
        for offset in range(base, base + bank_size - 2):
            kind = ABS_TARGET_OPS.get(rom_data[offset])
            if kind is None:
                continue
            target = rom_data[offset + 1] | (rom_data[offset + 2] << 8)
            if not (lo <= target < hi):
                continue
            out.setdefault(target, []).append(
                Xref(target=target, bank=bank, addr=cpu_addr(bank, offset), kind=kind)
            )
    for refs in out.values():
        refs.sort(key=lambda r: (r.bank, r.addr))
    return out


@dataclass
class ProbeResult:
    ok: bool
    reason: str
    instructions: int = 0
    length: int = 0
    ends_at: Optional[int] = None


def probe(
    rom_data: bytes,
    addr: int,
    start: int,
    end: int,
    addr_base: int = 0,
    known_interior: Optional[Set[int]] = None,
    max_instructions: int = 400,
) -> ProbeResult:
    """Check whether ``addr`` looks like the entry point of a real routine."""
    known_interior = known_interior or set()
    count = 0
    length = 0
    pc = addr
    while True:
        if count >= max_instructions:
            return ProbeResult(False, "did not terminate", count, length)
        offset = start + (pc - addr_base)
        if not (start <= offset < end):
            return ProbeResult(False, "ran out of the region", count, length)
        if pc in known_interior:
            return ProbeResult(False, "overlaps known instruction", count, length)

        ins = decode(rom_data, offset, addr=pc)
        if ins.is_illegal:
            return ProbeResult(False, f"unused opcode ${ins.raw[0]:02X}", count, length)
        if offset + ins.length > end:
            return ProbeResult(False, "ran out of the region", count, length)

        count += 1
        length += ins.length
        pc = ins.end

        if ins.is_call:
            continue
        if ins.mnemonic == "jr":
            target = int(ins.operands()[-1][1])
            if ins.is_conditional:
                continue
            # Unconditional JR: follow it only if it stays in the region.
            if addr_base <= target < addr_base + (end - start):
                pc = target
                continue
            return ProbeResult(True, "jr out of region", count, length, target)
        if ins.mnemonic == "jp":
            target = int(ins.operands()[-1][1]) if ins.spec.args[0][0] != "r" else None
            if ins.is_conditional:
                continue
            return ProbeResult(True, "ends in jp", count, length, target)
        if ins.is_return:
            if ins.is_conditional:
                continue
            return ProbeResult(True, "ends in ret", count, length, None)
        if ins.mnemonic in ("halt", "stop"):
            return ProbeResult(True, f"ends in {ins.mnemonic}", count, length, None)


def discover_seeds(
    rom_data: bytes,
    start: int,
    end: int,
    addr_base: int,
    known_code: Dict[int, Instruction],
    lo: int = 0x0000,
    hi: int = 0x4000,
    min_refs: int = 1,
) -> Tuple[List[int], Dict[int, List[Xref]], Dict[int, str]]:
    """Return plausible routine entry points in ``[lo, hi)`` and their xrefs."""
    xrefs = scan_xrefs(rom_data, lo, hi)
    interior: Set[int] = set()
    for ins in known_code.values():
        for a in range(ins.addr + 1, ins.end):
            interior.add(a)

    accepted: List[int] = []
    reasons: Dict[int, str] = {}
    for target, refs in sorted(xrefs.items()):
        if target in known_code:
            continue
        # $0000-$014F is the vector table and cartridge header: never code that
        # a plain far `call` would target, however the bytes happen to decode.
        if lo == 0 and target < 0x0150:
            continue
        # A target on $FF filler is padding, not an entry point.
        if rom_data[start + (target - addr_base)] == 0xFF:
            continue
        if len(refs) < min_refs:
            continue
        if not (addr_base <= target < addr_base + (end - start)):
            continue
        result = probe(rom_data, target, start, end, addr_base, interior)
        reasons[target] = result.reason
        if result.ok:
            accepted.append(target)
    return accepted, xrefs, reasons
