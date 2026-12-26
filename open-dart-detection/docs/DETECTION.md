# How a dart is detected

Motion on the cameras becomes a throw, a takeout, or nothing. How one model serves boards
whose cameras sit differently is in [`RIG_FRAME.md`](RIG_FRAME.md).

## The pipeline

```
MAX-over-cams motion (20 Hz, own thread) ──trigger──► settle ──► snapshot, all 3 cams
        │
        board_change, per camera, against two references:
          • empty_anchor — emptiness
          • baseline     — the previous dart
        │
        gate.classify() — five verdicts
        │
   DEFER    ◄── every camera under the fps floor (inactive: the floor is unset)
   TAKEOUT  ◄── cleared vs the anchor, or content moved toward the anchor
   DISPUTED ◄── a full visit, and the motion is neither → prompt, no state change
   IGNORE   ◄── nothing meaningful landed
   THROW    ──► model.propose() ──► hold ──► commit
```

The motion state machine is `trainer/motion_fsm.py`: a pure `tick()` on its own thread at
`motion_period` (20 Hz). Each camera thread only publishes `(value, ts, seq)`. A stale
camera is left out of the tick. Shared detection work does not run inside one camera's
reader. When it did, the detection rate was that camera's frame rate: under load that
camera fell to a p50 of about 18 fps while the other two held 30, and a short dart next
to its neighbour was missed. Moving the machine onto its own clock brought that camera
back to about 30 fps.

Two questions stay separate:

| question | answered by |
|---|---|
| Did something move? | frame-to-frame motion, the maximum over all cameras |
| Did a dart land? | `board_change`: pixels changed against the last agreed board, again the maximum |
| Did the board gain a dart or lose one? | content against the empty reference, a **sum** over cameras, and its sign |

`board_change` is the maximum over the three cameras. A dart landed if any camera sees it.
The board is clear only if every camera agrees. The trigger uses the same maximum, so a
dart that is faint on one camera still wakes the pipeline. A lower-right dart (around
double 2, and the doubles from 15 around to 7) sits at one camera's steepest angle and
produces almost no motion there. Watching only that camera drops the dart before the
model runs, and the board can report a bounce-out for a dart that is still in the board.

A board-space composite (all three cameras warped, masks combined) is computed and logged
when `DT_COMPOSITE=1`. `DT_TRIGGER=maxcam` still drives. `DT_TRIGGER=composite` or `union`
does not.

## The wire refiner's field change

A change of field is scored only when the refiner's probability is at least `DT_WIRE_REFINER_MIN_P` (0.6). A change from a miss onto the board needs `DT_WIRE_REFINER_MIN_P_ONTO_BOARD` (0.90): a dart the first estimate placed outside the scoring area is moved inside only when the refiner is sure; a wrong move gives points for a miss.

## Verdicts

`gate.classify()` is pure.

- **THROW.** The model proposes a point, the visit holds it, then a commit writes it.
- **TAKEOUT.** The board cleared against the empty anchor, or content moved toward the
  anchor (`gate.toward_anchor` / `gate.cleared_vs_anchor`, `_PULL_RATIO = 0.7`). Always
  on. There is no `DT_PULL_GUARD` switch. A removed dart changes as many pixels as an
  added one, so `board_change` alone cannot tell a pull from a throw. Content is a sum,
  so one dart leaving lowers it even when another camera still sees a different dart.
  `is_pull` is `after < 0.7 * before`. On a candidate throw whose content dropped, the
  poll takes the dart out instead of scoring it (`pull_guard`). That can only turn a
  phantom throw into a takeout. It cannot invent a dart.
- **DISPUTED.** The visit looks full and the motion is neither a throw nor a takeout.
  The board prompts and changes no state. An unanswered dispute re-reads the board once
  a minute (`source: timeout`). Those rows are not throws. A rate built on
  `takeout_suppressed` has to filter `source == "settle"`.
- **IGNORE.** Nothing meaningful landed. An ignore that recorded nothing does not start
  the 1.0 s throw cooldown. Cooldown is earned by accepting an event.
