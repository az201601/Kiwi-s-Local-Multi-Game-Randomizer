"""The SM83 (Game Boy CPU) instruction set, described as data.

Every entry is an :class:`InsnSpec`: a mnemonic plus a tuple of operand
descriptors.  Operand descriptors are small tuples whose first element is the
*kind*:

    ('r', text)   fixed text operand - a register name, "(hl)", "($ff00+c)", ...
    ('i8',)       8-bit immediate, printed "$xx"
    ('i16',)      16-bit immediate (little endian in the ROM), printed "$xxxx"
    ('mem16',)    a 16-bit address operand, printed "($xxxx)"
    ('rel',)      8-bit signed displacement relative to the *next* instruction,
                  printed as the absolute destination address "$xxxx"
    ('hram',)     LDH page-zero immediate, printed as the absolute "($ffxx)"
    ('spr',)      signed displacement used by LD HL,SP+e8, printed "sp+$xx"

The same table is consumed by `disasm` (bytes -> text) and by `assemble`
(text -> bytes), so the two can never drift apart.  `tools/selftest.py`
verifies the round trip.

Two instructions have a length that is not implied by their operands:

    0x10 STOP  is followed by a padding byte on real hardware, so it is 2 bytes
    0xCB ....  CB-prefixed instructions are handled by their own table

Illegal opcodes are ``None``.  On a real DMG/CGB they lock the CPU up, so the
disassembler reports them instead of silently pretending they are valid.
"""

from __future__ import annotations

from typing import Optional, Tuple

# Operand descriptor type alias (kept loose: a tuple whose [0] is the kind).
Arg = Tuple


class InsnSpec:
    """A single opcode: mnemonic + operand descriptors."""

    __slots__ = ("mnemonic", "args", "length")

    def __init__(self, mnemonic: str, args: Tuple[Arg, ...] = (),
                 extra_bytes: int = 0) -> None:
        self.mnemonic = mnemonic
        self.args = args
        length = 1 + extra_bytes
        for arg in args:
            kind = arg[0]
            if kind in ("i8", "rel", "hram", "spr"):
                length += 1
            elif kind in ("i16", "mem16"):
                length += 2
        self.length = length

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"InsnSpec({self.mnemonic!r}, {self.args!r}, len={self.length})"


# ---------------------------------------------------------------------------
# Register-name tables
# ---------------------------------------------------------------------------

# The r8 encoding field, used by LD r,r' / ALU A,r / INC r / DEC r / CB ops.
R8 = ("b", "c", "d", "e", "h", "l", "(hl)", "a")

# The r16/push/pop encoding field (bits 4-5).
R16 = ("bc", "de", "hl", "sp")

R16_STACK = ("bc", "de", "hl", "af")

# Condition codes for JR cc / JP cc / CALL cc / RET cc (bits 3-4).
CC = ("nz", "z", "nc", "c")

# ALU operations for 0x80-0xBF (bits 3-5) and their immediate forms 0xC6+8n.
ALU = ("add", "adc", "sub", "sbc", "and", "xor", "or", "cp")


