# The signed result — the open contract

When a game ends, the board signs what happened: who played, under which rules, and every dart.
Anyone can check that record without asking a server, and work out the score again from the darts.
This page describes the record, so another program can read, check or rebuild it.

It describes the code as built (`trainer/ocd_verify.py`). Where this page and the code disagree,
the code wins and this page is the bug. The pass a player gives a board is in
[`SIGNER_CONTRACT.md`](SIGNER_CONTRACT.md); the file that carries many results is in
[`ARCHIVE_FORMAT.md`](ARCHIVE_FORMAT.md).

## 1. The events

Every record is a Nostr event (NIP-01): `id`, `pubkey`, `created_at`, `kind`, `tags`, `content`,
`sig`, and no other field. The `id` and the signature are made as in `SIGNER_CONTRACT.md` §2.

| kind | what it says | signed by |
|---|---|---|
| `1701` | the result of one game | the board's key K |
| `1706` | a correction of one result | the same K |
| `1703` | a pass has ended | the player, or K |
| `1716` | the board has a new key | the old K |
| `31210` | the pass: this board may record games for this player | the player |

## 2. The result: kind 1701

### 2.1 Tags

Each tag is exactly two strings. The order is fixed; another order is refused.

| tag | how often | value |
|---|---|---|
| `v` | once | `1` |
| `run` | once | the id of the game, the same as `gid` in the content |
| `m` | once | the game mode, the same as `mode` in the content |
| `p` | one per named seat, in seat order | the player's public key |
| `e` | one per named seat, in seat order | the id of that player's pass |
| `rk` | optional | `1`: the game was played as Ranked |
| `tu` | optional | `1`: the board's clock could not be trusted |
| `ev` | optional | reserved; accept it and do not read it |

### 2.2 Content

The content is one JSON object as a string, in canonical form: keys sorted, no spaces, characters
written as themselves, no key twice, keys in ASCII only, no more than 32 levels deep. Numbers are
whole and lie between -(2^53 - 1) and 2^53 - 1. Text that is not byte for byte the canonical form
of its own object is refused.

This is the first result in the test vectors, a perfect leg of 501, laid out for reading:

```json
{
  "v": 1,
  "gid": "r-20260912-0001",
  "rig": "board-a",
  "mode": "x01",
  "rules": "ocd-rules-1",
  "mp": {"start": 501, "double_out": true},
  "outcome": "finished",
  "played_ts": 1790000600,
  "ended_ts": 1790001500,
  "dur": 900,
  "pl": [
    {
      "seat": 0,
      "pk": "c451f09fd99901a97d30f10d6de863bdcd9c49fcecfa87d6da18804504cdc5a1",
      "name": "Jöhn",
      "pass": "8c915ba81d153faf5c497477823ab15e0ccdbf28c4be50b22b25f95840767702"
    }
  ],
  "legs": [{"s": 0, "t": "0:T20,T20,T20|0:T20,T20,T20|0:T20,T19,D12"}],
  "win": 0,
  "cor": 0,
  "passes": [
    {
      "kind": 31210,
      "created_at": 1789999990,
      "pubkey": "c451f09fd99901a97d30f10d6de863bdcd9c49fcecfa87d6da18804504cdc5a1",
      "content": "ocd-consent:v1:79c0929be9bff7a5ee15eced2998dbc64756ee6f22e927fde811d4cdb9653aef",
      "tags": [
        ["d", "40381dcdd129f3b071a298fb1f7eda1f"],
        ["guest", "3ccb79ed16a56839b5e77cac06eca2e6526cb9a3da213a01f0b4e04cbc8aabf5"],
        ["venue", "board-a"],
        ["expiration", "1790010800"],
        ["scope", "play"],
        ["scope", "stats:write"],
        ["name", "Jöhn"],
        ["nonce", "55ccea8c7f0d74168e6feae1f316fa3f"]
      ],
      "id": "8c915ba81d153faf5c497477823ab15e0ccdbf28c4be50b22b25f95840767702",
      "sig": "ba6ac2805ece0608be390e326983bc4956b927c8ad4bf58471ecb5e420fa397eca3d913e2884e4e898e76ecc4c1a62740578430d70fd2d936f745130dc3bfd0b"
    }
  ]
}
```

