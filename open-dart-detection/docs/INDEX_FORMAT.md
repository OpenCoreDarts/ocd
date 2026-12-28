# Lists from signed results — draft

**This is a draft.** The program works, but nobody builds on these lists yet, so their format can
still change.

Do you want to use them for your club? Say so at
[github.com/opencoredarts/ocd/discussions](https://github.com/opencoredarts/ocd/discussions), so
that we don't change the format without you.

A signed result ([`RESULT_FORMAT.md`](RESULT_FORMAT.md)) can be checked by anyone. So anyone can also
collect results and build lists from them: the best legs, the highest finishes, the averages.

This page says exactly how, so that two people with the same results get the same lists, byte for
byte. Nobody has to use somebody else's list, and nobody has to ask a server.

It describes the code as built (`trainer/indexer/`). Where this page and the code disagree, the
code wins and this page is the bug.

## 1. Try it

**Take the results out of a board.** Run this on the board. It can keep playing:

```bash
sudo ocd-core export-results > results.jsonl
```

The file holds every result this board has signed, with the names of the players. So treat it like a
list of members, and pass it on only when the players agree.

Games in which a player had Stats switched off are not in it. The command says how many it left out.

For several boards, put one such file per board into a folder and give the folder instead of the file.

**Build the lists** on any computer with this repository and the Python packages `coincurve` and
`mnemonic`. They go into a new folder:

```bash
python3 -m trainer.indexer build --in results.jsonl --out lists --show players.txt
```

`players.txt` names the players who may be shown, one public key per line. Nobody else appears in
any list. In a club where everybody agreed, show all of them:

```bash
python3 -m trainer.indexer build --in results.jsonl --out lists --show-everyone
```

For a year, a month or a week, name the periods you want:

```bash
python3 -m trainer.indexer build --in results.jsonl --out lists --show-everyone --period 2026 --period 2026-12 --period 2026-W53
```

An archive ([`ARCHIVE_FORMAT.md`](ARCHIVE_FORMAT.md)) works as input too, once it is unlocked.

The folder then holds one file per list and `summary.json`. The summary says how many results
count, and gives a reason for every event that was left out. If that was an end or a key change, it
names it under `by`.

## 2. Which results count

Every event has to pass the checks in `RESULT_FORMAT.md` §5 to §7. If one does not, the summary
shows the code of that check. These are the reasons that come on top:

| code | why the event is left out |
|---|---|
| `replaced` | a newer valid version of it counts |
| `equivocation` | the board signed two different 1701 events for one game |
| `no_original` | the result it corrects is missing or does not count |
| `no_pass` | no result here was played under this pass |
| `retired_key` | signed after the board had retired this key |
| `time_unknown` | the board did not know the time |
| `bad_time` | the game ended before 1970 or after the year 9999 |
| `unpinned_rules` | the rules of this game have no fixed version yet |
| `not_finished` | nobody finished the game |
| `not_chosen` | a board list the reader did not choose |

Only the times inside the events are used, never the time a reader received one. Otherwise two
readers with the same events could disagree.

So a key change (1716) counts from the date in it, also when the old key signed results after that
date. A second result for a game that was signed after the key change takes nothing away from the first.

For `equivocation` a second 1701 event with a valid `id` and signature and the same `run` is enough, also
when it fails the checks after that. The first result then does not count either.

A game counts when it started before each player's pass had ended, and an end by the player counts from
the date in it.

An end by the board counts from the newest result or correction it signed under that pass, if that is
later. One that passes the checks but does not count itself is included.

## 3. A list of boards: kind 30704

A signature proves which board recorded a game, not that the darts were thrown. So somebody who
knows the boards can sign a list of the ones they vouch for. That person is the curator.

Any key can sign such a list, and every reader chooses which lists to use. Without one, no result
is called verified.

| part | value |
|---|---|
| `kind` | `30704` |
| `content` | empty |
| first tag | `["d", "tb/<name>"]`, the name in small letters, digits and `-`, at most 32 |
| second tag | `["v", "1"]` |
| then, per entry | `["board", <K>, <since>, <until>, <tainted from>]` |

The times are Unix seconds, written as text. `until` and `tainted from` may be empty. At most 5,000
entries, in the order of K and then `since`. The entries of one board must not overlap.

A result is **verified** when its game started at `since` or later and ended by `until`. It is not
when the board is tainted on any of the lists you use and the game or the signature is not older.

Of several lists with the same signer and name, the newest counts; of two with the same time, the
one with the lower `id`. A board that gets a new key needs a new entry.

Make a list, with your key in a file only you can read:

```bash
python3 -m trainer.indexer lists make --name club --board "$BOARD:1790000000" --sign-key curator.key > club.json
```

Check a list somebody sent you:

```bash
python3 -m trainer.indexer lists check club.json
```

Use it. The list itself goes in with the results:

```bash
python3 -m trainer.indexer build --in results.jsonl --in club.json --out lists --show-everyone --curator "$CURATOR=club"
```

## 4. What every list looks like

A list is a Nostr event. Its content is one JSON object in canonical form
(`RESULT_FORMAT.md` §2.2), and it holds whole numbers only.

| kind | `d` | what it is |
|---|---|---|
| `30701` | `lb/<board>/<period>/<tier>` | a leaderboard (§5) |
| `30702` | `ps/<player>/<period>/<tier>` | the figures of one player (§6) |
| `30703` | `rating/ppr30/501do/all/<tier>` | the average of the match players (§7) |

The tags come in this order, each exactly once:

| tag | value |
|---|---|
| `d` | the name of the list, as above |
| `v` | `1` |
| `rules` | `ocd-rules-1`, the rules the games were replayed with |
| `tier` | `open` or `verified` |
| `period` | see below |
| `input_fp` | a fingerprint of everything the list was built from (§8) |

**Tier.** `open` holds every result that counts. `verified` holds only those from boards on a list
you chose (§3). The two are never mixed.

**Period.** `all`, a year `2026`, a month `2026-12`, or an ISO week `2026-W53`. A game belongs to
the period in which it ended, in UTC.

**Who is shown.** Only players the reader named. A result with a hidden player still counts for the
others in it. A seat without a name is in no list.

**Names.** A player is shown under the name in the newest result of that list's period and tier. That
is the game that ended last, and of two that ended in the same second the one with the higher `id`.

A list without a row is not written. Unsigned lists have no `id`, `pubkey`, `created_at` or `sig`.
To sign them, add your key:

```bash
python3 -m trainer.indexer build --in results.jsonl --out lists --show-everyone --sign-key curator.key
```

## 5. Leaderboards: kind 30701

The content is `{"rows": […]}`, the best first. Each player has one row, with their best result.

| key | meaning |
|---|---|
| `pk` | the player's public key |
| `name` | the name shown |
| `value` | the figure this board ranks |
| `ended_ts` | when that game ended |
| `event` | the `id` of the result it comes from; if a correction counts, that of the correction |

With the same value, the game that ended earlier is first, after that the lower `event`, and of two
players level in one game the lower `pk`.

| board | value | first is |
|---|---|---|
| `x01` | darts of a leg of 501, double out, that the player finished | the fewest |
| `x01_170`, `x01_301`, `x01_701` | the same from another start | the fewest |
| `x01_501_so`, `x01_301_so`, … | straight out | the fewest |
| `x01_di`, `x01_301_di`, `x01_501_so_di`, … | double in | the fewest |
| `x01_finish` | the points of a checkout from any start, double out and no double in | the highest |
| `x01_180` | how many visits of 180 | the most |
| `n140` | how many visits of 140 or more, a 180 included | the most |
| `cricket_score` | points | the most |
| `cricket_noscore` | darts until everything was closed | the fewest |
| `cricket_cutthroat` | points of the winner, two players or more | the fewest |

Every leg of a match counts on the x01 boards, for whoever won it. In a game with a catch-up round
several players can finish the same leg, and it counts for each of them.

Cricket counts with the standard targets only, and none of its visits count on `x01_180` and `n140`.

A visit that busts has no points, so it is neither a 180 nor a 140. On these two boards the row names
the game that brought the count to where it is.

## 6. One player: kind 30702

`<player>` is the public key, 64 hex characters.

| key | meaning |
|---|---|
| `pk`, `name` | the player |
| `games` | games that count, won or lost |
| `legs_won`, `legs_lost` | legs of matches |
| `darts` | every dart thrown in those games, also after a checkout in a catch-up round |
| `n180`, `n140` | as on the boards in §5 |
| `best_finish` | as on `x01_finish`, or `null` |
| `best_leg` | as on `x01`, or `null` |

Somebody who threw for two seats of a game has played one game, with the darts and legs of both seats.
The name is then that of the later seat.

## 7. The average: kind 30703

Points per three darts over a player's last 30 legs of 501, double out and no double in, in matches
with two seats. Won and lost legs count, a lost one as far as it went. The other seat may have no name.

A visit that busts adds its darts and no points. The content is `{"rows": […]}`:

| key | meaning |
|---|---|
| `pk`, `name` | the player |
| `avg_x100` | the average times 100, rounded down: `points * 300 // darts` |
| `legs`, `darts`, `points` | what it was worked out from |
| `provisional` | `true` with fewer than 10 legs |

The legs are taken in the order of `ended_ts`, then `id`, then the seat, then their place in the match.

Provisional rows come after all others. Inside each part the highest average is first, then the lower
`pk`.

This list exists for the period `all` only.

## 8. The fingerprint: `input_fp`

Two lists with the same `d` and the same `input_fp` have the same content. If the fingerprints
differ, the two readers did not have the same results or did not choose the same.

It is the SHA-256, in hex, of this JSON array in canonical form:

| place | value |
|---|---|
| 1 | `"ocd-index"` |
| 2 | `"1"`, the version of this page |
| 3 | `"ocd-rules-1"` |
| 4, 5 | the tier and the period |
| 6 | `[<id of the 1701>, <id of the version that counts>]` for each result in the list's period and tier, sorted |
| 7 | the ids of the board lists in use, sorted; empty for `open` |
| 8 | `"everyone"`, or the public keys that may be shown, sorted |

An event that keeps a result out is not in it. It shows in place 6, where that result is missing.

This program works it out for the first test vector:

```python
import hashlib
import json

row = json.load(open("trainer/tests/fixtures/index_vectors.json"))["rows"][0]
results = sorted([root, version] for root, version, verified in row["expect"]["results"])
basis = ["ocd-index", "1", "ocd-rules-1", "open", "all", results, [], "everyone"]
text = json.dumps(basis, separators=(",", ":"), ensure_ascii=False)
print(hashlib.sha256(text.encode()).hexdigest())
```

## 9. What a list does not prove

- **That the darts were thrown.** A person who controls a board can sign a game nobody played. The
  `verified` tier is worth as much as the curator's knowledge of the boards.
- **That nothing is missing.** A list shows the results its reader had. Somebody who leaves a result
  out gets another fingerprint, but nobody can see from the list what is missing.
- **When something was signed.** The times are the signer's own. A stolen key can sign an old date,
  also under a key change that looks old.
- **That nobody took a game out.** A player can sign an end with an old date. It takes out every game
  since then, also one somebody else won. The summary names the end: without it in the input, the
  games count again.

These cases follow from the rules above, and a server that notes when each event arrived may decide
them in another way:

- A result signed after its board had changed the key never counts.
- A game that started in the very second a pass ran out does not count.
- A correction signed after the board was tainted takes the result out of `verified`.
- A board counts a 180 in a game that was broken off. These lists do not.

## 10. Test vectors

`trainer/tests/fixtures/index_vectors.json` is append-only. Each row has `events`, `curators`,
`show`, `periods`, and `expect` with the results that count, the refusals and the lists.

The order of the events does not matter. `gen_index_vectors.py` beside the file writes it from
made-up keys.
