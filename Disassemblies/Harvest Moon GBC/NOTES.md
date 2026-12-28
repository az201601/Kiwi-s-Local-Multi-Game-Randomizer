# Harvest Moon GB (USA) (SGB Enhanced) — disassembly notes

Everything in this file was read out of the ROM by hand and cross-checked with
`tools/` (see *How this was verified* at the bottom).  Anything that is still an
inference is marked `[?]`; anything the emulator confirmed is marked
**[verified]**.

* ROM: `Harvest Moon GB (USA) (SGB Enhanced).gbc`
* MD5 `498c0a50a5e5cde16127617a97ad6162`, 1 MiB, 64 banks
* Header: `HARVEST-MOON GB`, CGB-enhanced (`$80`), SGB support (`$03`),
  MBC3+TIMER+RAM+BATTERY (`$10`), 8 KiB cart RAM, overseas, version 0.
  Header and global checksums both pass.

## Where the disassembly lives

| File | What it is |
| --- | --- |
| `bank_000.asm` | Generated disassembly of bank 0 (`$0000-$3FFF`). Reassembly is byte-exact. |
| `symbols.json` | Hand-written names for addresses (`$2150` → `JumpFar`, …). |
| `annotations.json` | Hand-written commentary, keyed by address. |
| `game.json` | Per-game config: ROM path, which banks to emit, seeds, declared tables. |

Regenerate with:

```sh
python3 tools/disasm_rom.py --game "Disassemblies/Harvest Moon GBC/game.json" --all
python3 tools/selftest.py        # re-assembles every bank and diffs against the ROM
```

Never edit the `.asm` by hand: edit `annotations.json` / `symbols.json` and
regenerate, otherwise the next run throws your edits away.

## Progress

Bank 0: **3.4 KiB of 16 KiB classified as code (21 %)**, 0 invalid opcodes.
That is everything reachable from the reset vector, the interrupt vectors, the
sound-command table and a handful of curated entry points.  The rest of bank 0
is real code that is only reachable *from other banks* (see *Next steps*), plus
graphics/tables in the `$0297-$216B` hole.

Banks 1-63: not started.  Bank 7 and bank 30 are the obvious next targets (the
main loop already calls into bank 7, and the sound data lives in bank 30).

## Hardware behaviour the ROM depends on

### Bank switching

| Register | Use in this ROM |
| --- | --- |
| `$0000-$1FFF` | MBC3 RAM/RTC enable. `$0A` written at `$0192` before touching cart RAM. |
| `$2000-$3FFF` | ROM bank select. **The game always writes this via `$2100`**, never `$2000` — same register, different alias. |
| `$4000-$5FFF` | RAM bank select (`$4000` alias is used at `$0158`, `$01E3`, `$21A9`). |
| `$6000-$7FFF` | RTC latch (`1` written at `$0197`). |

**Every switchable bank starts with its own bank number.**  Bank 1 begins with
`$01`, bank 2 with `$02`, … bank 63 with `$3F`.  Verified across all 63 banks.
That is why `JumpFar` can read the current bank back with `ld a,($4000)`.

### Memory map as used by the game

HRAM (`$FF80-$FFFE`):

| Address | Meaning |
| --- | --- |
| `$FF80-$FF89` | OAM-DMA routine, copied there at boot from `$2250`. **[verified]** |
| `$FF8A` | current joypad state |
| `$FF8B` | newly pressed buttons this frame |
| `$FF8C` | joypad state from the previous frame |
| `$FF8D` | VBlank handshake: `0` = this frame still needs servicing |
| `$FF97`, `$FF9A` | cleared by the main loop every frame, purpose unknown `[?]` |
| `$FFA4` | joypad sample / VRAM fill byte (the "blank" attribute value) |
| `$FFA5` | saved ROM bank, used by `ReadJoypad` |

WRAM (`$C000-$DFFF`), so far identified:

