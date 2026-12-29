#!/usr/bin/env python3
"""
SM83 / LR35902 (Game Boy CPU) disassembler — stdlib only, offline.

Covers the full main opcode table ($00-$FF) and CB-prefixed table ($CB $00-$FF).
Invalid opcodes on DMG ($D3, $DB, $DD, $E3, $E4, $EB, $EC, $ED, $F4, $FC, $FD)
are rendered as DB $xx so linear sweeps never desync silently.

Public API:
    disassemble_one(data, offset, cpu_addr) -> Instruction
    disassemble_range(data, start, end, cpu_base) -> list[Instruction]
    format_instruction(ins) -> str

Instruction fields: addr, offset, length, raw, mnemonic, operands, text, comment, labels

The assembler source text (addr + raw bytes + mnemonic/operands) is always the
ground truth. Human annotations (label, block comment, global annotation) are
appended as comments, so a listing can be regenerated from scratch without losing
decode accuracy. Hex is always uppercase ($0100 style).

Public API:
    disassemble_one(data, offset, cpu_addr, cpu_to_offset=None) -> Instruction
    disassemble_range(data, start, end, cpu_base) -> list[Instruction]
    format_listing(instructions, show_bytes=True, comments=True) -> str
"""

from __future__ import annotations

from dataclasses import dataclass, field

BANK_SIZE = 0x4000  # 16 KiB


def cpu_to_file_offset(addr: int) -> int:
    """Flat ROM file offset for a CPU address, assuming bank 1 mapped at $4000-$7FFF."""
    if 0x0000 <= addr <= 0x3FFF:
        return addr
    if 0x4000 <= addr <= 0x7FFF:
        return BANK_SIZE + (addr - 0x4000)
    raise ValueError(f"ROM address out of range: ${addr:04X}")


def banked_to_flat(bank: int, addr: int) -> int:
    """File offset of (bank, addr) where addr is the $4000-$7FFF window address."""
    return bank * BANK_SIZE + (addr - 0x4000)


REG8 = ["B", "C", "D", "E", "H", "L", "(HL)", "A"]
REG8_R = ["B", "C", "D", "E", "H", "L", "(HL)", "A"]  # same order for LD/ALU
RP = ["BC", "DE", "HL", "SP"]          # LD rr,d16 / INC rr / DEC rr / ADD HL,rr
RP2 = ["BC", "DE", "HL", "AF"]         # PUSH/POP
CC = ["NZ", "Z", "NC", "C"]            # condition codes


@dataclass
class Instruction:
    addr: int          # CPU address
    offset: int        # file offset
    length: int
    raw: bytes
    mnemonic: str
    operands: str
    text: str          # "MNEMONIC operands"
    comment: str = ""  # annotation appended after a second tab
    label: str = ""    # label printed on its own line above the instruction
    block_comment: list[str] = field(default_factory=list)  # printed above the label

    def bytes_str(self) -> str:
        return " ".join(f"{b:02X}" for b in self.raw)

    def asm_line(self, show_bytes: bool = True) -> str:
        if show_bytes:
            line = f"{self.addr:04X}: {self.bytes_str():<11} {self.text}"
        else:
            line = f"{self.addr:04X}: {self.text}"
        if self.comment:
            line += f"\t; {self.comment}"
        return line

    def render(self) -> list[str]:
        lines = []
        for bc in self.block_comment:
            lines.append(f"; {bc}")
        if self.label:
            lines.append(f"{self.label}:")
        lines.append(self.asm_line())
        return lines


def _s8(v: int) -> int:
    return v - 256 if v >= 128 else v


def _u16(lo: int, hi: int) -> int:
    return lo | (hi << 8)


def _fmt_a16(v: int) -> str:
    return f"${v:04X}"


def _fmt_d8(v: int) -> str:
    return f"${v:02X}"


def _fmt_r8(off: int, next_addr: int) -> str:
    target = (next_addr + off) & 0xFFFF
    sign = f"+${off:02X}" if off >= 0 else f"-${-off:02X}"
    return f"{sign} ; -> ${target:04X}"


def _fmt_sp_r8(off: int) -> str:
    if off == 0:
        return "SP+$00"
    if off > 0:
        return f"SP+${off:02X}"
    return f"SP-${-off:02X}"


# ---------------------------------------------------------------------------
# CB table
# ---------------------------------------------------------------------------

