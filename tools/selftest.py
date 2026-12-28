#!/usr/bin/env python3
"""Self-checks for the gbdis toolkit.

1. Every opcode decodes to a specification that re-encodes to the same bytes.
2. The `.asm` files we emit assemble back to bytes identical to the ROM.
3. Sanity checks on a handful of instructions with known encodings.

Nothing here needs the ROM to be present for checks 1 and 3; check 2 needs the
ROM and the generated disassembly, and is skipped if they are absent.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from gbdis.assemble import AsmError, assemble_insn          # noqa: E402
from gbdis.disasm import decode, format_insn                # noqa: E402
from gbdis.opcodes import CB_PREFIXED, UNPREFIXED           # noqa: E402

failures = 0


def check(condition: bool, message: str) -> None:
    global failures
    if not condition:
        failures += 1
        print(f"FAIL  {message}")


def test_roundtrip_all_opcodes() -> None:
    """decode -> text -> assemble must be the identity for every opcode."""
    for opcode in range(256):
        if opcode == 0xCB:
            continue
        spec = UNPREFIXED[opcode]
        if spec is None or spec.mnemonic == "prefix_cb":
            continue
        # pick immediates that are not degenerate
        if opcode == 0x10:
            fields = b"\x00"
        else:
            fields = bytes(range(1, spec.length))
        raw = bytes([opcode]) + fields
        ins = decode(raw, 0, addr=0x0200)
        text = format_insn(ins)
        try:
            back = assemble_insn(text, 0x0200)
        except AsmError as exc:
            check(False, f"opcode ${opcode:02X} ({text}): {exc}")
            continue
        check(back == raw, f"opcode ${opcode:02X}: {text!r} -> {back.hex()} != {raw.hex()}")

    for cb in range(256):
        spec = CB_PREFIXED[cb]
        raw = bytes([0xCB, cb])
        ins = decode(raw, 0, addr=0x0200)
        text = format_insn(ins)
        back = assemble_insn(text, 0x0200)
        check(back == raw, f"CB ${cb:02X}: {text!r} -> {back.hex()} != {raw.hex()}")


def test_known_encodings() -> None:
    cases = [
        (b"\x00", "nop"),
        (b"\x3e\x42", "ld a, $42"),
        (b"\x21\x50\x01", "ld hl, $0150"),
        (b"\xcd\x82\x22", "call $2282"),
        (b"\x18\xfe", "jr $0200"),     # jr -2 at $0200 -> $0200
        (b"\xc3\x50\x01", "jp $0150"),
        (b"\xe0\x40", "ldh ($FF40), a"),
        (b"\xf0\x44", "ldh a, ($FF44)"),
        (b"\xcb\x7f", "bit 7, a"),
        (b"\xcb\x37", "swap a"),
        (b"\xaf", "xor a"),
        (b"\xea\x00\x20", "ld ($2000), a"),
    ]
    for raw, expected in cases:
        ins = decode(raw, 0, addr=0x0200)
        text = format_insn(ins)
        check(text == expected, f"decode {raw.hex()} -> {text!r}, expected {expected!r}")
        back = assemble_insn(expected, 0x0200)
        if raw == b"\x10\x00":
            continue
        check(back == raw, f"assemble {expected!r} -> {back.hex()}, expected {raw.hex()}")


def test_asm_files() -> None:
    """Assemble emitted .asm files and compare with the ROM."""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    from gbdis.romfile import BANK_SIZE, Rom

    rom_path = os.path.join(root, "Harvest Moon GB (USA) (SGB Enhanced).gbc")
    asm_dir = os.path.join(root, "Disassemblies", "Harvest Moon GBC")
    if not os.path.exists(rom_path):
        print("SKIP  .asm round trip (ROM not found)")
        return
    rom = Rom.load(rom_path)

    import glob
    files = sorted(glob.glob(os.path.join(asm_dir, "bank_*.asm")))
    if not files:
        print("SKIP  .asm round trip (no generated banks yet)")
        return

    for path in files:
        name = os.path.basename(path)
        bank = int(name.split("_")[1].split(".")[0], 10)
        base = 0x0000 if bank == 0 else 0x4000
        region = rom.data[bank * BANK_SIZE:(bank + 1) * BANK_SIZE]
        assembled = bytearray()
        addr = base
        for lineno, line in enumerate(open(path, encoding="utf-8"), 1):
            code = line.split(";", 1)[0].strip() if not line.lstrip().startswith(";") else ""
            if not code:
                continue
            if code.startswith("SECTION"):
                continue
            if code.endswith(":"):
                continue
            if code.startswith("db "):
                values = [int(v.strip().lstrip("$"), 16) for v in code[3:].split(",")]
                assembled.extend(values)
                addr += len(values)
                continue
            try:
                raw = assemble_insn(code, addr)
            except AsmError as exc:
                check(False, f"{name}:{lineno}: {exc}")
                continue
            assembled.extend(raw)
            addr += len(raw)

        if len(assembled) != len(region):
            check(False, f"{name}: assembled {len(assembled)} bytes, region is {len(region)}")
            continue
        mismatches = [i for i, (a, b) in enumerate(zip(assembled, region)) if a != b]
        if mismatches:
            check(False, f"{name}: {len(mismatches)} byte mismatches, first at "
                         f"${base + mismatches[0]:04X}")
        else:
            print(f"OK    {name}: {len(assembled)} bytes reassemble identical to ROM")


def main() -> int:
    test_known_encodings()
    test_roundtrip_all_opcodes()
    test_asm_files()
    if failures:
        print(f"\n{failures} failure(s)")
        return 1
    print("\nall checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