| Address | Meaning |
| --- | --- |
| `$C0A0` | shadow of `IE` |
| `$C0A2` | shadow of `LCDC` (written by `LCDOn` at `$2273`) |
| `$C0A6` | "a frame has completed" flag, set by the VBlank handler, cleared by the main loop |
| `$C0A7` | current sound/BGM command (starts at `$20`) **[verified]** |
| `$C0BB` | "this is a CGB" flag |
| `$C0BC` | per-platform sound offset: `0` on CGB, `$2A` on DMG |
| `$C500` | cleared once per main-loop iteration `[?]` |
| `$CBEE/$CBEF` | 16-bit cursor for the input record/replay buffer |
| `$CBF0` | input *record* enable |
| `$CBF1` | input *replay* enable |
| `$CBF2/$CBF3` | base address of the replay buffer |
| `$CBF4` | RAM bank of the replay buffer |
| `$CBF5` | ROM bank of the replay buffer |
| `$D300-$D3A5` | sound driver state |
| `$D397`, `$D39C-$D39E` | sound driver counters |
| `$DD00` | start of the second WRAM block (wiped at `$0172`) |
| `$DFEF` | stack pointer, set twice (at `$0160` and `$01B5`) |
| `$DFF7` | the byte the boot ROM left in `A` (`$11` = CGB, `$01` = DMG) **[verified]** |

Cartridge RAM (`$A000-$BFFF`): the input record/replay buffer lives at `$A000`
plus the cursor at `$CBEE/$CBEF` `[?]`.  The save-file layout is **not** mapped
yet — that is the next big job, and the randomizer needs it.

### CGB detection

The game reads the register the boot ROM leaves behind (`A = $11` on CGB),
stashes it in `$DFF7` before WRAM is cleared, and later tests it against `$11`.
There is no `$0143` flag sniffing at runtime.  This matters for the randomizer:
a patch must not disturb `$DFF7` or the game will take the DMG path.

### Interrupts

| Vector | Target | Notes |
| --- | --- | --- |
| `$0040` VBlank | `$04C7` | the only handler doing real work |
| `$0048` STAT | `$3311` | tail jump |
| `$0050` Timer | `$33F9` | tail jump |
| `$0058` Serial | `$3408` | tail jump |
| `$0060` Joypad | — | bare `reti`; the joypad is polled in the VBlank handler instead |

The VBlank handler runs with the LCD on, sets `LCDC` bit 1 (8×16 sprites),
runs OAM DMA from `$C000`, samples the joypad and sets `$C0A6`.  In the first
150 frames after boot it only fires about 30 % of the time, because the main
loop keeps the LCD switched off while it works. **[verified]**

## Calling conventions

Three call mechanisms, all of them worth knowing before touching anything:

1. **`rst $08` — far call with an inline table** (`FarCallDispatch`, `$216C`).
   ```asm
       call SomeRoutine        ; A = index
       rst  $08
       db   <lo>, <hi>, <bank> ; entry 0
       db   <lo>, <hi>, <bank> ; entry 1
   ```
   The handler uses its own return address as the table base, so entry *N* sits
   at `(address after the rst) + 3*N`.  Return lands on the byte after the
   entry, not after the table.

2. **`call $217F` — `JumpFar(HL = address, A = bank)`** (`$217F`).  Saves the
   current bank, maps `A`, jumps to `HL`, restores the bank.  Preserves `BC`
   only; callers that need `AF`/`HL` push them first:
   ```asm
       push hl
       push af
       ld   l, $27
       ld   h, $25
       ld   a, $00
       call JumpFar            ; = call $2527 in bank 0
       pop  af
       pop  hl
   ```

3. **`rst $00` — 16-bit table jump** (`TableJump`, `$2160`): `HL = (ret) + 2*A`,
   then `jp hl`.  A plain `dw` table, indexed by `A`.

`RST $38` is `HL += A` but nothing traced so far uses it.

## The boot sequence, in order

```
$0100  EntryPoint      nop / jp $0150
$0150  Start           stash boot-ROM A in $DFF7, banks to 0/0/1, SP, clear HRAM
                       and $DD00, install DMA routine, blank palettes, sound init
$0192                  enable cart RAM, latch RTC, boot button check ($2430)
$01B0  SystemInit      IE = 0, wipe HRAM + WRAM + VRAM, reinstall DMA routine,
                       pick CGB path ($01ED) or DMG path ($01F9)
$0202  Init_SoundAndMode  sound command $20, first far calls into bank 7
$0217  MainLoop        per frame: LCD off -> work -> LCD on -> wait for $C0A6
```

## Routines identified so far