def _dis_cb(op: int, data: bytes, offset: int, cpu: int) -> Instruction:
    raw = data[offset:offset + 2]
    r = REG8[op & 0x07]
    b = (op >> 3) & 0x07
    group = op >> 6
    if group == 0:
        names = ["RLC", "RRC", "RL", "RR", "SLA", "SRA", "SWAP", "SRL"]
        mn = names[b]
        return Instruction(cpu, offset, 2, raw, mn, r, f"{mn} {r}")
    elif group == 1:
        return Instruction(cpu, offset, 2, raw, "BIT", f"{b}, {r}", f"BIT {b}, {r}")
    elif group == 2:
        return Instruction(cpu, offset, 2, raw, "RES", f"{b}, {r}", f"RES {b}, {r}")
    else:
        return Instruction(cpu, offset, 2, raw, "SET", f"{b}, {r}", f"SET {b}, {r}")


# ---------------------------------------------------------------------------
# Main table
# ---------------------------------------------------------------------------

def disassemble_one(data: bytes, offset: int, cpu_addr: int) -> Instruction:
    """Disassemble one instruction at data[offset]; cpu_addr is its CPU address."""
    if offset >= len(data):
        raise IndexError("offset past end of data")
    op = data[offset]
    cpu = cpu_addr
    nxt = cpu + 1  # will adjust per length

    def need(n: int):
        if offset + n > len(data):
            raise IndexError(f"truncated instruction at ${cpu:04X}")

    # CB prefix
    if op == 0xCB:
        need(2)
        return _dis_cb(data[offset + 1], data, offset, cpu)

    # --- LD r,r' / HALT : $40-$7F ---
    if 0x40 <= op <= 0x7F:
        if op == 0x76:
            return Instruction(cpu, offset, 1, data[offset:offset+1], "HALT", "", "HALT")
        dst = REG8[(op >> 3) & 0x07]
        src = REG8[op & 0x07]
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", f"{dst}, {src}", f"LD {dst}, {src}")

    # --- ALU A,r : $80-$BF ---
    if 0x80 <= op <= 0xBF:
        alu = ["ADD", "ADC", "SUB", "SBC", "AND", "XOR", "OR", "CP"][(op >> 3) & 0x07]
        src = REG8[op & 0x07]
        if alu in ("ADD", "ADC"):
            text = f"{alu} A, {src}"
            ops = f"A, {src}"
        else:
            text = f"{alu} {src}"
            ops = src
        return Instruction(cpu, offset, 1, data[offset:offset+1], alu, ops, text)

    # --- RST : $C7,$CF,$D7,$DF,$E7,$EF,$F7,$FF ---
    if op in (0xC7, 0xCF, 0xD7, 0xDF, 0xE7, 0xEF, 0xF7, 0xFF):
        vec = op & 0x38
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RST", f"${vec:02X}", f"RST ${vec:02X}")

    # --- Invalid opcodes (DMG) ---
    if op in (0xD3, 0xDB, 0xDD, 0xE3, 0xE4, 0xEB, 0xEC, 0xED, 0xF4, 0xFC, 0xFD):
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DB", f"${op:02X}", f"DB ${op:02X}")

    # --- Explicit table for the rest ---
    # Each entry: (length, mnemonic, operand_builder)
    # operand_builder receives (data, offset, cpu) and returns (operands_str, text_str, comment)

    def b1():  # 1-byte, no operands
        return (1, "", "")

    # Helpers for common shapes
    def ld_r_d8(reg):
        def f(d, o, c):
            need(2)
            v = d[o+1]
            return (f"{reg}, ${_fmt_d8(v)[1:]}", f"LD {reg}, ${_fmt_d8(v)[1:]}", "")
        return f

    # NOTE: we implement the switch explicitly for clarity/auditability.
    # Lengths follow Pan Docs "Opcode table".

    # $00-$0F row
    if op == 0x00:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "NOP", "", "NOP")
    if op == 0x01:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"BC, ${_fmt_a16(v)[1:]}", f"LD BC, ${_fmt_a16(v)[1:]}")
    if op == 0x02:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "(BC), A", "LD (BC), A")
    if op == 0x03:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "BC", "INC BC")
    if op == 0x04:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "B", "INC B")
    if op == 0x05:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "B", "DEC B")
    if op == 0x06:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"B, ${_fmt_d8(v)[1:]}", f"LD B, ${_fmt_d8(v)[1:]}")
    if op == 0x07:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RLCA", "", "RLCA")
    if op == 0x08:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"(${_fmt_a16(v)[1:]}), SP", f"LD (${_fmt_a16(v)[1:]}), SP")
    if op == 0x09:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "ADD", "HL, BC", "ADD HL, BC")
    if op == 0x0A:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "A, (BC)", "LD A, (BC)")
    if op == 0x0B:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "BC", "DEC BC")
    if op == 0x0C:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "C", "INC C")
    if op == 0x0D:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "C", "DEC C")
    if op == 0x0E:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"C, ${_fmt_d8(v)[1:]}", f"LD C, ${_fmt_d8(v)[1:]}")
    if op == 0x0F:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RRCA", "", "RRCA")

    if op == 0x10:
        need(2)
        # STOP is 2 bytes: 10 00. Second byte should be 00; render as STOP.
        return Instruction(cpu, offset, 2, data[offset:offset+2], "STOP", "", "STOP")
    if op == 0x11:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"DE, ${_fmt_a16(v)[1:]}", f"LD DE, ${_fmt_a16(v)[1:]}")
    if op == 0x12:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "(DE), A", "LD (DE), A")
    if op == 0x13:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "DE", "INC DE")
    if op == 0x14:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "D", "INC D")
    if op == 0x15:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "D", "DEC D")
    if op == 0x16:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"D, ${_fmt_d8(v)[1:]}", f"LD D, ${_fmt_d8(v)[1:]}")
    if op == 0x17:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RLA", "", "RLA")
    if op == 0x18:
        need(2); off = _s8(data[offset+1]); tgt = (cpu + 2 + off) & 0xFFFF
        return Instruction(cpu, offset, 2, data[offset:offset+2], "JR", f"${tgt:04X}", f"JR ${tgt:04X}", f"JR {off:+d}")
    if op == 0x19:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "ADD", "HL, DE", "ADD HL, DE")
    if op == 0x1A:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "A, (DE)", "LD A, (DE)")
    if op == 0x1B:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "DE", "DEC DE")
    if op == 0x1C:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "E", "INC E")
    if op == 0x1D:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "E", "DEC E")
    if op == 0x1E:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"E, ${_fmt_d8(v)[1:]}", f"LD E, ${_fmt_d8(v)[1:]}")
    if op == 0x1F:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RRA", "", "RRA")

    if op == 0x20:
        need(2); off = _s8(data[offset+1]); tgt = (cpu + 2 + off) & 0xFFFF
        return Instruction(cpu, offset, 2, data[offset:offset+2], "JR", f"NZ, ${tgt:04X}", f"JR NZ, ${tgt:04X}", f"JR NZ {off:+d}")
    if op == 0x21:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"HL, ${_fmt_a16(v)[1:]}", f"LD HL, ${_fmt_a16(v)[1:]}")
    if op == 0x22:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "(HL+), A", "LD (HL+), A")
    if op == 0x23:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "HL", "INC HL")
    if op == 0x24:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "H", "INC H")
    if op == 0x25:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "H", "DEC H")
    if op == 0x26:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"H, ${_fmt_d8(v)[1:]}", f"LD H, ${_fmt_d8(v)[1:]}")
    if op == 0x27:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DAA", "", "DAA")
    if op == 0x28:
        need(2); off = _s8(data[offset+1]); tgt = (cpu + 2 + off) & 0xFFFF
        return Instruction(cpu, offset, 2, data[offset:offset+2], "JR", f"Z, ${tgt:04X}", f"JR Z, ${tgt:04X}", f"JR Z {off:+d}")
    if op == 0x29:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "ADD", "HL, HL", "ADD HL, HL")
    if op == 0x2A:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "A, (HL+)", "LD A, (HL+)")
    if op == 0x2B:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "HL", "DEC HL")
    if op == 0x2C:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "L", "INC L")
    if op == 0x2D:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "L", "DEC L")
    if op == 0x2E:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"L, ${_fmt_d8(v)[1:]}", f"LD L, ${_fmt_d8(v)[1:]}")
    if op == 0x2F:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "CPL", "", "CPL")

    if op == 0x30:
        need(2); off = _s8(data[offset+1]); tgt = (cpu + 2 + off) & 0xFFFF
        return Instruction(cpu, offset, 2, data[offset:offset+2], "JR", f"NC, ${tgt:04X}", f"JR NC, ${tgt:04X}", f"JR NC {off:+d}")
    if op == 0x31:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"SP, ${_fmt_a16(v)[1:]}", f"LD SP, ${_fmt_a16(v)[1:]}")
    if op == 0x32:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "(HL-), A", "LD (HL-), A")
    if op == 0x33:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "SP", "INC SP")
    if op == 0x34:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "(HL)", "INC (HL)")
    if op == 0x35:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "(HL)", "DEC (HL)")
    if op == 0x36:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"(HL), ${_fmt_d8(v)[1:]}", f"LD (HL), ${_fmt_d8(v)[1:]}")
    if op == 0x37:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "SCF", "", "SCF")
    if op == 0x38:
        need(2); off = _s8(data[offset+1]); tgt = (cpu + 2 + off) & 0xFFFF
        return Instruction(cpu, offset, 2, data[offset:offset+2], "JR", f"C, ${tgt:04X}", f"JR C, ${tgt:04X}", f"JR C {off:+d}")
    if op == 0x39:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "ADD", "HL, SP", "ADD HL, SP")
    if op == 0x3A:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "A, (HL-)", "LD A, (HL-)")
    if op == 0x3B:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "SP", "DEC SP")
    if op == 0x3C:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "INC", "A", "INC A")
    if op == 0x3D:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DEC", "A", "DEC A")
    if op == 0x3E:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"A, ${_fmt_d8(v)[1:]}", f"LD A, ${_fmt_d8(v)[1:]}")
    if op == 0x3F:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "CCF", "", "CCF")

    # $C0-$FF (excluding handled ranges)
    if op == 0xC0:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RET", "NZ", "RET NZ")
    if op == 0xC1:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "POP", "BC", "POP BC")
    if op == 0xC2:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "JP", f"NZ, ${_fmt_a16(v)[1:]}", f"JP NZ, ${_fmt_a16(v)[1:]}")
    if op == 0xC3:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "JP", f"${_fmt_a16(v)[1:]}", f"JP ${_fmt_a16(v)[1:]}")
    if op == 0xC4:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "CALL", f"NZ, ${_fmt_a16(v)[1:]}", f"CALL NZ, ${_fmt_a16(v)[1:]}")
    if op == 0xC5:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "PUSH", "BC", "PUSH BC")
    if op == 0xC6:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "ADD", f"A, ${_fmt_d8(v)[1:]}", f"ADD A, ${_fmt_d8(v)[1:]}")
    if op == 0xC8:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RET", "Z", "RET Z")
    if op == 0xC9:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RET", "", "RET")
    if op == 0xCA:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "JP", f"Z, ${_fmt_a16(v)[1:]}", f"JP Z, ${_fmt_a16(v)[1:]}")
    if op == 0xCC:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "CALL", f"Z, ${_fmt_a16(v)[1:]}", f"CALL Z, ${_fmt_a16(v)[1:]}")
    if op == 0xCD:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "CALL", f"${_fmt_a16(v)[1:]}", f"CALL ${_fmt_a16(v)[1:]}")
    if op == 0xCE:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "ADC", f"A, ${_fmt_d8(v)[1:]}", f"ADC A, ${_fmt_d8(v)[1:]}")
    if op == 0xD0:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RET", "NC", "RET NC")
    if op == 0xD1:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "POP", "DE", "POP DE")
    if op == 0xD2:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "JP", f"NC, ${_fmt_a16(v)[1:]}", f"JP NC, ${_fmt_a16(v)[1:]}")
    if op == 0xD4:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "CALL", f"NC, ${_fmt_a16(v)[1:]}", f"CALL NC, ${_fmt_a16(v)[1:]}")
    if op == 0xD5:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "PUSH", "DE", "PUSH DE")
    if op == 0xD6:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "SUB", f"${_fmt_d8(v)[1:]}", f"SUB ${_fmt_d8(v)[1:]}")
    if op == 0xD8:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RET", "C", "RET C")
    if op == 0xD9:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "RETI", "", "RETI")
    if op == 0xDA:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "JP", f"C, ${_fmt_a16(v)[1:]}", f"JP C, ${_fmt_a16(v)[1:]}")
    if op == 0xDC:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "CALL", f"C, ${_fmt_a16(v)[1:]}", f"CALL C, ${_fmt_a16(v)[1:]}")
    if op == 0xDE:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "SBC", f"A, ${_fmt_d8(v)[1:]}", f"SBC A, ${_fmt_d8(v)[1:]}")
    if op == 0xE0:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LDH", f"(${_fmt_d8(v)[1:]}), A", f"LDH (${_fmt_d8(v)[1:]}), A")
    if op == 0xE1:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "POP", "HL", "POP HL")
    if op == 0xE2:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "(C), A", "LD (C), A")
    if op == 0xE5:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "PUSH", "HL", "PUSH HL")
    if op == 0xE6:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "AND", f"${_fmt_d8(v)[1:]}", f"AND ${_fmt_d8(v)[1:]}")
    if op == 0xE8:
        need(2); off = _s8(data[offset+1])
        return Instruction(cpu, offset, 2, data[offset:offset+2], "ADD", f"SP, {_fmt_sp_r8(off)}", f"ADD SP, {_fmt_sp_r8(off)}", f"ADD SP {off:+d}")
    if op == 0xE9:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "JP", "(HL)", "JP (HL)")
    if op == 0xEA:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"(${_fmt_a16(v)[1:]}), A", f"LD (${_fmt_a16(v)[1:]}), A")
    if op == 0xEE:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "XOR", f"${_fmt_d8(v)[1:]}", f"XOR ${_fmt_d8(v)[1:]}")
    if op == 0xF0:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LDH", f"A, (${_fmt_d8(v)[1:]})", f"LDH A, (${_fmt_d8(v)[1:]})")
    if op == 0xF1:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "POP", "AF", "POP AF")
    if op == 0xF2:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "A, (C)", "LD A, (C)")
    if op == 0xF3:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "DI", "", "DI")
    if op == 0xF5:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "PUSH", "AF", "PUSH AF")
    if op == 0xF6:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "OR", f"${_fmt_d8(v)[1:]}", f"OR ${_fmt_d8(v)[1:]}")
    if op == 0xF8:
        need(2); off = _s8(data[offset+1])
        return Instruction(cpu, offset, 2, data[offset:offset+2], "LD", f"HL, {_fmt_sp_r8(off)}", f"LD HL, {_fmt_sp_r8(off)}", f"LD HL,SP {off:+d}")
    if op == 0xF9:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "LD", "SP, HL", "LD SP, HL")
    if op == 0xFA:
        need(3); v = _u16(data[offset+1], data[offset+2])
        return Instruction(cpu, offset, 3, data[offset:offset+3], "LD", f"A, (${_fmt_a16(v)[1:]})", f"LD A, (${_fmt_a16(v)[1:]})")
    if op == 0xFB:
        return Instruction(cpu, offset, 1, data[offset:offset+1], "EI", "", "EI")
    if op == 0xFE:
        need(2); v = data[offset+1]
        return Instruction(cpu, offset, 2, data[offset:offset+2], "CP", f"${_fmt_d8(v)[1:]}", f"CP ${_fmt_d8(v)[1:]}")

    # Should be unreachable
    raise ValueError(f"unhandled opcode ${op:02X} at ${cpu:04X}")


