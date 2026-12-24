# Trainer Statistics

The board records every throw's context in a local database and can show per-mode stats
from it. Collection shipped in trainer 0.3.83. The stats views read this store.

## Where the data lives

- **`<out-dir>/stats.db`** (`/var/lib/ocd-core/stats.db` on a board) — the board's local-first
  record, the source of truth for its stats. SQLite WAL; tables `games`, `throws`, `derived`.
  Durable data: lives with the outbox on the SD, never the ramdisk.
- **Central `game_throw.context` + `captured_ts`** — the same context rides on every throw
  upload as a backup and for aggregation across boards. An older board sends neither (NULL).
- **Player ID (optional, since 0.3.87):** 12 BIP-39 words become a NIP-06 npub. The optional
  central service stores the npub-to-name binding (`player_identity`). `POST /v1/identity/restore`
  (signed) returns the player's games and throws; the board rebuilds `stats.db` with
  `backfilled=1`. Key file: `/var/lib/ocd-core/identities/<player>.nsec`, mode 0600.

## What every throw records (`throws.context`)

Pre-apply (what the dart was facing), from `Game.throw_context()`:
- every mode: the mode-specific target/progress fields (see `trainer/games/*.py`)
- x01 / match501 / checkout: `remaining_before`, `route`, `intent_rule`
  (`{label, sector, ring, source: route|default}`), `at_double`, `double_target`;
  match501 adds `leg`, `thrower`, `opponent_remaining`, `pressure`

Post-apply (what the dart did), merged in by the server (`_context_outcome`):
- `bust`, `counted` (false for darts into a dead/busted visit), `won`, `leg_won`,
  `checkout_made`, `halved`, `game_over`, `remaining_after`

**Checkout % (Phase 3) is defined as: checkouts ÷ darts with `at_double=true`** — the standard
definition, comparable with Autodarts. `at_double` ⇔ remaining ∈ {2,4,…,40} ∪ {50}.

## Nothing-lost rules

- `/undo` marks the row `voided=1` (and logs an `undo` event) — never deletes.
- A new game marks a still-active run `abandoned`; its throws stay.
- Busted darts are recorded with flags — a bust is a stat, not noise.
- Capture facts are immutable; anything inferred later (Phase 2's `derived` table) is stored
  separately, versioned, and recomputable.
- A `stats.db` failure never costs the dart: label.json + the central submit are independent.

## An older receiver

An older receiver that ignores unknown fields still accepts the throw. Context is stored only
once that receiver knows the columns. The board keeps the throw either way.
