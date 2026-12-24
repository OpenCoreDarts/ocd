# How to correct throws

**Read this once.** It takes two minutes and it decides how much your play is worth to the model.
It is short on purpose: the rules are simple, and the reasons are at the bottom if you want them.

> The same guide is on the board: start screen → **how to train**. Keep that in-app page and this
> one in sync.

---

## The rule

> **Correct a dart when anything about THAT ONE DART is wrong:**
> - its **segment** — including **the number after a miss** (`MISS·1` when it flew past the 20);
> - **which dart is which** — two darts swapped, or one dart counted twice;
> - the **marker sitting clearly away from the dart** (more than ~1–2 cm), *even inside the
>   right segment*.
>
> **Leave it alone only when the segment is right AND the marker is roughly on the dart.**
> **When you do correct, tap where the dart REALLY was — not somewhere safely inside the field.**

> **Why "the score is right" is not sufficient.** A right score string can hide a large position error: two darts
> both scoring `S20` can be **41 mm apart** across the segment (at r=130 mm), or **90 mm apart**
> between the inner and outer single — `score_at` returns `S20` for both beds. Position is
> exactly what the model is still weakest at, so a visibly misplaced marker is worth fixing even
> when the number on screen is correct. The usable test is **"would my finger be more accurate
> than that marker?"** — a tap is good to ~1 cm, so beat that and correct, don't beat it and
> leave it.

---

## What each action actually claims

The trainer treats your two actions as two different promises, and it uses them differently:

| You do | You are promising | What it trains |
|---|---|---|
| **Accept** (just play on) | "the score on screen is right" — for a miss, that includes the wedge shown as `MISS·3` | The *field*: the dart's probability mass must land in that scoring region |
| **Correct** (tap the board) | "it was actually *here*" | The field **and** the precise position |

This is why accepting is not lazy — it is a real label. Every accepted throw teaches the model
which field the dart was in. That signal was worth **+6 points of exact-score accuracy** when it
was first switched on, and it costs you nothing but honesty.

## The rule

### ✅ Correct when the SCORE is wrong
- Shown `S20`, it was actually `T20` → correct.
- Shown `MISS·3`, the dart is clearly in the **20 wedge** → correct. **The wedge is part of the
  score.** It is on screen for exactly this reason.
- Shown `D16`, it was `S16` → correct.

- The **total is right but the darts are muddled** — your 20 and your 5 swapped, or one dart
  shown twice → correct. Training is per-dart; a correct sum over wrong darts is two wrong labels.
- Shown `S20`, and it *is* a single 20 — but the marker is up by the bull while the dart is out
  by the wire → correct. **Same score, 5–9 cm out of place.**

### ❌ Don't correct when the segment is right and the marker is close
- Shown `T20`, correct, and the marker sits 5 mm from the actual dart → **leave it.**
- Shown `MISS·3`, correct wedge, marker a little nearer/further out → **leave it.**

Chasing millimetres is not just unnecessary, it is mildly harmful — see *Why* below. The line
between "close" and "clearly off" is roughly **a dart's width**: inside that your finger is no
better than the marker, beyond it your finger wins.

### 🎯 When you DO correct, tap the truth — not the safe middle
This is the one that is easy to get wrong. If a dart is a hair inside the treble wire, tap it
**a hair inside the treble wire.** Do not tap comfortably in the middle of the treble "to be
sure the score is right."

The score comes out of *where you tap*, so a safe-middle tap does get the score right — but it
also teaches the model that darts near a wire are further from it than they really are. Do that
consistently and the model drifts away from the wires, which is precisely where it already
struggles. **Accuracy of the tap beats confidence in the score.**

### Special cases
- **Bounce-out** (a real dart that hit and fell out) → use the **Bounce** button, not a
  correction. It records a real throw that scored nothing, and stores no position — because
  there is no resting dart to point at.
- **Phantom** (a dart shown that you never threw) → **remove** it. A phantom is the *opposite*
  of a bounce: a bounce is a real dart with no position; a phantom is no dart at all. Leaving a
  phantom in teaches the model that an empty board contains a dart.