| Address | Name | Notes |
| --- | --- | --- |
| `$0061` | `SoundCommand_Call` | `A` = command, dispatches through `$0066` |
| `$04C7` | `VBlank_Handler` | sprites 8×16, OAM DMA, joypad, `$C0A6` |
| `$0DA9` | `WaitVRAMWindow` | delays on `LY` before VRAM writes |
| `$2160` | `TableJump` | `rst $00` target |
| `$216C` | `FarCallDispatch` | `rst $08` target |
| `$217F` | `JumpFar` | the standard far call |
| `$2195` | `ReadJoypad` | polls P1, supports record/replay |
| `$222F` | `SetJoypadState` | computes held / pressed / previous |
| `$2242` | `InstallHRAMRoutines` | copies `$2250` → `$FF80` |
| `$225A` | `WaitVBlank_LCDOff` | disables the VBlank IRQ while turning the LCD off |
| `$2273` | `LCDOn` | `LCDC = ($C0A2)` |
| `$2282` | `MemClear` | zero `BC` bytes at `HL`, most-called routine in bank 0 |
| `$228A` | `ClearTileMapBank0` | 1024 bytes at `$9800` |
| `$229E` | `FillTileMapBank1` | same area, value from `$FFA4` |
| `$2430` | `BootButtonCheck` | P1 strobe + delay, returns carry |
| `$2527` | `SoundInit` | `NR52`, `NR51 = NR50 = $77` |
| `$25CE` | `SoundPlay` | 4-byte record from bank 30 at `$4001 + 4*id` |
| `$3F6C` | `CopyTile_Bank` | tile copy with bank switch |
| `$3F7C` | `CopyTile` | 16 bytes ROM → `$8000 + E*16` |
| `$3FBA`…`$3FE5` | sound one-shots | `ld a,<id>` then the common tail at `$3FDC` |

### Sound data

`SoundPlay` maps ROM bank 30 (`$1E`) and reads a 4-byte record at
`$4001 + 4 * sound_id`: one slot-index byte followed by three data bytes, copied
into the driver slots at `$D300 + index`.  A slot holding `$FF` is empty.

## Open questions

1. **`$25C5` / `$25C8` / `$25CB`** are three consecutive `call $25CE`
   instructions, and execution really does cascade through all three before
   falling into `SoundPlay`'s body at `$25D1`.  An emulator confirms the game
   returns to its caller correctly, but on paper the stack is unbalanced.
   Do not "fix" this until it is understood.
2. **`$2279`** is a 9-byte routine (`STAT = 0; IE = ($C0A0)`) that nothing
   traced so far copies into HRAM or calls.  Where does it get used?
3. **`$C0BC`** is added to the sound command on the DMG path (`$2A`).  Whether
   that is a per-platform sound offset or something else is unresolved.
4. **`$0ECE`** is what sound commands 1-5 dispatch to; it looks like a music
   state machine keyed on `$B8A0` / `$B884`.
5. **Untraced but definitely code in bank 0**: `$02BB`, `$03FE`, `$0A19`,
   `$0CCE`, `$151D`, `$1658`, `$16D1`, `$1D26`, `$3FA2`, `$3FB0`… only reachable
   from other banks.  `tools/xref_report.py` lists the callers.

## Next steps

1. **Bank-aware tracing.**  Bank 0's remaining code is called from banks 1-63,
   and bank 7 is already called by the main loop.  The tracer currently knows
   only "fixed bank" and "switchable window"; it needs to follow
   `ld a,N / ld ($2100),a / call …` sequences so a call through the window is
   resolved to the right bank.  That is the single biggest unlock.
2. **Map the save file.**  Find the cart-RAM checksum/validity check, the field
   layout, and the checksum patch point.  The randomizer needs this first.
3. **Locate the random number generator** (probably a counter mixed by the
   frame loop) — the randomizer wants to seed it deterministically.
4. **Item and event flags.**  Inventory structure, shipping bin, heart events.
5. Then the payload work: see `docs/randomizer-architecture.md`.

## How this was verified

* `tools/selftest.py` re-assembles every emitted `.asm` and diffs it against the
  ROM byte for byte.  A wrong opcode length anywhere would fail this.
* `tools/verify.py` boots the ROM in PyBoy (an optional dev dependency) and
  reports memory values and execution counts at chosen addresses.  Every
  **[verified]** above came from it, for example:
  `$DFF7 = $11`, `$C0BB = 1`, `$C0BC = 0`, `$C0A7 = $20`, `$FF80 = 3E C0 E0 46…`.
* `tools/xref_report.py` dumps every `call`/`jp` in the whole ROM that points at
  a given address, with the surrounding bytes, which is how the "definitely
  code" list above was built.
* Manual reasoning for everything else.  If a claim here is wrong, the fix is
  to correct the note *and* the corresponding entry in `annotations.json`.