- **DEFER.** Every camera is under a frame-rate floor, so this settle is not classified.
  The floor is unset (`FPS_FLOOR` is `None` in `trainer/gate.py`), so this verdict does
  not run. `poll_event` consumes the pending frame set. A deferred settle would drop
  those frames and would not be retried. Do not enable a floor until a deferred settle
  is offered again.

Also on this path: a pull waits for a confirming look when the residual is high; a takeout
has a minimum quiet time; an offset anchor can heal itself; an LED flash is not allowed to
rewrite the anchor; a content drop on the throw path can advise a bounce
(`gate.bounce_advisory`). Speculative inference (`DT_SPECULATE`) is off by default.
`/status.settle.last_tick_age_s` is the liveness field. The counters freeze the same way
if the thread died or the board is idle.

## A phantom is not a bounce-out

| | what happened | what to record |
|---|---|---|
| bounce-out | a real dart hit and left the board | a MISS — it was thrown |
| phantom | no dart was thrown | remove it |

The review card has a separate action for each. Removing a phantom records the model's
confidence as a labelled negative. An accepted throw that nobody corrected is the board's
own answer. A phantom left in place teaches a later model that an empty board was a score.

The reconcile net, which handed frames to the model whenever the board merely looked
different, is off (`DT_RECONCILE=1` turns it on). The model always outputs some position,
so the net can only add darts. A correction does not change detection state, and the net
calls `board_change` too, so it never covered a camera the gate was not already reading.
A shadow visit-end pass logs how many darts the live path missed. It does not commit.

## Thresholds belong to one board

`_THROW_THRESH` (35), `_EMPTY_THRESH` (30) and `motion_thresh` (40) are raw changed-pixel
counts, chosen on one board in one room. Another board has a different noise floor,
lighting and auto-exposure. The decision log records `board_change` per camera, the
model's confidence and the motion peak, so a later threshold can be chosen from that
board's numbers.

## Two fields of view

| | looks at | number ring? |
|---|---|---|
| the model | the board warped to `EXTENT = 178.0` mm; scoring ends at `DOUBLE_OUTER_MM = 170` | no — cropped 8 mm past the double ring |
| the gate | the raw frame, resized to 320×180 | yes, plus the surround and a hand |

A rotated number ring cannot move a score. It can leave a constant residue on the gate.
The next new game rewrites the empty anchor and clears it. Calibration is the case that
is not benign: `calibration/orientation.py` reads the printed numbers to decide which
slot is which sector. Straighten the ring before calibrating. See
[`CALIBRATION_ORIENTATION.md`](CALIBRATION_ORIENTATION.md).

A rotated board shifts every correction by the same sector, including purely radial ones.
A near-edge miss corrected to a double drifts a sector on its own, so those corrections
alone do not say the board turned.

## The decision log

