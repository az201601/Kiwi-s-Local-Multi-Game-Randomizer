"""Recursive-descent code discovery.

A raw linear sweep of a Game Boy ROM produces nonsense because code and data are
interleaved.  Instead we start from known entry points and follow control flow:

  * fall through to the next instruction
  * follow ``jr`` / ``jp`` / ``call`` targets (conditional or not)
  * follow RST vectors, but only once an ``rst`` instruction has been seen
  * stop at ``ret`` / ``reti`` / ``jp`` / ``halt`` / ``stop`` / invalid opcodes

Everything that is never reached stays unclassified and is emitted as data,
which is what a disassembly project wants: the `db` blocks become tables that
get named later on.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Set

from .disasm import Instruction, decode


@dataclass
class TraceResult:
    """The outcome of tracing one contiguous address region."""

    start: int
    end: int
    addr_base: int = 0
    code: Dict[int, Instruction] = field(default_factory=dict)
    labels: Set[int] = field(default_factory=set)        # control-flow targets
    block_starts: Set[int] = field(default_factory=set)  # start of a basic block
    externals: Set[int] = field(default_factory=set)     # targets outside region
    invalid: List[int] = field(default_factory=list)     # undecodable addresses
    rst_used: Set[int] = field(default_factory=set)
    rejected: Set[int] = field(default_factory=set)      # seeds that landed mid-instruction

    @property
    def code_bytes(self) -> int:
        return sum(i.length for i in self.code.values())

    @property
    def data_bytes(self) -> int:
        return (self.end - self.start) - self.code_bytes

    @property
    def coverage(self) -> float:
        span = self.end - self.start
        return 0.0 if span == 0 else self.code_bytes / span

    def instructions_in_order(self) -> List[Instruction]:
        return [self.code[a] for a in sorted(self.code)]

    def call_targets(self) -> Set[int]:
        out = set()
        for ins in self.code.values():
            if ins.is_call:
                out.add(int(ins.operands()[-1][1]))
        return out


def trace_region(
    rom_data: bytes,
    start: int,
    end: int,
    seeds: Iterable[int] = (),
    addr_base: Optional[int] = None,
    max_instructions: int = 500_000,
) -> TraceResult:
    """Trace the region ``[start, end)`` of ROM bytes.

    ``start``/``end`` are file offsets; ``addr_base`` is the CPU address that
    corresponds to file offset ``start`` (0 for the fixed bank, $4000 for a
    switchable bank).  ``seeds`` are CPU addresses.
    """
    base = 0 if addr_base is None else addr_base
    lo, hi = base, base + (end - start)
    result = TraceResult(start=start, end=end, addr_base=base)

    pending: List[int] = []
    queued: Set[int] = set()
    interior: Set[int] = set()   # bytes covered by an instruction, not counting its first

    def schedule(addr: int) -> None:
        addr &= 0xFFFF
        if not (lo <= addr < hi):
            result.externals.add(addr)
            return
        if addr in result.code or addr in queued:
            return
        queued.add(addr)
        pending.append(addr)

    for seed in seeds:
        seed &= 0xFFFF
        result.block_starts.add(seed)
        result.labels.add(seed)
        schedule(seed)

    budget = max_instructions
    while pending:
        addr = pending.pop(0)
        block_start = addr

        while True:
            budget -= 1
            if budget <= 0:
                raise RuntimeError("instruction budget exhausted - runaway trace")

            if addr in result.code:
                # Ran into an instruction that is already traced: this address
                # is a merge point, so give it a label and end the block here.
                if addr != block_start:
                    result.block_starts.add(addr)
                    result.labels.add(addr)
                break

            if addr in interior:
                # We are starting (or have run) into the middle of a decoded
                # instruction: this alignment is impossible.  Discard the block
                # rather than record overlapping code.
                if addr != block_start:
                    result.labels.discard(addr)
                    result.block_starts.discard(addr)
                result.rejected.add(addr)
                break

            offset = start + (addr - base)
            if not (start <= offset < end):
                result.externals.add(addr)
                break

            ins = decode(rom_data, offset, addr=addr)
            if ins.is_illegal or offset + ins.length > end:
                result.invalid.append(addr)
                break

            result.code[addr] = ins
            interior.update(range(addr + 1, ins.end))

            def take_target(target: int) -> None:
                target &= 0xFFFF
                result.labels.add(target)
                result.block_starts.add(target)
                schedule(target)

            if ins.mnemonic == "rst":
                take_target(int(ins.spec.args[0][1][1:], 16))
                result.rst_used.add(int(ins.spec.args[0][1][1:], 16))
                break

            if ins.is_call:
                take_target(int(ins.operands()[-1][1]))
                addr = ins.end          # calls return: keep falling through
                continue

            if ins.mnemonic == "jr":
                take_target(int(ins.operands()[-1][1]))
                if ins.is_conditional:
                    addr = ins.end      # both paths continue
                    continue
                break

            if ins.mnemonic == "jp":
                first = ins.spec.args[0]
                if first[0] == "i16":
                    take_target(int(ins.operands()[-1][1]))
                if ins.is_conditional:
                    addr = ins.end
                    continue
                break                    # `jp a16` tail call, or `jp hl`

            if ins.is_terminator:
                break                    # ret / reti / halt / stop

            addr = ins.end

    return result