def disassemble_range(data: bytes, start: int, end: int, cpu_base: int | None = None) -> list[Instruction]:
    """Linear sweep from start to end (file offsets). cpu_base defaults to start."""
    if cpu_base is None:
        cpu_base = start
    out = []
    off = start
    while off < end:
        cpu = cpu_base + (off - start)
        ins = disassemble_one(data, off, cpu)
        out.append(ins)
        off += ins.length
    return out


def format_listing(instructions: list[Instruction], show_bytes: bool = True) -> str:
    lines = []
    for ins in instructions:
        lines.append(ins.asm_line(show_bytes=show_bytes))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    import sys
    # smoke test: disassemble first bytes of a ROM passed as arg, or demo bytes
    if len(sys.argv) > 1:
        path = sys.argv[1]
        with open(path, "rb") as f:
            data = f.read()
        start = int(sys.argv[2], 0) if len(sys.argv) > 2 else 0
        end = int(sys.argv[3], 0) if len(sys.argv) > 3 else start + 256
        for ins in disassemble_range(data, start, end, cpu_base=start):
            print(ins.asm_line())
    else:
        demo = bytes([0x00, 0xC3, 0x50, 0x01, 0xCB, 0x37, 0x18, 0xFE, 0xE8, 0x80, 0xF8, 0xFE, 0x76])
        for ins in disassemble_range(demo, 0, len(demo), cpu_base=0x0100):
            print(ins.asm_line())
