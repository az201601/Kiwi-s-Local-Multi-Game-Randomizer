# Kiwi's Local Multi-Game Randomizer

An offline, multi-game, multiworld randomizer in the spirit of Archipelago — but
with no server and no internet connection. Several people (or several game
instances) can share a randomized seed locally, on one machine or over a LAN,
and items found in one game show up in another.

The project starts with **Harvest Moon GB (USA) (SGB Enhanced)** for the Game
Boy Color, because it is small, well-behaved and has a save format that can be
manipulated from outside the emulator.

## Status

Working on the disassembly first — nothing can be randomized that has not been
understood. Current state:

| Area | State |
| --- | --- |
| Disassembly tooling (`tools/`) | Working: decoder, encoder, tracer, emitter, self-tests |
| Harvest Moon bank 0 (`$0000-$3FFF`) | 21 % traced, annotated, byte-exact reassembly verified |
| Harvest Moon banks 1-63 | Not started |
| Save-file layout | Not mapped yet |
| Randomizer patch | Not started |
| Multiworld transport design | Drafted in `docs/randomizer-architecture.md` |

## Layout

```
Harvest Moon GB (USA) (SGB Enhanced).gbc   the ROM under study (1 MiB, 64 banks)
Disassemblies/Harvest Moon GBC/
    game.json          per-game config: ROM path, regions, seed entry points
    bank_000.asm       generated disassembly of bank 0 (byte-exact)
    symbols.json       hand-written names for addresses
    annotations.json   hand-written commentary, keyed by address
    NOTES.md           what is known, guessed and next
docs/
    disassembly-tooling.md    how the tools work and the rules for annotations
    randomizer-architecture.md  how the offline randomizer will fit together
tools/
    disasm_rom.py      disassemble a bank / region, write .asm
    rominfo.py         ROM header, checksums, bank summary
    selftest.py        opcode round-trip + byte-exact .asm reassembly
    xref_report.py     every call/jp in the ROM pointing at an address
    verify.py          boot the ROM in PyBoy and check hypotheses
    gbdis/             the library: opcodes, disasm, assemble, trace, emit, xrefs
```

## Quick start

```sh
# what is this ROM?
python3 tools/disasm_rom.py --rom "Harvest Moon GB (USA) (SGB Enhanced).gbc" --info

# look at the boot code in the terminal
python3 tools/disasm_rom.py --game "Disassemblies/Harvest Moon GBC/game.json" \
    --bank 0 --listing --from 0x0150 --to 0x01A1

# regenerate the disassembly, then prove it still matches the ROM
python3 tools/disasm_rom.py --game "Disassemblies/Harvest Moon GBC/game.json" --all
python3 tools/selftest.py
```

Only Python 3.11+ is required. `pip install pyboy` additionally enables
`tools/verify.py`, which boots the ROM headless to check that what the
disassembly *says* is what the game actually *does*.

## Ground rules for this repo

* **Never edit a generated `.asm`.** Edit `symbols.json` / `annotations.json` /
  `game.json` and regenerate. `tools/selftest.py` must keep passing: every bank
  is re-assembled and compared with the ROM byte for byte.
* **Mark your uncertainty.** `[?]` in a note means "inference"; a note that
  cites the emulator means verified behaviour. Silent guessing is how
  disassemblies rot.
* **Small, reviewable passes.** One contiguous region per change, with the RAM
  or ROM addresses it touches named in `symbols.json`.

See `Disassemblies/Harvest Moon GBC/NOTES.md` for the current findings.