def _build_unprefixed() -> Tuple[Optional[InsnSpec], ...]:
    t: list[Optional[InsnSpec]] = [None] * 256

    def put(op: int, mnemonic: str, *args: Arg) -> None:
        t[op] = InsnSpec(mnemonic, args)

    # ---- 0x00-0x3F : the irregular block -------------------------------
    put(0x00, "nop")
    put(0x01, "ld", ("r", "bc"), ("i16",))
    put(0x02, "ld", ("r", "(bc)"), ("r", "a"))
    put(0x03, "inc", ("r", "bc"))
    put(0x04, "inc", ("r", "b"))
    put(0x05, "dec", ("r", "b"))
    put(0x06, "ld", ("r", "b"), ("i8",))
    put(0x07, "rlca")
    put(0x08, "ld", ("mem16",), ("r", "sp"))
    put(0x09, "add", ("r", "hl"), ("r", "bc"))
    put(0x0A, "ld", ("r", "a"), ("r", "(bc)"))
    put(0x0B, "dec", ("r", "bc"))
    put(0x0C, "inc", ("r", "c"))
    put(0x0D, "dec", ("r", "c"))
    put(0x0E, "ld", ("r", "c"), ("i8",))
    put(0x0F, "rrca")

    t[0x10] = InsnSpec("stop", (), extra_bytes=1)  # STOP is followed by a pad byte
    put(0x11, "ld", ("r", "de"), ("i16",))
    put(0x12, "ld", ("r", "(de)"), ("r", "a"))
    put(0x13, "inc", ("r", "de"))
    put(0x14, "inc", ("r", "d"))
    put(0x15, "dec", ("r", "d"))
    put(0x16, "ld", ("r", "d"), ("i8",))
    put(0x17, "rla")
    put(0x18, "jr", ("rel",))
    put(0x19, "add", ("r", "hl"), ("r", "de"))
    put(0x1A, "ld", ("r", "a"), ("r", "(de)"))
    put(0x1B, "dec", ("r", "de"))
    put(0x1C, "inc", ("r", "e"))
    put(0x1D, "dec", ("r", "e"))
    put(0x1E, "ld", ("r", "e"), ("i8",))
    put(0x1F, "rra")

    put(0x20, "jr", ("r", "nz"), ("rel",))
    put(0x21, "ld", ("r", "hl"), ("i16",))
    put(0x22, "ld", ("r", "(hl+)"), ("r", "a"))
    put(0x23, "inc", ("r", "hl"))
    put(0x24, "inc", ("r", "h"))
    put(0x25, "dec", ("r", "h"))
    put(0x26, "ld", ("r", "h"), ("i8",))
    put(0x27, "daa")
    put(0x28, "jr", ("r", "z"), ("rel",))
    put(0x29, "add", ("r", "hl"), ("r", "hl"))
    put(0x2A, "ld", ("r", "a"), ("r", "(hl+)"))
    put(0x2B, "dec", ("r", "hl"))
    put(0x2C, "inc", ("r", "l"))
    put(0x2D, "dec", ("r", "l"))
    put(0x2E, "ld", ("r", "l"), ("i8",))
    put(0x2F, "cpl")

    put(0x30, "jr", ("r", "nc"), ("rel",))
    put(0x31, "ld", ("r", "sp"), ("i16",))
    put(0x32, "ld", ("r", "(hl-)"), ("r", "a"))
    put(0x33, "inc", ("r", "sp"))
    put(0x34, "inc", ("r", "(hl)"))
    put(0x35, "dec", ("r", "(hl)"))
    put(0x36, "ld", ("r", "(hl)"), ("i8",))
    put(0x37, "scf")
    put(0x38, "jr", ("r", "c"), ("rel",))
    put(0x39, "add", ("r", "hl"), ("r", "sp"))
    put(0x3A, "ld", ("r", "a"), ("r", "(hl-)"))
    put(0x3B, "dec", ("r", "sp"))
    put(0x3C, "inc", ("r", "a"))
    put(0x3D, "dec", ("r", "a"))
    put(0x3E, "ld", ("r", "a"), ("i8",))
    put(0x3F, "ccf")

    # ---- 0x40-0x7F : LD r,r' (0x76 is HALT, not LD (HL),(HL)) -----------
    for op in range(0x40, 0x80):
        if op == 0x76:
            put(op, "halt")
            continue
        dst = R8[(op >> 3) & 7]
        src = R8[op & 7]
        put(op, "ld", ("r", dst), ("r", src))

    # ---- 0x80-0xBF : ALU A,r ------------------------------------------
    for op in range(0x80, 0xC0):
        alu = ALU[(op >> 3) & 7]
        src = R8[op & 7]
        if alu in ("add", "adc", "sub", "sbc", "and", "xor", "or", "cp"):
            # The accumulator is implicit in the mnemonic, e.g. "add a,b".
            if alu == "add":
                put(op, "add", ("r", "a"), ("r", src))
            elif alu == "adc":
                put(op, "adc", ("r", "a"), ("r", src))
            elif alu == "sub":
                put(op, "sub", ("r", src))
            elif alu == "sbc":
                put(op, "sbc", ("r", "a"), ("r", src))
            elif alu == "and":
                put(op, "and", ("r", src))
            elif alu == "xor":
                put(op, "xor", ("r", src))
            elif alu == "or":
                put(op, "or", ("r", src))
            elif alu == "cp":
                put(op, "cp", ("r", src))

    # ---- 0xC0-0xFF : the second irregular block ------------------------
    for i, cc in enumerate(CC):
        put(0xC0 + i * 8, "ret", ("r", cc))
        put(0xC2 + i * 8, "jp", ("r", cc), ("i16",))
        put(0xC4 + i * 8, "call", ("r", cc), ("i16",))

    put(0xC1, "pop", ("r", "bc"))
    put(0xD1, "pop", ("r", "de"))
    put(0xE1, "pop", ("r", "hl"))
    put(0xF1, "pop", ("r", "af"))

    put(0xC5, "push", ("r", "bc"))
    put(0xD5, "push", ("r", "de"))
    put(0xE5, "push", ("r", "hl"))
    put(0xF5, "push", ("r", "af"))

    put(0xC3, "jp", ("i16",))
    put(0xC9, "ret")
    put(0xD9, "reti")
    put(0xCB, "prefix_cb")
    put(0xCD, "call", ("i16",))

    # Immediate ALU forms: 0xC6 + 8n
    for i, alu in enumerate(ALU):
        op = 0xC6 + i * 8
        if alu == "add":
            put(op, "add", ("r", "a"), ("i8",))
        elif alu == "adc":
            put(op, "adc", ("r", "a"), ("i8",))
        elif alu == "sub":
            put(op, "sub", ("i8",))
        elif alu == "sbc":
            put(op, "sbc", ("r", "a"), ("i8",))
        elif alu == "and":
            put(op, "and", ("i8",))
        elif alu == "xor":
            put(op, "xor", ("i8",))
        elif alu == "or":
            put(op, "or", ("i8",))
        elif alu == "cp":
            put(op, "cp", ("i8",))

    # RST vectors: 0xC7 + 8n
    for i in range(8):
        put(0xC7 + i * 8, "rst", ("r", "$%02X" % (i * 8)))

    put(0xE0, "ldh", ("hram",), ("r", "a"))
    put(0xE2, "ld", ("r", "($ff00+c)"), ("r", "a"))
    put(0xE8, "add", ("r", "sp"), ("spr",))
    put(0xE9, "jp", ("r", "hl"))
    put(0xEA, "ld", ("mem16",), ("r", "a"))
    put(0xF0, "ldh", ("r", "a"), ("hram",))
    put(0xF2, "ld", ("r", "a"), ("r", "($ff00+c)"))
    put(0xF3, "di")
    put(0xF8, "ld", ("r", "hl"), ("spr",))
    put(0xF9, "ld", ("r", "sp"), ("r", "hl"))
    put(0xFA, "ld", ("r", "a"), ("mem16",))
    put(0xFB, "ei")
    put(0xFE, "cp", ("i8",))

    return tuple(t)


def _build_cb() -> Tuple[Optional[InsnSpec], ...]:
    t: list[Optional[InsnSpec]] = [None] * 256

    rot = ("rlc", "rrc", "rl", "rr", "sla", "sra", "swap", "srl")
    for op in range(0x00, 0x40):
        mnemonic = rot[op >> 3]
        t[op] = InsnSpec(mnemonic, (("r", R8[op & 7]),))

    for op in range(0x40, 0x80):  # BIT b,r
        t[op] = InsnSpec("bit", (("r", str((op >> 3) & 7)), ("r", R8[op & 7])))
    for op in range(0x80, 0xC0):  # RES b,r
        t[op] = InsnSpec("res", (("r", str((op >> 3) & 7)), ("r", R8[op & 7])))
    for op in range(0xC0, 0x100):  # SET b,r
        t[op] = InsnSpec("set", (("r", str((op >> 3) & 7)), ("r", R8[op & 7])))

    return tuple(t)


UNPREFIXED = _build_unprefixed()
CB_PREFIXED = _build_cb()

# Encoding of the `stop` padding byte: opaque, but must be reproduced.
STOP_PAD = 0x00