- **Missing dart** (you threw it, the app never noticed) → tap the slot it belongs in **by throw
  order**, use **➕ Dart**, then tap where it landed. **Before pulling the darts.**

  ⚠ **That slot is usually NOT the empty one.** Miss the 2nd of three thrown quickly and darts 1
  and 3 are scored into slots 1 and 2: the empty slot is 3, but the dart belongs at **2**, a FILLED
  slot. Picking it inserts there and shifts the later dart down. A build that demanded an empty
  slot was useless in exactly this case, and picking the filled slot anyway MOVED that dart instead
  of inserting — which swapped darts 2 and 3 on a real visit. This is the
  third member of the set, and all three are about *how many darts exist*, not what they scored:

  | | was a dart thrown? | did the app show one? | action |
  |---|---|---|---|
  | Bounce-out | yes | yes | keep it, score 0 |
  | Phantom | no | yes | remove it |
  | **Missing** | **yes** | **no** | **add it** |

  **Which tool depends on WHEN you notice — and it decides whether the throw is recoverable:**

  | you notice | use | training value |
  |---|---|---|
  | immediately — nothing thrown since | **`Detect now`** | ✅ a real sample |
  | later — darts already landed after it | **Missing dart** | ❌ score only |

  While the missed dart is still the newest thing on the board, a forced capture's frame difference
  isolates it cleanly, so it yields a full `(frames → position)` pair. **That is always the better
  option — reach for it first.** It covers dart 3 always, and dart 2 if you catch it before
  throwing dart 3.

  ⚠ Once **later darts have landed**, `Detect now` can no longer tell which dart is new. It will
  propose *something*, and correcting that position writes a *confidently wrong* label — frames of
  one dart carrying another's coordinates. That is worse than no data: a missing throw teaches
  nothing, a mislabelled one teaches something false with a human's authority behind it. Use
  **Missing dart** instead. A forced detect with two darts already on the board can propose the
  wrong segment and leave the later darts swapped.

  A dart added via **Missing dart** is flagged `late_add` and **excluded from training** — by commit
  time the frames conflate every held dart, so it cannot be attributed. It fixes the *score*, not
  the dataset. So a missed detection you catch late is a permanently lost training sample, and they
  are lost non-randomly: the darts that go undetected are the hard ones. That is why noticing early
  is worth something, and why detection reliability matters more than it looks.
- **A whole visit is wrong / darts are swapped** → fix it before confirming the visit. Nothing
  is committed until you confirm.

---

## Why the policy is shaped this way

**The field is 100% reliable; the position never is.** Nobody can tap the exact contact point of
a dart — realistically you are within roughly a centimetre, and further out in the surround it is
worse. But whether it was a `T20` or an `S20` is something you know for certain. The training is
built around that asymmetry: the field trains on *every* throw, the precise position only where
someone actually tapped.

**Correcting a right-but-slightly-off dart adds noise, not signal.** It replaces the model's
estimate with a hand-placed one of similar or worse precision, while telling the field-level
training nothing it did not already know. Your effort is far better spent on the throws that are
genuinely wrong.

**Miss wedges are new and they matter.** The app used to show a bare `MISS`, so nobody
could review which direction a dart went, and the system had to fall back on the model's own
guess. Since then the app shows `MISS·3` on the dart chip during review — so from now on, an
accepted miss is a *reviewed* miss. Wrong-wedge misses cost you no points in the game, which
makes them easy to wave through; please don't. They are how the model learns the board's
periphery, and it is the region with the least data.

**Rough numbers, so you know this is not busywork:** the dataset currently holds ~900 misses, of
which only ~530 were captured with the wedge visible. Miss-wedge accuracy sits around 72%, and
the split between model error and imprecise labels is not yet measurable. Careful
miss review is what separates those two.

---

## Quick reference

| Situation | Do |
|---|---|
| Segment wrong (including the miss wedge) | **Correct** — tap the true spot |
| Darts swapped, or one counted twice | **Correct** — every dart must be right on its own |
| Segment right, marker clearly away from the dart (>~1–2 cm) | **Correct** — your tap beats it |
| Segment right, marker within a dart's width | **Accept** — leave it |
| Dart hit and bounced out | **Bounce** button |
| Dart shown that was never thrown | **Remove** it |
| Dart thrown but nothing appeared | **Missing dart** — tap the empty slot, then tap where it landed |
| Unsure where it really landed | Accept if the score is right; don't invent a position |
| You rotated the board | 🎯 Calibrate → 🧭 **Confirm orientation** (see [CALIBRATION_ORIENTATION.md](CALIBRATION_ORIENTATION.md)) |

Questions or something the app does that this page does not cover: say so — the policy is meant
to match reality, not the other way round.
