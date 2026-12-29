# Disassemblies

Reverse-engineered, offline disassemblies of the games supported by the local
Archipelago-like randomizer. Each game gets its own folder:

```
Disassemblies/
└── <Game Name>/
    ├── README           ← ROM facts, memory model, conventions, progress
    ├── tools/           ← stdlib-only Python tooling (no network, no deps)
    └── listings/        ← generated assembly listings, one file per ROM bank
```

The first supported game is **Harvest Moon GBC** — see
[`Harvest Moon GBC/`](Harvest%20Moon%20GBC/).

## Principles

* **Offline**: every tool is pure Python 3 standard library. Nothing downloads
  or requires a package.
* **Reproducible**: listings are regenerated from the ROM by a script, so the
  decode is never hand-edited and can be re-derived after any change.
* **Bank-aware**: Game Boy ROMs are disassembled per 16 KiB bank, with
  cross-bank calls resolved through the cartridge's own bank-switch tables.
* **Code/data separation**: a recursive control-flow trace from the CPU entry
  points decides what is code; everything else is emitted as data, so the
  listing never silently desyncs.

## Adding a new game

1. Create `Disassemblies/<Game Name>/`.
2. Add the ROM (or document where it comes from) and a `README` with the header
   fields.
3. Reuse `tools/sm83.py` (SM83 decoder) for any Game Boy / Game Boy Color game.
   For other consoles, add a matching decoder under `tools/`.
4. Write a `disasm.py` that seeds the CPU entry points and any dispatch tables
   the game uses, then emit per-bank listings.
5. Record progress and open questions in the game's `README`.