| key | meaning |
|---|---|
| `v` | `1` |
| `gid` | the id of the game on that board: 1 to 128 characters, and not ending in `-fin`, or in `-p` or `-l` and digits. Those endings name the rows of a game (`trainer.ocd_verify.base_run`) |
| `rig` | the id of the board |
| `mode` | the game mode |
| `rules` | `ocd-rules-1` when the darts can be replayed (§4), else `ocd-unpinned-0` |
| `mp` | the settings of the game (§4) |
| `outcome` | `finished` or `abandoned` |
| `played_ts`, `ended_ts` | start and end, Unix seconds |
| `dur` | `ended_ts - played_ts`, never below 0 |
| `pl` | the seats, in throwing order (§2.3) |
| `legs` | every dart (§3) |
| `win` | the winning seat, or `null` when nobody won |
| `cor` | how many darts were entered or corrected by hand |
| `passes` | the whole pass of every named seat, in seat order |
| `tu` | only when true: the board's clock could not be trusted |

There is no score in the record. A reader works it out from the darts.

### 2.3 Seats

A named seat is `{"seat", "pk", "name", "pass"}`. Its player agreed to have games recorded: the
pass is signed by `pk`, names this board as `venue`, and its content is `ocd-consent:v1:` plus K.
`name` is the name in the pass, character for character. A name that would read as an internal id
is refused: one that starts with `p_`, `k:` or `n:`, in capitals or small letters and with or
without spaces in front.

How long the pass may run is counted from its `created_at`:

| pass | its tags | longest time |
|---|---|---|
| for one evening | `expiration`, and `guest` is the player's own key for the visit | 86,700 seconds (24 hours and 5 minutes) |
| for a player who lives on this board | `expiration`, and `guest` is K | 400 days |
| for a player's home board | `length` = `permanent`; `guest` is never K | until it is ended |

Every other seat is `{"seat": 1, "anon": true}`. It throws, and the record says nothing about who
it was.

## 3. The darts

`legs` holds one entry per leg. `s` is the seat that throws first. `t` is every visit in order,
separated by `|`; a visit is the seat, a colon, and one to three darts separated by commas.

| dart | meaning |
|---|---|
| `S1` … `S20` | a single; the inner and the outer single are the same dart here |
| `D1` … `D20` | a double |
| `T1` … `T20` | a treble |
| `25`, `50` | outer bull, bull |
| `0` | no score |

A dart that was entered or corrected by hand ends in `!`, as in `D16!`. `cor` is the number of
those marks.

## 4. Replaying a game

With `rules` = `ocd-rules-1` the darts and the settings decide the result alone. Three modes are
fixed this way, and `mp` holds exactly these keys:

| mode | required | optional |
|---|---|---|
| `x01`, one seat | `start`, `double_out` | `double_in` |
| `x01`, more seats | `start`, `double_out`, `catch_up` | `double_in` |
| `match501`, two seats or more | `start`, `double_out`, `legs_to_win` | `double_in` |
| `cricket`, one to four seats | `variant`, `targets_mode` | `targets` |

- With more than one seat, `start` and `double_out` are one value for everybody or a list with one
  value per seat.
- `variant` is `score`, `noscore` or `cutthroat`. `targets_mode` is `standard`, `random` or
  `hidden`; the last two need `targets`, the six numbers and `"Bull"` that were in play.

The seat in the first leg's `s` begins, and the seats throw in turn. A visit can have fewer than
three darts, because a player may take the darts out early.

**x01.** Every seat counts down from its `start`; `25` is worth 25 and `50` is worth 50.

- With `double_out` the last dart has to be a double or `50`. A visit is bust when it goes below 0,
  leaves 1, or reaches 0 with another dart. Without `double_out` only going below 0 is a bust.
- After a bust the seat is back on the score it had before the visit. Darts that follow in the same
  visit are counted as thrown and score nothing.
