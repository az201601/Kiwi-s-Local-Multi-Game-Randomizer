"""The inverse of `disasm`: assemble one rgbasm-style instruction line to bytes.

This exists so the disassembly can be verified end to end:

    ROM bytes  --decode-->  .asm text  --assemble-->  ROM bytes

If the two byte streams differ, either the opcode table or the text renderer is
wrong.  It is deliberately a *very* small assembler: it understands exactly the
instruction forms this project emits, plus `db`, labels and `SECTION` lines.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .opcodes import CB_PREFIXED, UNPREFIXED, InsnSpec


class AsmError(Exception):
    pass


@dataclass
class _Pattern:
    regex: re.Pattern
    spec: InsnSpec
    opcode: int
    cb: bool
    kinds: Tuple[str, ...]


def _operand_regex(arg) -> str:
    kind = arg[0]
    if kind == "r":
        return re.escape(arg[1])
    if kind == "i8":
        return r"\$([0-9A-Fa-f]{1,2})"
    if kind == "i16":
        return r"\$([0-9A-Fa-f]{1,4})"
    if kind == "mem16":
        return r"\(\$([0-9A-Fa-f]{1,4})\)"
    if kind == "rel":
        return r"\$([0-9A-Fa-f]{1,4})"
    if kind == "hram":
        return r"\(\$[Ff][Ff]([0-9A-Fa-f]{2})\)"
    if kind == "spr":
        return r"(?:sp\+(-?\$[0-9A-Fa-f]{1,2}))"
    raise AsmError(f"cannot build regex for operand kind {kind!r}")


def _compile(spec: InsnSpec, opcode: int, cb: bool) -> _Pattern:
    pieces: List[str] = [re.escape(spec.mnemonic)]
    if spec.args:
        pieces.append(" ")
        pieces.append(", ?".join(_operand_regex(a) for a in spec.args))
    regex = re.compile("^" + "".join(pieces) + "$")
    kinds = tuple(a[0] for a in spec.args if a[0] != "r")
    return _Pattern(regex=regex, spec=spec, opcode=opcode, cb=cb, kinds=kinds)


def _build_table() -> List[_Pattern]:
    table: List[_Pattern] = []
    for opcode, spec in enumerate(UNPREFIXED):
        if spec is None or spec.mnemonic in ("prefix_cb",):
            continue
        table.append(_compile(spec, opcode, cb=False))
    for opcode, spec in enumerate(CB_PREFIXED):
        if spec is None:
            continue
        # CB-prefixed instructions have no immediates, so the "opcode" carried
        # here is the CB sub-opcode.
        table.append(_compile(spec, opcode, cb=True))
    return table


TABLE = _build_table()


def _encode_immediates(pat: _Pattern, groups: List[str], addr: int) -> bytes:
    values: List[int] = []
    for kind, text in zip(pat.kinds, groups):
        if kind in ("i8", "i16", "mem16"):
            values.append(int(text.replace("$", ""), 16))
        elif kind == "hram":
            values.append(int(text, 16))
        elif kind == "rel":
            target = int(text.replace("$", ""), 16)
            # displacement is relative to the byte after the JR instruction
            disp = target - (addr + 2)
            if not -128 <= disp <= 127:
                raise AsmError(f"relative jump out of range at ${addr:04X}")
            values.append(disp & 0xFF)
        elif kind == "spr":
            raw = text.replace("sp+", "").replace("sp", "")
            neg = raw.startswith("-")
            raw = raw.lstrip("-+").replace("$", "")
            val = int(raw, 16)
            values.append(((-val) if neg else val) & 0xFF)
        else:  # pragma: no cover
            raise AsmError(kind)

    out = b""
    kinds = list(pat.kinds)
    i = 0
    while i < len(kinds):
        kind = kinds[i]
        if kind in ("i16", "mem16"):
            v = values[i]
            out += bytes((v & 0xFF, v >> 8))
            i += 1
            continue
        out += bytes((values[i] & 0xFF,))
        i += 1
    return out


def assemble_insn(text: str, addr: int) -> bytes:
    """Assemble a single instruction line.  ``addr`` is needed for JR targets."""
    text = re.sub(r";.*$", "", text).strip()
    matches = []
    for pat in TABLE:
        m = pat.regex.match(text)
        if m:
            matches.append((pat, m))
    if not matches:
        raise AsmError(f"cannot assemble {text!r}")

    # Prefer the pattern with the most literal text (i.e. the most specific).
    # There is one genuine overlap: `ld a, ($FF00+C)` vs `ld a, ($FF12)` are
    # distinguished by their literal operands, so this is only a safety net.
    matches.sort(key=lambda pm: len(pm[0].regex.pattern), reverse=True)
    pat, m = matches[0]
    groups = [g for g in m.groups()]
    body = _encode_immediates(pat, groups, addr)
    if pat.cb:
        return bytes((0xCB, pat.opcode)) + body
    head = bytes((pat.opcode,))
    if pat.opcode == 0x10:
        # STOP is followed by a padding byte
        return head + b"\x00"
    return head + body
