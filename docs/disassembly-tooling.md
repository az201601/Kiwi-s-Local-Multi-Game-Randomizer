# Disassembly tooling

The `tools/` directory is a small, dependency-free Game Boy disassembly toolkit.
It exists so the project does not depend on an external assembler, disassembler
or internet connection — the same constraint the randomizer itself has.

```sh
python3 tools/selftest.py                    # must pass before every commit
python3 tools/disasm_rom.py --help
python3 tools/rominfo.py ROM.gbc             # header, checksums, bank table
```

## The library (`tools/gbdis/`)

| Module | Responsibility |
| --- | --- |
| `opcodes.py` | the SM83 instruction set as data: mnemonic + operand descriptors |
| `disasm.py` | bytes → `Instruction` objects → rgbasm-style text |
| `assemble.py` | text → bytes (the inverse, used for verification) |
| `romfile.py` | ROM container: header parsing, checksums, bank access |
| `trace.py` | recursive-descent code discovery |
| `xrefs.py` | ROM-wide `call`/`jp` scan, routine plausibility probe |
| `emit.py` | traced region → `.asm` file, including declared data tables |

The opcode table is the single source of truth: both the decoder and the
encoder are generated from it, so they cannot drift apart.  `selftest.py` checks
all 512 opcodes round-trip, plus a set of hand-written known-good encodings.

## How code is found

A linear sweep of a Game Boy ROM is worthless: code and data are interleaved,
and a single wrong length cascades into nonsense for the rest of the bank.  So
`trace.py` does a recursive descent from known entry points and follows control
flow — fall-through, `jr`, `jp`, `call`, `rst`, and conditional variants — and
stops at `ret`/`reti`/`jp`/`halt`/`stop`.  Anything never reached is emitted as
`db` and stays visible as unclassified data instead of being invented into code.

Entry points come from three places:

1. `game.json` → `regions[].seeds` — hand-curated addresses.
2. The RST and interrupt vectors `$00`/`$08`/…/`$60`, when the byte there is not
   `$FF` filler.
3. `game.json` → `regions[].tables` — declared jump tables.  Each entry's target
   is treated as a routine entry point, which is how the `rst $08` far-call
   table at `$0066` got its 11 routines discovered automatically.

A seed that lands in the middle of an already-decoded instruction is rejected:
that alignment is impossible, so it is a false positive, not a new routine.

`--discover` additionally scans the whole ROM for `call`/`jp` targets into the
region and probes each one for plausibility.  **It is off by default and should
stay off until it is smarter**: graphics data contains plenty of byte pairs that
look like a `call`, so it more than triples the code size of bank 0 with
invented instructions.  Use `tools/xref_report.py` to vet candidates by hand and
put the real ones in `game.json`.

## How the output is verified

`selftest.py` re-assembles every generated `bank_XXX.asm` and compares the
result with the ROM byte for byte.  That catches every wrong opcode length,
wrong operand order and wrong immediate encoding, and it means a bank file can
never silently drift from the ROM.  It also means `db` blocks are held to the
same standard as instructions.

`tools/verify.py` (needs `pip install pyboy`) boots the ROM headless and reports:

```sh
python3 tools/verify.py --rom ROM.gbc --frames 200 --watch 0xDFF7,0xC0BB
python3 tools/verify.py --rom ROM.gbc --hooks 0x25C5,0x25C8 --hook-log 40
```

Use it whenever a note says "this routine is called once per frame" or "this
byte holds the current bank" — those claims should be measured, not assumed.

## Annotations and symbols

`symbols.json` maps an address to a name; `annotations.json` maps an address to
a list of comment lines emitted directly above that instruction.  Both are keyed
by hex string:

```json
{
  "0x216C": [
    "=== FarCallDispatch (RST $08 target) ===",
    "",
    "Far call through an inline table of 3-byte entries ..."
  ]
}
```

Style rules that keep this readable:

* `=== Name ===` as the first line of a routine's annotation, then a blank
  comment line, then prose.
* Say what a register/flag means at that point, not just what the instruction
  does — `ld ($4000),a` is "select RAM bank 0", not "store A".
* `[?]` marks an inference.  Cite a fact from `verify.py` explicitly.
* Long explanations belong in `NOTES.md`; the annotation gets a one-line pointer.

## Adding the next game

1. Add the ROM under the repo root (or point `game.json` at wherever it lives).
2. Create `Disassemblies/<Game>/game.json` with the ROM path, one region per
   bank you want emitted, and the reset/interrupt seeds.
3. Empty `symbols.json` and `annotations.json` are fine to start.
4. Run `disasm_rom.py --all` then `selftest.py`.  If the self-test fails on a
   bank, the seed list is wrong — not the disassembler.

The toolkit is game-agnostic; nothing in `gbdis/` knows about Harvest Moon
except the seeds and tables in a game config.
