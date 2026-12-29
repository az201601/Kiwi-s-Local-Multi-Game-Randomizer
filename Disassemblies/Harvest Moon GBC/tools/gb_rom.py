#!/usr/bin/env python3
"""
Game Boy ROM header / bank utilities — stdlib only, offline.

Parses the $0100-$014F cartridge header per Pan Docs, verifies checksums,
and maps file offsets <-> CPU addresses for ROM0 and switchable banks.
"""

from __future__ import annotations

from dataclasses import dataclass, field

BANK_SIZE = 0x4000  # 16 KiB


@dataclass
class RomHeader:
    entry: bytes
    logo_ok: bool
    title: str
    title_raw: bytes
    manufacturer: str
    cgb_flag: int
    sgb_flag: int
    cart_type: int
    cart_type_name: str
    rom_size_code: int
    rom_size_bytes: int
    num_banks: int
    ram_size_code: int
    ram_size_bytes: int
    destination: int
    version: int
    header_checksum: int
    header_checksum_ok: bool
    global_checksum: int

    def summary(self) -> str:
        return (
            f"Title: {self.title!r} (raw {self.title_raw!r})\n"
            f"Manufacturer: {self.manufacturer!r}\n"
            f"CGB flag: ${self.cgb_flag:02X}  SGB flag: ${self.sgb_flag:02X}\n"
            f"Cartridge type: ${self.cart_type:02X} ({self.cart_type_name})\n"
            f"ROM size: code ${self.rom_size_code:02X} -> {self.rom_size_bytes} bytes ({self.num_banks} x 16 KiB banks)\n"
            f"RAM size: code ${self.ram_size_code:02X} -> {self.ram_size_bytes} bytes\n"
            f"Destination: ${self.destination:02X}  Version: ${self.version:02X}\n"
            f"Header checksum: ${self.header_checksum:02X} ok={self.header_checksum_ok}\n"
            f"Global checksum: ${self.global_checksum:04X}\n"
            f"Nintendo logo ok: {self.logo_ok}\n"
            f"Entry bytes: {self.entry.hex(' ')}"
        )


CART_TYPES = {
    0x00: "ROM ONLY",
    0x01: "MBC1",
    0x02: "MBC1+RAM",
    0x03: "MBC1+RAM+BATT",
    0x05: "MBC2",
    0x06: "MBC2+BATT",
    0x08: "ROM+RAM",
    0x09: "ROM+RAM+BATT",
    0x0B: "MMM01",
    0x0C: "MMM01+RAM",
    0x0D: "MMM01+RAM+BATT",
    0x0F: "MBC3+TIMER+BATT",
    0x10: "MBC3+RAM+BATT",
    0x11: "MBC3",
    0x12: "MBC3+RAM",
    0x13: "MBC3+RAM+BATT",
    0x19: "MBC5",
    0x1A: "MBC5+RAM",
    0x1B: "MBC5+RAM+BATT",
    0x1C: "MBC5+RAM",
    0x1D: "MBC5+RAM+BATT",
    0x1E: "MBC5+RAM",
    0x1F: "MBC5+RAM+BATT",
}

RAM_SIZES = {
    0x00: 0,
    0x01: 2048,
    0x02: 8192,
    0x03: 32768,
    0x04: 131072,
    0x05: 65536,
}

NINTENDO_LOGO = bytes.fromhex(
    "CEED6666CC0D000B03730083000C000D0008111F8889000EDCCC6EE6"
    "DDDDD999BBBB67636E0EECCCDDDC999FBBB9333E"
)