| event | what it carries |
|---|---|
| `hold` | model confidence, and whether motion or the reconcile net triggered it |
| `ignore` | `inc`, `inc_cams`, `empty_change`, `motion`, `peak`, `bounce_candidate`, both trigger arms |
| `poll_throw` | the THROW verdict, **before** `propose()`. A model that fails to localise logs this and commits nothing. It is not a committed dart. Also `recheck_drift`, `recheck_ratio`, `recheck_age_s`, `size_ratio` (null for the first 20 darts of a run) |
| `recheck_dart` | the after-pull check saw a dart-sized change on a quiet board and no dart of the visit was recorded. `drift`, `floor` |
| `pull_window_shadow` | log-only. `phase=recheck`: the after-pull check saw a quiet dart-sized change on at least two cameras; the board scored that change against the visit reference and recorded the would-be field, score, position, per-camera increments, drift, time since the pull, and a reason. Nothing is held or committed. `phase=pair`: the next detection (or the pull, if none came) and whether that detection held two darts. `phase=second`: it did, and this is the other dart, read from that detection's picture minus the check's; `lost` says which of the two was not recorded (`second` = the one after the noted dart, `noted` = the noted one). `DT_PULL_WINDOW_SHADOW=0` turns the rows off |
| `multi_dart_suspect` | this detection likely held two new darts. One was recorded. `arm`, `inc`, `drift`, `ratio`, `age_s`, `size_ratio` |
| `takeout_suppressed` | a DISPUTED verdict: the prompt is up, nothing changed. Full number set, including `source` |
| `gate_defer` | every camera under the floor; no classification. The floor is unset, so this row does not occur |
| `source` | `settle` (motion), `reconcile` (the net, off by default), `timeout` (a dispute probe; no motion) |
| `dispute_timeout` | a dispute reached `_DISPUTE_MAX_S` with no settle. `/poll` captured the board. The following verdict row has `source: timeout` |
| `dispute_probe_suppressed` | that probe classified THROW, IGNORE or DEFER, and the guard refused it. A still frame is not evidence of a dart |
| `anchor_write` | `who` is one of `game_new`, `manual_pull`, `confirmed_refresh`, `tournament_resume`, `offset_heal`, `service_resume`, `review_clear`, `idle_refresh`, `pause_resume`, `light_change`. Anything else writing the anchor is a bug. Membership is asserted in `_write_anchor` |
| `visit_resume` | an executed takeout undone from the board. `run_id`, `n_voided` |
| `pull_guard` | a partial pull taken out instead of scored |
| `detect_forced` | manual detect. Both trigger arms; peaks are the running episode |
| `review_add` | the same payload as `detect_forced` |
| `reconcile` | `board_change`, the threshold it beat, `motion` |
| `review_bounce` | the proposal, confidence, trigger arms. On the card, no position |
| `review_remove` | reason `phantom`. `reason=bounce` is retired; that action is `/review/bounce` |
| `commit` | score, source, corrected |
| `camera_fit` | per round: per-camera score, judged, fail, moved, why not judged; registration steps (mm); `ms`; `calibration_id` |
| `camera_moved` / `camera_moved_cleared` / `camera_keeps_moving` | the alarm, its reset by a new calibration, the repeated-move count |
| `round_ref_unverified` / `round_ref_retaken` / `round_ref_dirty` | the stored empty-board reference, below |
| `occlusion` / `takeout_too_soon` / `after_game_over` | an obstruction, a pull too soon after a hold, a reading after the game has ended |
| `takeout_judge_empty` / `takeout_confirm_dart_landed` / `flash_off_change` / `flash_on_change` | the pull and flash rules, below |
| `light_ref_adopt` / `light_ref_gave_up` | an empty-board light change, below |
| `pull_cooldown_released` / `cooldown_rearm` / `release_light_change` | the cooldown rules, below |
| `detection_paused` / `detection_resumed` / `detection_resume_refused` | pause, below |
| `drift_observe` / `drift_observe_skipped` | the log-only agreement monitor, below |

## Two darts in one detection

A dart thrown during the after-pull check is measured and, by design, not scored. If no
later motion event belongs to that dart, the next detection is read against the empty
board and can hold two new darts under one position.

The board remembers a dart-sized change from that check (`recheck_dart`) and compares the
next detection with it. About the same change is that dart, detected late. At least
`DT_MULTI_DART_RATIO` (1.25) times that change is two darts: one dart is recorded, the
visit shows "Two darts may have landed together. Check this visit: one may be missing.",
and the record is stamped `multi_dart_suspect`. The board does not add a second dart.
A second position would be a guess, which is the reconcile net's mistake.

`DT_MULTI_DART_DRIFT_FRAC` is 0.4 of the board's median dart. `DT_MULTI_DART_MAX_AGE_S`
is 30. `DT_MULTI_DART_HINT=0` switches the hint off. Size alone raises no hint
(`DT_MULTI_DART_SIZE_RATIO` is 0): at three times the median dart, size was wrong more
often than it was right. Code: `trainer/multi_dart.py`, `trainer/pipeline/decide.py`
(`_remember_recheck_dart`, `_multi_dart_read`).

A dart that lands in the post-pull suppress window and stops moving before the window
closes never starts a detection. The after-pull check still sees it. With
`DT_PULL_WINDOW_SHADOW` on (the default) that check scores the change against the visit
reference and logs `pull_window_shadow`; the visit, the held darts and the stats stay as
they are. The next detection logs whether it held one dart or two, so a later reading of
the log can count a dart the motion path then scored itself. The shadow runs once per
pull, on the frames the check already has, and only when the change is dart-sized on at
least two cameras and under the obstruction floor.

