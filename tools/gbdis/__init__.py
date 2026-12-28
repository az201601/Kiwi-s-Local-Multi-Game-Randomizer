"""gbdis - a small, dependency-free Game Boy (SM83 / LR35902) disassembly toolkit.

Written for the Kiwi's Local Multi-Game Randomizer project so that the
disassembly work does not depend on an external assembler/disassembler being
installed.  Everything here is pure Python 3.11+ standard library.

Modules
-------
opcodes   : the full SM83 opcode table (unprefixed + CB prefix) as data
disasm    : decode bytes -> Instruction, and render to rgbasm-style text
assemble  : the inverse of `disasm` (text -> bytes), used for self-checks
romfile   : ROM container: header parsing, checksums, bank access
trace     : recursive-descent code discovery from entry points
emit      : write a bank out as an rgbasm-compatible `.asm` file
"""

from .opcodes import UNPREFIXED, CB_PREFIXED, InsnSpec
from .disasm import Instruction, decode, decode_stream, format_insn
from .romfile import Rom

__all__ = [
    "UNPREFIXED",
    "CB_PREFIXED",
    "InsnSpec",
    "Instruction",
    "decode",
    "decode_stream",
    "format_insn",
    "Rom",
]