def parse_header(data: bytes) -> RomHeader:
    if len(data) < 0x150:
        raise ValueError("ROM too small for header")
    entry = data[0x100:0x104]
    logo_ok = data[0x104:0x134] == NINTENDO_LOGO
    title_raw = data[0x134:0x144]
    # Title is 16 bytes; strip trailing NULs/spaces for display but keep raw.
    # Note: byte $143 doubles as CGB flag on CGB carts; for DMG it's part of title.
    # We decode title as the 15 bytes $134-$142 plus note the flag byte.
    title_bytes = data[0x134:0x143]
    try:
        title = title_bytes.decode("ascii", errors="replace").rstrip("\x00 ")
    except Exception:
        title = repr(title_bytes)
    manufacturer = data[0x144:0x146].decode("ascii", errors="replace")
    cgb_flag = data[0x143]
    sgb_flag = data[0x146]
    cart_type = data[0x147]
    rom_code = data[0x148]
    # ROM size: 32 KiB << code (code 0..8). 0x05 -> 1 MiB.
    rom_bytes = 32768 << rom_code if rom_code <= 8 else 0
    num_banks = rom_bytes // BANK_SIZE if rom_bytes else len(data) // BANK_SIZE
    ram_code = data[0x149]
    ram_bytes = RAM_SIZES.get(ram_code, 0)
    dest = data[0x14A]
    version = data[0x14C]
    hdr_chk = data[0x14D]
    chk = 0
    for i in range(0x134, 0x14D):
        chk = (chk - data[i] - 1) & 0xFF
    global_chk = (data[0x14E] << 8) | data[0x14F]
    return RomHeader(
        entry=entry,
        logo_ok=logo_ok,
        title=title,
        title_raw=title_raw,
        manufacturer=manufacturer,
        cgb_flag=cgb_flag,
        sgb_flag=sgb_flag,
        cart_type=cart_type,
        cart_type_name=CART_TYPES.get(cart_type, f"UNKNOWN ${cart_type:02X}"),
        rom_size_code=rom_code,
        rom_size_bytes=rom_bytes,
        num_banks=num_banks,
        ram_size_code=ram_code,
        ram_size_bytes=ram_bytes,
        destination=dest,
        version=version,
        header_checksum=hdr_chk,
        header_checksum_ok=(chk == hdr_chk),
        global_checksum=global_chk,
    )


def file_offset_to_cpu(offset: int) -> tuple[int, int]:
    """Return (bank, cpu_addr) for a file offset. Bank 0/1 are ROM0 ($0000-$3FFF)."""
    bank = offset // BANK_SIZE
    within = offset % BANK_SIZE
    if bank == 0:
        return (0, within)  # $0000-$3FFF
    elif bank == 1:
        return (1, within)  # $4000-$7FFF when bank 1 mapped (also ROM0 second half)
    else:
        return (bank, 0x4000 + within)


def cpu_to_file_offset(bank: int, cpu_addr: int) -> int:
    """Inverse: bank 0 -> $0000-$3FFF; bank N>=1 -> $4000-$7FFF window."""
    if bank == 0:
        if not (0x0000 <= cpu_addr <= 0x3FFF):
            raise ValueError(f"bank 0 address out of range: ${cpu_addr:04X}")
        return cpu_addr
    else:
        if not (0x4000 <= cpu_addr <= 0x7FFF):
            raise ValueError(f"bank {bank} address out of range: ${cpu_addr:04X}")
        return bank * BANK_SIZE + (cpu_addr - 0x4000)


def bank_stats(data: bytes, bank: int) -> dict:
    start = bank * BANK_SIZE
    chunk = data[start:start + BANK_SIZE]
    if len(chunk) < BANK_SIZE:
        chunk = chunk + b"\x00" * (BANK_SIZE - len(chunk))
    ff = chunk.count(0xFF)
    zero = chunk.count(0x00)
    return {
        "bank": bank,
        "file_start": start,
        "file_end": start + BANK_SIZE - 1,
        "ff_count": ff,
        "ff_pct": ff / BANK_SIZE * 100,
        "zero_count": zero,
        "zero_pct": zero / BANK_SIZE * 100,
        "unique": len(set(chunk)),
    }


if __name__ == "__main__":
    import sys
    path = sys.argv[1] if len(sys.argv) > 1 else "Harvest Moon GB (USA) (SGB Enhanced).gbc"
    with open(path, "rb") as f:
        data = f.read()
    hdr = parse_header(data)
    print(hdr.summary())
    print(f"\nFile size: {len(data)} bytes")
    print(f"Banks in file: {len(data) // BANK_SIZE}")
