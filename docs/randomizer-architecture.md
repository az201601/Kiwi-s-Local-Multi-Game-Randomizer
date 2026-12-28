# Offline multiworld randomizer — architecture draft

Goal: Archipelago-style multiworld, several games at once, sharing one seed,
**with no server on the internet**.  This document is the design we are working
towards; it is deliberately written before the patch work so the disassembly
knows what it is looking for.

## What "offline multiworld" actually has to solve

Archipelago has three moving parts:

1. **Seed generation** — decide which item sits at which location, for all
   players at once.
2. **Inventory tracking** — know what each player has collected, so an item that
   arrives from *another* game can be delivered in-game.
3. **Transport** — move an item from the game where it was found to the game
   where it was placed.

Only (3) needs connectivity, and it only needs to reach the other players.  On a
LAN or a single machine that is localhost, a shared folder, or a serial/pipe
handoff between emulator instances.  (1) and (2) are pure computation and can be
done up front, offline, in Python.

## Shape of the system

```
           +-----------------------------+
           |  seed generator (offline)   |   Python, deterministic from a seed
           +--------------+--------------+
                          |  seed.json (multiplayer layout + spoiler log)
                          v
           +-----------------------------+
           |  patcher (offline)          |   ROM + seed.json -> patched ROM
           +--------------+--------------+   for each player
                          |
        +-----------------+-----------------+
        v                 v                 v
   patched ROM A     patched ROM B     patched ROM C
   + emulator A      + emulator B      + emulator C
        |                 |                 |
        +--------> local courier <-----------+
                   (file drop, unix socket,
                    or localhost TCP: any
                    one of these is enough)
```

### Transport: the "courier"

Three options, in increasing order of complexity.  All are offline.

1. **Save-file courier (simplest, works with any emulator).**
   The patch writes "item found at location L" into a mailbox area in cartridge
   RAM and reads incoming items from another mailbox area.  A small local daemon
   watches each emulator's `.sav` file, extracts outgoing items, routes them to
   the right player's `.sav`, and stamps them in.  No emulator integration at
   all — the emulators just need to write their save files (all of them do).
   Downside: latency until the next save.

2. **Local socket courier (best trade-off).**  Same mailboxes, but the daemon
   talks to a patched ROM that signals on a reserved I/O register or a magic
   address; a custom emulator build (or an emulator Lua/plugin API) exchanges
   the mailbox every frame.  Sub-second latency, still no internet.

3. **Shared-folder / USB-stick courier (hot-seat).**  Each player exports a
   "transmit file" and imports everyone else's at the start of a session.
   Perfectly workable for 2-4 friends who play at different times, and it needs
   no networking code whatsoever.

The generator and the courier exchange one line per event — the same
`{"player": n, "location": id, "item": id, "target": m}` tuples Archipelago
uses.  Keeping the wire format identical means an existing Archipelago
community's tooling and habits still apply.

## Harvest Moon GB: what the patch has to touch

This is where the disassembly pays off.  Work items, in dependency order:

| # | Needs | Produces |
| --- | --- | --- |
| 1 | Save-file layout + checksum (bank 0 save code, cart RAM at `$A000`) | ability to read/write a save from outside |
| 2 | Inventory structure, item IDs | the list of items that can be shuffled |
| 3 | Event/shipping/flag writes | the list of locations that can hold an item |
| 4 | The RNG (`[?]` — still to find) | deterministic seeding |
| 5 | Free ROM space + a bank-switch-safe hook | the patch itself |

Candidate location types in this game, to be confirmed against the disassembly:
shipping-bin sales, tool upgrades, house/barn upgrades, heart events, festival
results, dog/horse events, and the power-berry style collectibles if present.
Candidate items: seeds, tools, money, animals, upgrades, and "filler" like
recipes.

### Patch strategy

Prefer **data-driven patching over code rewriting**:

* Replace the per-location *contents* (the item granted) with a lookup into a
  shuffled table, so no new code runs at the point of the check.
* Hook **one** place per direction: a single routine that hands an item to the
  player (in), and a single place where a "location was checked" flag is set
  (out).  Two hooks, not two hundred.
* Keep the patch's own state in an unused slice of cart RAM, and carry a
  version byte + checksum so a stale mailbox cannot corrupt a save.
* Never break `$DFF7` (the CGB detection byte) or the input record/replay
  buffers at `$CBF0`/`$CBF1`.

### Goal

Harvest Moon GB has an obvious long-term goal (a successful farm at the end of
some number of years), which makes a clean "reach year N with $X earnings"
completion condition possible, with items from other worlds required along the
way.

## Multi-game support

Each game supplies one Python module implementing a small interface:

```python
class Game:
    name: str
    locations: list[Location]   # id, human name, region/rule
    items: list[Item]           # id, human name, classification
    def generate_logic(self, world, rng): ...   # access rules
    def patch(self, rom: bytes, seed: Seed) -> bytes: ...
    def read_save(self, sav: bytes) -> SaveState: ...
```

The generator is game-agnostic: it takes every game's locations and items,
applies the access rules, and produces the multiworld layout.  That is the same
split Archipelago uses, and it is what makes "add game N+1" a bounded job instead
of a rewrite.

## Milestones

1. **M0 — understand the ROM.**  Bank 0 traced, save format mapped, RNG found.
   *(in progress)*
2. **M1 — single-game solo randomizer.**  Shuffle Harvest Moon's own items
   among its own locations, patch, play, verify the goal.  No multiworld yet.
   This proves the hooks work before any transport exists.
3. **M2 — two-player LAN multiworld.**  Socket courier, two emulator instances,
   items crossing between them.
4. **M3 — save-file courier** for hot-seat play with plain emulators.
5. **M4 — second game**, to prove the game interface is really generic.

Every milestone should be playable end to end.  Nothing in this design needs a
network connection beyond the player's own machine.
