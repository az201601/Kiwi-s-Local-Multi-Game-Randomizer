"""Decode SM83 machine code into :class:`Instruction` objects and render text."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from .opcodes import CB_PREFIXED, UNPREFIXED, InsnSpec


def _signed8(value: int) -> int:
    return value - 256 if value >= 128 else value


@dataclass
class Instruction:
    """One decoded instruction."""

    addr: int
    raw: bytes
    spec: InsnSpec
    prefix: Optional[int] = None          # 0xCB when CB-prefixed, else None
    fields: Tuple[int, ...] = field(default=())  # raw immediate bytes as decoded

    # -- convenience -----------------------------------------------------
    @property
    def length(self) -> int:
        return len(self.raw)

    @property
    def mnemonic(self) -> str:
        return self.spec.mnemonic

    @property
    def end(self) -> int:
        """Address of the first byte *after* this instruction."""
        return self.addr + self.length

    @property
    def is_illegal(self) -> bool:
        return self.spec.mnemonic == "illegal"

    def relative_target(self) -> int:
        """Absolute destination of a relative jump."""
        offset = _signed8(self.fields[0])
        return (self.end + offset) & 0xFFFF

    def operands(self) -> List[Tuple[str, object]]:
        """Operand list as (kind, rendered-or-raw-value) pairs.

        For immediates the value is the integer, for text operands the value is
        the literal text.  `format_insn` turns this into assembly source.
        """
        out: List[Tuple[str, object]] = []
        immediates = list(self.fields)
        for arg in self.spec.args:
            kind = arg[0]
            if kind == "r":
                out.append(("text", arg[1]))
            elif kind == "i8":
                out.append(("i8", immediates.pop(0)))
            elif kind in ("i16", "mem16"):
                lo = immediates.pop(0)
                hi = immediates.pop(0)
                out.append((kind, lo | (hi << 8)))
            elif kind == "rel":
                out.append(("target", self.relative_target()))
            elif kind == "hram":
                out.append(("hram", immediates.pop(0)))
            elif kind == "spr":
                out.append(("spr", _signed8(immediates.pop(0))))
            else:  # pragma: no cover - table bug
                raise AssertionError(f"unknown operand kind {kind!r}")
        return out

    # -- flow-control helpers used by the tracer -------------------------
    @property
    def is_unconditional_jump(self) -> bool:
        m, args = self.mnemonic, [a[0] for a in self.spec.args]
        if m == "jp" and args and args[0] in ("i16",):
            return True
        if m == "jp" and args and self.spec.args[0][1] == "hl":
            return True
        return False

    @property
    def is_conditional_jump(self) -> bool:
        return self.mnemonic == "jp" and self.spec.args and self.spec.args[0][0] == "r"

    @property
    def is_relative_jump(self) -> bool:
        return self.mnemonic == "jr"

    @property
    def is_call(self) -> bool:
        return self.mnemonic == "call"

    @property
    def is_return(self) -> bool:
        return self.mnemonic in ("ret", "reti")

    @property
    def is_conditional(self) -> bool:
        """True for `ret cc`, `jp cc,a16`, `call cc,a16`, `jr cc,e8`."""
        args = self.spec.args
        return bool(args) and args[0][0] == "r" and args[0][1] in ("nz", "z", "nc", "c")

    @property
    def is_terminator(self) -> bool:
        """True if control flow never falls through past this instruction."""
        if self.mnemonic in ("ret", "reti"):
            return not self.is_conditional
        return self.mnemonic in ("jp", "halt", "stop") or self.is_illegal


def decode(data: Sequence[int] | bytes, offset: int, addr: Optional[int] = None) -> Instruction:
    """Decode the instruction at ``data[offset]``.

    ``addr`` is the address that byte represents (used for relative targets and
    for the rendered text); it defaults to ``offset``.
    """
    if addr is None:
        addr = offset
    opcode = data[offset]

    if opcode == 0xCB:
        cb = data[offset + 1]
        spec = CB_PREFIXED[cb]
        raw = bytes(data[offset:offset + 2])
        return Instruction(addr=addr, raw=raw, spec=spec, prefix=0xCB, fields=())

    spec = UNPREFIXED[opcode]
    if spec is None or spec.mnemonic == "prefix_cb":
        # Unused opcode: report it, consume one byte so the tracer can recover.
        return Instruction(
            addr=addr,
            raw=bytes(data[offset:offset + 1]),
            spec=InsnSpec("illegal", ()),
            prefix=None,
            fields=(opcode,),
        )

    n = spec.length
    fields = tuple(data[offset + 1:offset + n])
    if opcode == 0x10 and len(fields) < 1:
        # Truncated STOP at the very end of a region.
        fields = (0,)
    return Instruction(addr=addr, raw=bytes(data[offset:offset + n]), spec=spec, fields=fields)


def format_insn(ins: Instruction) -> str:
    """Render an instruction as rgbasm-style source (no address/bytes)."""
    parts: List[str] = []
    for kind, value in ins.operands():
        if kind == "text":
            parts.append(str(value))
        elif kind == "i8":
            parts.append(f"${int(value):02X}")
        elif kind == "i16":
            parts.append(f"${int(value):04X}")
        elif kind == "mem16":
            parts.append(f"(${int(value):04X})")
        elif kind == "target":
            parts.append(f"${int(value):04X}")
        elif kind == "hram":
            parts.append(f"(${0xFF00 + int(value):04X})")
        elif kind == "spr":
            v = int(value)
            parts.append(f"sp+${v:X}" if v >= 0 else f"sp-${-v:X}")
        else:  # pragma: no cover
            raise AssertionError(kind)
    if not parts:
        return ins.mnemonic
    return f"{ins.mnemonic} " + ", ".join(parts)


def decode_stream(data: Sequence[int] | bytes, start: int = 0, end: Optional[int] = None,
                  addr_base: int = 0) -> List[Instruction]:
    """Linear-sweep disassembly of ``data[start:end]`` (used for self-checks)."""
    if end is None:
        end = len(data)
    out: List[Instruction] = []
    offset = start
    while offset < end:
        ins = decode(data, offset, addr=addr_base + offset - start)
        out.append(ins)
        offset += max(1, ins.length)
    return out