- With `double_in` a seat's darts are counted and score nothing until its first double or `50`. That
  dart scores.
- Without `catch_up` the first seat on 0 wins, and the game ends with that dart.
- With `catch_up` every seat gets as many visits as the first seat that reached 0. The game ends
  when they have had them, or earlier, as soon as no seat that still has to throw can finish with
  the darts it has left. (A seat that still needs its first double counts as able only on 50 or on
  an even score up to 40.) Of the seats on 0, the one with the fewest darts wins; darts it
  threw after its checkout do not count. When two or more share the fewest, nobody wins and `win` is
  `null`.

**match501.** Each leg is an x01 game without `catch_up`. The first seat with `legs_to_win` legs
wins. The next leg is begun by the seat after the one that began the leg before. One leg is an
exception: with two seats, when both need one more leg, `s` says who begins it.

**cricket.** The numbers are 20 to 15 and bull, or those in `targets`. `random` and `hidden` play
like `standard`.

- A single is one mark, a double two, a treble three; `25` is one mark on bull and `50` two. Three
  marks close a number for that seat.
- Marks beyond the third are worth the number each, 25 on bull. They count only while another seat
  has not closed the number. In `score` the thrower gets the points. In `cutthroat` every seat that
  has not closed the number gets them. In `noscore` there are no points.
- A seat wins when it has closed all seven and, in `score`, no other seat has more points, or, in
  `cutthroat`, no other seat has fewer. This is looked at after every dart and for every seat, and
  the game ends with that dart. If two seats fulfil it at once, the lower seat wins.

A replay fails when a visit belongs to a seat that is not at the line, when the game is not over
after the last dart, when darts follow the end, or when `win` is not the seat that won.
`trainer/tests/fixtures/rules_vectors.json` holds games with their outcome for each of these modes.

A change to how a mode scores gets a new `rules` name. Records under the old name keep their
meaning.

Every other mode is signed as `ocd-unpinned-0`: the signature and the passes can be checked, the
outcome cannot. An abandoned game has `win` = `null` and is not replayed.

## 5. Checking a result

`verify_result` stops at the first failure and names it. This is the order:

| what has to be true | refused as |
|---|---|
| The event has the seven fields, the right `id` and a valid signature | `bad_event` |
| It is kind 1701 | `wrong_kind` |
| The tags follow §2.1 | `bad_tags` |
| The content is canonical | `not_canonical` |
| `v`, `gid`, `mode` and `tu` say the same as the tags | `bad_tags` |
| Every key of §2.2 is there, no other, and has the right type | `bad_event` |
| `gid` is one a game may have (§2.2) | `bad_event` |
| The rules are known and go with the mode | `bad_mp` |
| The board is the one the reader asked for | `wrong_rig` |
| The seats follow §2.3, with one pass for each named seat | `bad_event` |
| For each pass, in seat order: | |
| · it is a valid event of kind 31210 | `bad_event`, `wrong_kind` |
| · its player is not the board: no player's key is K | `rig_key_as_player` |
| · its tags are those of a pass | `bad_tags`, `empty_name` |
| · it agrees to K | `no_consent` |
| · it is for this board | `wrong_venue` |
| · it runs no longer than §2.3 allows | `bad_expiry`, `wrong_guest` |
| · the seat names this pass, | `bad_event` |
| · and its key and name | `npub_mismatch` |
| · the name is not a reserved one (§2.3) | `name_reserved` |
| · it is the pass the reader already has under this id | `npub_mismatch` |
| The `p` and `e` tags are the keys and passes of the seats | `bad_tags` |
| `win` of a finished game is a seat | `bad_event` |
| The darts can be read, and `cor` is right | `bad_legs` |
| The settings follow §4 | `bad_mp` |
| The game started within the time of every pass | `outside_window` |
| It started before the pass was ended (§7) | `ended` |
| It was over when the result was signed, and the result was not signed after it arrived | `outside_window` |
| The result arrived within 14 days after the pass ran out or was ended | `too_late` |
| The darts fit the seats | `seat_mismatch` |
| The darts lead to that winner | `replay_mismatch` |