A detection with two darts often scores the noted one, so the noted score alone would not
bring the lost dart back. On the next quiet tick the board therefore reads the other dart,
from the detection's picture minus the check's, and logs it (`phase=second`). Code:
`trainer/pipeline/pull_window_shadow.py`.

## The round reference has to read empty

`trainer/pipeline/round_ref.py`. Dart 1 of a round is the picture minus the round's stored
reference. If that reference still holds darts, dart 1 is trained on a picture of them.

A confirmed takeout, a verified clean game start, a review clear that read clean, and a
resumed visit whose pull was read are clean openers. Any other opener (`ceiling_pull`,
`manual_pull`, `game_new`, `resume`, `review_clear`) leaves the reference pending.

On quiet, LED-quiet ticks the decide loop looks at the monitor's freshest frames. It does
not capture. It looks at most every `DT_REF_RETAKE_EVERY_S` (0.5 s), first after
`DT_REF_RETAKE_AFTER_S` (0.7 s). When the board reads empty against the board's own judge
and no dart is down, those frames become the stored reference and the live visit
reference. The first frame is kept as `reference.first` and is not uploaded. The judge is
`_EMPTY_THRESH` against the anchor from before the round opened, or against the anchor an
offset heal has re-learned since. It is never a later game-start or seat write, and never
the board judge's bank, which those writes feed. It is never the opener's own frames: a
manual pull and a first game write the anchor from those frames, so they are read against
the earlier anchor. With no earlier anchor the round is dirty at once.

If no empty reading arrives before dart 1, or within `DT_REF_RETAKE_MAX_S` (20 s), dart 1's
context gets `ref_dirty` (the opener) and `ref_dirty_why` (`dart_before_empty`, `timeout`,
`no_judge`, `write_failed`). A checked reference stamps dart 1 `ref_checked=clean` or
`retaken`.

The live effect is the retake: dart 1 is diffed against the empty board just read.

Training leaves that dart 1 out and keeps the later darts. A holdout row stays in the
holdout and is counted. Throws from before the stamp are inferred from the decision log's
round openers by the same rule, except a dart that already carries `ref_checked`, or a
dart from a board that logs `round_ref_*`.

## A camera that moved

Since trainer 0.11.45 the board checks every round's empty reference, per camera, against
the calibration that round runs under (`trainer/camera_fit.py`). A knocked camera keeps
scoring against a calibration that no longer describes it. The three-line answer can cope
with one bad view. The per-camera paths cannot. One move of about 13 mm dropped a
per-camera path from 97.8% to 94.6% of throws in the right segment while the served answer
stayed at 98.5%.

- The score is `model.ring_fit.ring_on_band`, the worse of the double and treble rings
  (the same score the training gate uses). Fail is below 0.40, or below 0.20 under the
  calibration's own baseline. A dark disc (mean gray under 30) is not judged. Two judged
  fails in a row raise the alarm, and it stays until a new calibration. On stored rounds:
  no false alarms, 7 of 10 real moves caught, one round of delay.
- It runs on a low-priority worker fed by `throw_store.new_round`, never on the decide path.
- While a camera is flagged, the per-camera path (shadow and live) leaves it out
  (`arb.step3.withheld`). The three-line path is unchanged. The wire refiner keeps all
  three crops: on the same move it was right on 327 of 331 throws and served nothing wrong.
- Uploads carry `context.camera_fit` on the reference and on the darts. A moved camera's
  rounds stay out of training. A recalibration clears the alarm at once.
- Between visits the player sees that the camera has moved and scores may be off, and is
  asked to recalibrate. Repeated single-camera moves add a line to tighten the mount.
- `DT_DRIFT_STARTUP=1` brings back the startup-only drift run. The Cameras pane still runs
  it on demand.
