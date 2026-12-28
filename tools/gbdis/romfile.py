"""Game Boy ROM container: header parsing, checksums, bank access."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from typing import Dict, List, Optional

BANK_SIZE = 0x4000

MBC_TYPES: Dict[int, str] = {
    0x00: "ROM ONLY",
    0x01: "MBC1",
    0x02: "MBC1+RAM",
    0x03: "MBC1+RAM+BATTERY",
    0x05: "MBC2",
    0x06: "MBC2+BATTERY",
    0x08: "ROM+RAM",
    0x09: "ROM+RAM+BATTERY",
    0x0B: "MMM01",
    0x0C: "MMM01+RAM",
    0x0D: "MMM01+RAM+BATTERY",
    0x0F: "MBC3+TIMER+BATTERY",
    0x10: "MBC3+TIMER+RAM+BATTERY",
    0x11: "MBC3",
    0x12: "MBC3+RAM",
    0x13: "MBC3+RAM+BATTERY",
    0x19: "MBC5",
    0x1A: "MBC5+RAM",
    0x1B: "MBC5+RAM+BATTERY",
    0x1C: "MBC5+RUMBLE",
    0x1D: "MBC5+RUMBLE+RAM",
    0x1E: "MBC5+RUMBLE+RAM+BATTERY",
    0x20: "MBC6",
    0x22: "MBC7+SENSOR+RUMBLE+RAM+BATTERY",
    0xFC: "POCKET CAMERA",
    0xFD: "BANDAI TAMA5",
    0xFE: "HuC3",
    0xFF: "HuC1+RAM+BATTERY",
}

ROM_SIZES = {n: (32 * 1024) << n for n in range(9)}       # 0x00..0x08
RAM_SIZES = {0x00: 0, 0x01: 2 * 1024, 0x02: 8 * 1024, 0x03: 32 * 1024,
             0x04: 128 * 1024, 0x05: 64 * 1024}


@dataclass
class RomHeader:
    title: str
    cgb_flag: int
    new_licensee: str
    sgb_flag: int
    cart_type: int
    rom_size_code: int
    ram_size_code: int
    destination: int
    old_licensee: int
    version: int
    header_checksum: int
    global_checksum: int

    @property
    def cart_type_name(self) -> str:
        return MBC_TYPES.get(self.cart_type, f"unknown ($%02X)" % self.cart_type)

    @property
    def rom_size_bytes(self) -> int:
        return ROM_SIZES.get(self.rom_size_code, 0)

    @property
    def ram_size_bytes(self) -> int:
        return RAM_SIZES.get(self.ram_size_code, 0)

    @property
    def cgb_name(self) -> str:
        return {0x80: "CGB-enhanced", 0xC0: "CGB-only"}.get(self.cgb_flag, "DMG (mono)")

    @property
    def sgb_name(self) -> str:
        return "SGB support" if self.sgb_flag == 0x03 else "no SGB"

    @property
    def destination_name(self) -> str:
        return {0x00: "Japan", 0x01: "overseas"}.get(self.destination, "unknown")


class Rom:
    """A loaded ROM image plus bank-level access helpers."""

    def __init__(self, data: bytes, path: Optional[str] = None) -> None:
        self.data = data
        self.path = path

    @classmethod
    def load(cls, path: str) -> "Rom":
        with open(path, "rb") as fh:
            return cls(fh.read(), path)

    # -- basics ----------------------------------------------------------
    def __len__(self) -> int:
        return len(self.data)

    @property
    def num_banks(self) -> int:
        return len(self.data) // BANK_SIZE

    def md5(self) -> str:
        return hashlib.md5(self.data).hexdigest()

    def sha1(self) -> str:
        return hashlib.sha1(self.data).hexdigest()

    # -- header ----------------------------------------------------------
    def header(self) -> RomHeader:
        d = self.data
        raw_title = d[0x0134:0x0144]
        # The CGB flag overlaps the last title byte in some ROMs; drop trailing
        # zeroes and control bytes so the title prints cleanly.
        title = raw_title.split(b"\x00")[0]
        if title and title[-1] in (0x80, 0xC0):
            title = title[:-1]
        return RomHeader(
            title=title.decode("ascii", "replace").strip(),
            cgb_flag=d[0x0143],
            new_licensee=d[0x0144:0x0146].decode("ascii", "replace"),
            sgb_flag=d[0x0146],
            cart_type=d[0x0147],
            rom_size_code=d[0x0148],
            ram_size_code=d[0x0149],
            destination=d[0x014A],
            old_licensee=d[0x014B],
            version=d[0x014C],
            header_checksum=d[0x014D],
            global_checksum=(d[0x014E] << 8) | d[0x014F],  # stored big-endian
        )

    def computed_header_checksum(self) -> int:
        x = 0
        for byte in self.data[0x0134:0x014D]:
            x = (x - byte - 1) & 0xFF
        return x

    def computed_global_checksum(self) -> int:
        total = sum(self.data) - self.data[0x014E] - self.data[0x014F]
        return total & 0xFFFF

    def header_ok(self) -> bool:
        return self.computed_header_checksum() == self.header().header_checksum

    def global_checksum_ok(self) -> bool:
        return self.computed_global_checksum() == self.header().global_checksum

    # -- banks -----------------------------------------------------------
    def bank(self, n: int) -> bytes:
        if not 0 <= n < self.num_banks:
            raise IndexError(f"bank {n} out of range (ROM has {self.num_banks})")
        return self.data[n * BANK_SIZE:(n + 1) * BANK_SIZE]

    def entry_point_jump(self) -> int:
        """Target of the `jp` at $0100 (the cartridge entry point)."""
        if self.data[0x0101] != 0xC3:
            raise ValueError("entry point is not a plain `jp a16`")
        return self.data[0x0102] | (self.data[0x0103] << 8)

    def nintendo_logo_ok(self) -> bool:
        expected = bytes.fromhex(
            "CEED6666CC0D000B03730083000C000D0008111F8889000EDCCC6EE6"
            "DDDDD999BBBB67636E0EECCCDDDC999FBBB9333E"
        )
        return self.data[0x0104:0x0134] == expected

    # -- reporting -------------------------------------------------------
    def summary_lines(self) -> List[str]:
        h = self.header()
        lines = [
            f"title              : {h.title!r}",
            f"cartridge type     : $%02X  {h.cart_type_name}" % h.cart_type,
            f"ROM size code      : $%02X  {h.rom_size_bytes // 1024} KiB "
            f"({self.num_banks} x 16 KiB banks)" % h.rom_size_code,
            f"RAM size code      : $%02X  {h.ram_size_bytes // 1024} KiB" % h.ram_size_code,
            f"flags              : {h.cgb_name}, {h.sgb_name}, {h.destination_name}",
            f"licensee           : old $%02X / new {h.new_licensee!r}" % h.old_licensee,
            f"version            : $%02X" % h.version,
            f"header checksum    : $%02X (computed $%02X) %s"
            % (h.header_checksum, self.computed_header_checksum(),
               "OK" if self.header_ok() else "MISMATCH"),
            f"global checksum    : $%04X (computed $%04X) %s"
            % (h.global_checksum, self.computed_global_checksum(),
               "OK" if self.global_checksum_ok() else "MISMATCH"),
            f"nintendo logo      : {'OK' if self.nintendo_logo_ok() else 'MISMATCH'}",
            f"entry point        : jp ${self.entry_point_jump():04X}",
            f"md5                : {self.md5()}",
            f"sha1               : {self.sha1()}",
        ]
        return lines