Two clocks may differ by 5 minutes: a game may start up to 300 seconds before the pass was made,
end up to 300 seconds after the signing, and be signed up to 300 seconds after it arrived.

`tu` says that the board did not know the time. The start, the end and the signing are then not
checked at all; the 14 days still are. A reader decides whether to count such a result.

The checks that need more than the record take it as an argument, and without it they are left out:

- `rig_id`: the board the reader expects.
- `receive_ts`: when the result arrived, Unix seconds.
- `ends`: for each pass that was ended, its id and the time the end counts from (§7).
- `known_passes`: for each pass the reader has seen before, its id and its canonical text. The same
  pass with another signature is refused.

The signature check needs the Python package `coincurve`. A board has it; elsewhere install it with
`pip install coincurve`, or hand another BIP-340 check to `set_schnorr_verifier`. Without either,
every result is refused as `bad_event`, a genuine one too.

```python
import json
from trainer.ocd_verify import RulesError, verify_result

rows = json.load(open("trainer/tests/fixtures/pass_vectors.json"))["results_1701"]
event = next(row["event"] for row in rows if row["name"] == "D solo")
try:
    result = verify_result(event)
    print(result.gid, "won by seat", result.replayed.win, "in", result.replayed.darts, "darts")
except RulesError as refused:
    print("refused:", refused.code)
```

## 6. Corrections: kind 1706

A correction is a whole result again, signed by the same K. Its tags are the tags of the original
plus one more at the end, `["corrects", <id of the 1701>]`. It always names the original, never
another correction.

It may change `legs`, `cor`, `win`, `dur`, `ended_ts` and `outcome`; everything else stays the same.
It has to be made within 24 hours of the original, and it passes every check in §5. When the
original has `tu`, its times mean nothing: the 24 hours are then counted between the arrivals of the
two, if the reader knows both.

The newest valid correction counts. If two have the same `created_at`, the one with the lower `id`
counts.

Two different 1701 events by one K for one `run` are a contradiction. Count neither.

## 7. When a pass or a key ends

A pass ends at its `expiration`, or earlier with a **1703**: tags `["e", <pass id>]` and
`["venue", <board id>]`, empty content, signed by the player or by K. A third tag, `["purge", "1"]`,
is allowed and changes nothing in these checks. An end older than its pass is refused as `end_before_pass`.

A game that started before the end still counts. Nobody can end a pass for the past, so a reader
that keeps records takes a later time than the one in the event:

- signed by the player: the time the reader first saw the end, if that is later;
- signed by K: the time of the newest result K signed under this pass, if that is later.

Of several ends and the `expiration`, the earliest counts.

A board that gets a new key signs a **1716** with the old one: tags `["p", <new K>]` and
`["venue", <board id>]`, empty content. Results the old key signed up to that moment stay valid;
later ones do not. A 1716 that names the old key itself, or that is older than a result the old key
signed, is refused as `bad_replacement`. Of several, the earliest counts.

## 8. What a signed result proves

It proves that this board recorded these darts, that nobody changed them afterwards, and that every
named player had allowed this board to record games for them.

It does not prove that the darts were thrown. Somebody who controls a board can sign a game that
never took place. Whoever builds a list from these records decides which boards to trust.

[`INDEX_FORMAT.md`](INDEX_FORMAT.md) describes such lists, and the program that builds them.

## 9. Test vectors

`trainer/tests/fixtures/pass_vectors.json` is append-only. For this page:

- `results_1701`: an `event`, what the reader knows (`rig_id`, `receive_ts`, `ends`,
  `known_passes`), and `expect`: the parts of the result, or the refusal code.
- `amendments_1706`, `ends_1703`, `retirements_1716`, `equivocations`: the same for §6 and §7.
- `metrics`: which figure a list would show for a result, such as the darts of a won leg.

`check_vector(section, row, document=…)` in `trainer/ocd_verify.py` runs one row, so another
implementation can compare itself row by row.