- `DT_CAMFIT` (on; `DT_CAMFIT=0` off) is this check, and the only source of the player's
  line. `DT_DRIFT_MONITOR` (`trainer/drift_monitor.py`, on since 0.11.82; `=0` off) is
  diagnostic only: `/status.calibration.agreement` and a `drift_observe` line, never a
  score, a label, or a word to the player. it stays log-only.
  A two-camera sample can name the wrong camera. On one freshly calibrated board a still
  camera read 17–56 mm off the other two when a two-camera sample counted a hit for both.
  Only a three-camera sample counts. Thresholds: `DT_DRIFT_WINDOW` 8, `DT_DRIFT_WARN_MM`
  8.0, `DT_DRIFT_MIN_HITS` 4. Its flag is not shown to the player.

## An obstruction is not a dart

`decide._on_occlusion`, logged as `occlusion`. No position, and a change of at least
`max(DT_OCCLUSION_INC, DT_OCCLUSION_SIZE_RATIO × the board's median dart)` — 4000 px, or
8×. On stored logs the per-log median dart was about 350–630 px, the 99.9th percentile
about 650–2100, and the largest change that still had a position about 2600 (about 7.5×
that log's median). A changeless-position reading around 3100 px, which left a dart-sized
residue, stays under the floor. An obstruction is never held, never used as the board's
dart size, and never used as training data. Its frames never become the reference, so its
leaving reads as nothing and records no bounce-out within `DT_OCCLUSION_LEAVE_S`. A dart
that landed while it was there is the change left behind, and is detected then.

A pull within `DT_TAKEOUT_MIN_AFTER_HOLD_S` (1.0 s) of a motion hold commits nothing
(`takeout_too_soon`). In the same logs, real pulls came at least about 2 s after the last
hold. A fresh dart is taken off as a phantom (the record is kept, context `occlusion`)
when the board reads cleared, or when it has no position. A dart with a position, on a
board that did not read cleared, stays held.

Once the game is over — committed, or ended by a dart still on the card — a DISPUTED
reading is IGNORE (`after_game_over`) and an open dispute is dropped. Only the pull still
means something (`Pipeline.game_ended`, one rule for every mode).

## Pulls, and the board's own light

- A pull the board judge reads as empty does not wait (`DT_PULL_JUDGE_EMPTY`, on;
  `takeout_judge_empty`). A pull whose whole-image residual is at least 30 waits for a
  confirming look, up to 3 s. When the judge can answer (a bank and calibration masks)
  and reads under its threshold, the pull runs at once, at the verdict (`via=verdict`) or
  at a quiet re-read during the wait (`via=reread`). It stays a dirty pull: the number is
  still the whole-image residual, so the longer blind window, the unverified round
  reference, no anchor write, and the offset streak and heal all behave as they do at the
  ceiling. A residual of `DT_PULL_JUDGE_EMPTY_MAX` (400) or more keeps the wait. The judge
  cannot see an arm outside the playing area. Residuals in that case ran from about 50 up
  to about 700.
- A dart thrown into a confirm wait completes the pull (`DT_PULL_DART_IN_WAIT`, on;
  `takeout_confirm_dart_landed`). A settle that adds a dart over the wait's quiet re-read
  — the board's light floor on one camera and at least `_THROW_THRESH` on a second,
  content up, never toward the anchor, under the obstruction floor — runs the pull on that
  re-read (the board after the pull, before the dart). The dart's own cooldown covers that
  second, and the settle is read on the next tick as dart 1 of the new visit. A pull-back
  (content toward the anchor), a hand back at the board, a one-camera change, or a wait
  with no quiet re-read yet keep the old behaviour: the settle replaces the wait. At the
  ceiling, a capture that already holds a dart thrown during the wait is not the reference
  (`takeout_confirm_dart_at_ceiling`). The last quiet re-read is, and the dart shows up in
  the next detection. A re-read that already holds such a dart never replaces the stored
  picture (`takeout_confirm_dart_seen`).
- A manual Pull is blind for the same window as an automatic one. It stamps
  `last_takeout_ts` the same way (`DT_POST_PULL_SUPPRESS_S`).
- The LED flash going off is not a dart (`DT_FLASH_OFF_GUARD_S`, 0.8 s;
  `flash_off_change`). Every hold's verdict flash ends `DT_LED_FLASH_S` (1.5 s) later and
  settles as a small change on the camera the strip lights. Within the guard after the
  flash's end (`landed_at` against `verdict_flash_at`), a settle counts as light only by
  shape as well: under the board's light floor (`multi_dart.drift_floor`) or matching
  the one-camera flash shape, on one camera (every other camera under
  `_PHANTOM_OTHER_MAX`), and with a peak under `_PHANTOM_PEAK_MAX`. It records nothing
  and hands its cooldown back. Time alone would swallow real darts. Gaps of about
  1.3–2.1 s sit on the flash's end. One such settle (a change of 58 px) had been served
  as a miss with no position.
- The LED flash while it is lit is not a dart (`flash_on_change`). About 0.88 s after a
  verdict the cooldown's edge re-reads the board with the flash on. A strip that lights
  a spot beside the board on one camera can read over the light floor. Within
  `DT_LED_FLASH_S` of the verdict (`landed_at` against `verdict_flash_at`), a settle is
  light only by shape: at least three cameras, the second largest under
  `DT_FLASH_OTHER_MAX` (10), the change under `DT_FLASH_ONE_CAM_MAX` (400) until the
  rig knows its median dart and then under that median, and the peak at most
  `DT_FLASH_PEAK_RATIO` (2.5) times the change. `DT_FLASH_OTHER_MAX=0` turns this rule
  off. It records nothing, keeps the reference, and hands its cooldown back. A real
  dart seen by more than one camera still scores. A bounce-out with a high peak stays
  a bounce-out. A change as big as the median dart is held.
- A lamp switched on an empty board can become the new empty picture
  (`DT_LIGHT_REF`, on; `light_ref_adopt`). The settle is an obstruction and is dropped.
  When the board judge still reads the playing area empty, the board waits until it
  has been still for `DT_LIGHT_REF_QUIET_S` (1.0 s), then takes two looks at least
  `DT_LIGHT_REF_LOOK_S` (0.5 s) apart. If both looks agree and the judge still reads
  empty, the newer picture becomes the empty reference. `DT_LIGHT_REF=0` turns this
  off. After `DT_LIGHT_REF_MAX_S` (60 s) the board gives up (`light_ref_gave_up`). A
  lamp switched while darts are in the board still needs a manual pull. A lamp that
  also changes the playing area is not adopted. An arm or a body in front of the board
  is not adopted.

## The throw cooldown

`DT_COOLDOWN_S` is 1.0 s after every emit from the motion state machine. It still blocks
every new episode for that full second, so a dart's wobble and its own flash coming on
never start an episode of their own.

- The pull hands its cooldown back (`DT_PULL_RELEASES_COOLDOWN`, on;
  `pull_cooldown_released`). Otherwise no new episode starts until about a second after
  the takeout row, whatever `DT_POST_PULL_SUPPRESS_S` says. `begin_visit` releases it
  (`monitor.release_pull_cooldown`, named by the pull's own settle) right after it arms
  the suppress, so the suppress alone sets the edge for dart 1. Nothing changes while the
  suppress outlasts the cooldown. A pull completed by a dart thrown into its confirm wait
  keeps that dart's cooldown. A manual Pull has no settle to hand back. A settle whose
  motion started in the window the old cooldown still covered, and whose change is under
  the light floor, is light (`release_light_change`, `via=pull_release`). The pull's tail
  inside the suppress is still never read.
- A burst the cooldown refused is read at the edge (`DT_COOLDOWN_REARM`, on;
  `cooldown_rearm`, then that read's own verdict rows). The machine remembers the first
  tick at or over the trigger that the cooldown refused. It does not remember one under a
  suppress. The memory is cleared at every emit, every new episode, `suppress()` and
  `release_cooldown()`. If the board is quiet at the edge, it re-arms and settles there:
  the read is about 1.5 s after the landing, against the last dart's frames, through the
  normal gate. The throw is dated by the refused burst (`motion_at`), not by the edge.
  A re-armed read is not a dart by itself. A change under the light floor is light
  (`release_light_change`, `via=cooldown_rearm`): the flash coming on over the trigger,
  or the previous flash going off inside the next dart's cooldown. A read that finds the
  board unchanged is an IGNORE that hands its cooldown back. It never auto-records a
  bounce-out (`bounce_lockout`, `via=cooldown_rearm`): its peak is the refused burst's,
  and a hand between throws peaks there. A bounce-out inside the cooldown stays
  unrecorded. The flash-off and release-light guards apply as they do to any settle.
- A dart whose flight stays under the trigger arms nothing. A dart that sags after an
  early settle and reads above the light floor again can be read twice. The check for
  that is two holds within 1.5 s, the second under half the board's median dart.

## Pause

Pause (`trainer/pipeline/pause.py`) stops every verdict while a hand is at the board on
purpose: straightening the number ring, for example. Decide returns before the takeout,
the settle, the reconcile net and the dispute probe. The monitor is suppressed again every
tick. `write_anchor` refuses every writer. Detect now, Pull, Clear visit, Revert pull, and
a resumed visit's Confirm answer 409. Pause never resumes by itself.

Resume waits for a still, LED-quiet board (`DT_PAUSE_RESUME_QUIET_S`, and gives up after
`DT_PAUSE_RESUME_MAX_S`), then reads once against `prev_frames` — the frames the next dart
will be read against.

| change | no dart of the visit standing | darts standing |
|---|---|---|
| under `_EMPTY_THRESH` | `unchanged` | `unchanged` |
| board reads empty against the anchor | — | `pulled` on the first Resume (the manual-pull door) |
| under `DT_PAUSE_ADOPT_MAX` (`_REF_ADOPT_MAX`) | `rereferenced` only in the idle refresh's trusted state, against both the visit reference and the empty anchor; otherwise the board asks | `visit_kept`: the darts stay. `st.pause_ref` is the next dart's reference. That dart is stamped `after_pause` and stays out of training |
| larger | asks to take out any dart. The next Resume is `cleared_by_player`. The round reference is `ref_dirty` (opener `pause_resume`) | asks to pull the darts. The next Resume is `pulled` through the manual-pull door |

The board cannot tell a moved ring from a dart above the after-pull check's light ceiling,
so it never adopts one there by itself.

## Which layer failed

Four layers fail independently. Name the layer before changing a threshold or a model.

| layer | what it is | how it fails |
|---|---|---|
| gates | pixel counts; they decide whether the model runs | a threshold from another board, or a reference that is not the empty board |
| calibration geometry | per-camera homography and orientation, in board millimetres | a wrong or unconfirmed orientation shifts every score by a sector. The model still returns a point |
| feature geometry | warp, motion diffs, shaft lines, coverage masks; shared by training and serving | the train frame is not the serve frame, or the channel order is wrong. See [`RIG_FRAME.md`](RIG_FRAME.md): one draw was 80.6% exact against 62.0% |
| score geometry | `score_at()` rings and sectors, fixed millimetre constants | pure rules |

Emptiness and the previous dart are different objects. One object used as both let a false
pull re-reference a board that still held darts, after which every later comparison was
arithmetic on that picture: the board reported clear with darts standing, and the real pull
was read as a throw. It continued until a person pressed Pull. `empty_anchor` is now a
separate object with the writer list in `anchor_write`, and `gate.classify()` is pure.
That split makes a poisoned emptiness impossible to write by accident. It does not make a
false takeout impossible. An occlusion that really does drop content against a true anchor
still fires one. A false takeout can be undone (`/visit/resume`).

Tracing the code shows that the live path and the training path share one feature builder,
that frame and channel order are stamped into the ONNX, and that scoring is pure geometry.
It does not say whether a given model is accurate on a given board. An accepted throw is
the board's own answer unless a player corrects it. Corrected throws are what a later model
can learn from. What to correct is in [`CORRECTION_POLICY.md`](CORRECTION_POLICY.md).

## Not a gate yet

Confidence is recorded on every proposal. Nothing rejects a dart because the confidence is
low. A threshold has to come from the distribution of real darts against phantoms that the
phantom action collects. A guessed cut would reject real darts.

A bounce-out rule of the form "a high motion peak and no board change" uses the same
signal. It needs the same evidence before it can commit a miss on its own.
