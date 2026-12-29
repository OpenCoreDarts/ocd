"""Detection/calibration tunables. Read these via `params.<NAME>` from code that can be
monkeypatched (tests patch e.g. RECONCILE_ON at runtime); a from-import freezes the value.
Every threshold here is per-rig empirics, not physics — see the per-constant comments."""
import os

from model.constants import (  # torch-free shared constants
    CAL_TRUST_REPROJ_MM,
    CAL_MIN_RING_FLIPS,
    CAL_MAX_COLORED_SAME,
    CAL_MIN_WIRES,
    CAL_MIN_WIRES_CONFIRMED,
    CAL_CONFIRM_FLIPS,
    CAL_MAX_INTERP,
)

_ACCEPT_TOLERANCE_MM = 6.0   # tap within this of the model's guess AND in the same segment counts as "accepted"
_EMPTY_THRESH = 30           # board_change vs the empty reference below this = board cleared (takeout).
                             # On-rig: real pulls read ~0-5; false takeouts that broke the loop read
                             # 48-140 (all under the old 150) — 30 cleanly separates them.
def _env_s(name: str, default: float) -> float:
    """Timing tunable (seconds). Env-overridable PER RIG with the tuned value as the default —
    these are tunings, so they should be configurable: changing a
    window must never need a release. Set in /etc/ocd-core/config.env. Overriding a fleet
    DEFAULT still goes through the A/B discipline; per-rig experimentation is the point."""
    try:
        return float(os.environ.get(name, "") or default)
    except ValueError:
        return default


def env_num(name, default, cast=float):
    """Numeric tunable (count, ratio, ms). Same contract as `_env_s`: unset, empty or bad falls
    back to `default` (which may be None for "not set")."""
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        return cast(raw)
    except ValueError:
        return default


_FLAG_ON = ("1", "true", "yes", "on")
_FLAG_OFF = ("0", "false", "no", "off")


def env_flag(name: str, default: bool = False, env=None) -> bool:
    """On/off switch. The one parser for every DT_* flag: 1/true/yes/on and 0/false/no/off,
    any case, surrounding whitespace ignored. Unset, empty or unrecognised keeps `default` — a
    typo in config.env must never flip a feature, and never stop the board from starting.
    `env` is a mapping to read instead of os.environ (tests).

    Deliberately NOT routed through here: the write guards DT_REWRITE_LEGACY_ANCHOR /
    DT_REWRITE_REPO_PIN / DT_ALLOW_CONCURRENT accept exactly "1" (a guard against an accident
    must not be opened by "yes"), and DT_TRACE_SETTLE is a 0/1/2 level, not a switch."""
    e = os.environ if env is None else env
    v = str(e.get(name, "")).strip().lower()
    if v in _FLAG_ON:
        return True
    if v in _FLAG_OFF:
        return False
    return default


_THROW_THRESH = 35           # board_change vs the previous dart above this = a new dart landed.
# After a settle IGNORE that recorded nothing, how much of the throw cooldown to
# keep. Default 0.0: the emit already required 0.25 s of low motion, and the
# FSM's `>` on cooldown_s waits one tick. ≥0.24 s swallows dart 3 when it lands
# 0.237 s after an inc=0 ignore.
_IGNORE_COOLDOWN_S = _env_s("DT_IGNORE_COOLDOWN_S", 0.0)
# Cooldown re-arm: motion at or over the
# trigger that the throw cooldown refused is read when the cooldown ends (motion_fsm, a `rearm` emit)
# instead of being lost or found only by the previous dart's LED flash going off (measured:
# 9 of 41 darts landed inside the cooldown, 3 lost, 6 rescued by the flash-off). The cooldown still
# blocks every episode for its full second. A re-armed read goes through the normal gate; a change
# under the rig's light floor is light (via=cooldown_rearm) and it never auto-records a bounce-out.
# 0 restores today's FSM.
COOLDOWN_REARM = env_flag("DT_COOLDOWN_REARM", True)
_TAKEOUT_CONFIRM_MAX_S = _env_s("DT_TAKEOUT_CONFIRM_MAX_S", 3.0)  # pull-confirmation ceiling: a takeout verdict that is NOT
                             # confirmed-empty waits up to this long for a quiet re-read before
                             # executing anyway (true partial pulls execute at the ceiling with an
                             # honest fresh reference). A POLICY timeout, not a px threshold — the
                             # 23:41 cascade must not be re-tuned via _EMPTY_THRESH.
_TAKEOUT_CONFIRM_MIN_QUIET_S = _env_s("DT_TAKEOUT_CONFIRM_MIN_QUIET_S", 0.35)  # continuous motion-quiet before a CLEAN re-read may execute
                             # the takeout (arm must fully leave). Ceiling still wins so a noisy
                             # scene cannot wedge. Clean same-tick takeouts (residual already <
                             # EMPTY at verdict) skip this — fast path untouched.
                             # A pull whose whole-image residual needs the confirm wait, while the board judge (DT_BOARD_JUDGE >= 1,
                             # shadow by default on every rig) reads the PLAYING AREA empty, executes at once instead of at the
                             # ceiling (two pulls at 3.7 s, residual 238/208, judge 0). Nothing else changes: the pull keeps its whole-image
                             # residual, so it is still dirty (longer blind window, round reference unverified, no anchor write,
                             # the offset streak and heal as before). Only where the judge can answer (a bank and calibration
                             # masks); a residual of _PULL_JUDGE_EMPTY_MAX or more keeps the wait — the judge cannot see an arm
                             # outside the playing area, and the arm-in-frame case read 710. Field fast-path cases: 50-348.
PULL_JUDGE_EMPTY = env_flag("DT_PULL_JUDGE_EMPTY", True)
_PULL_JUDGE_EMPTY_MAX = _env_s("DT_PULL_JUDGE_EMPTY_MAX", 400)
# A dart thrown into a confirm wait (the next player's dart 1 superseded the
# pull and the whole visit was disputed against the old full card) completes the pull first, from the
# wait's last quiet re-read, and is then scored as dart 1 of the next visit. Only a settle that ADDS a
# dart-sized change on two or more cameras over that re-read; a pull-back, a hand, a one-camera change
# or a wait without a quiet re-read keep today's supersede. The pull then arms the clean blind window
# (the hand is long gone; the FSM cooldown after the dart's emit covers the same second).
PULL_DART_IN_WAIT = env_flag("DT_PULL_DART_IN_WAIT", True)
_POST_PULL_SUPPRESS_S = _env_s("DT_POST_PULL_SUPPRESS_S", 1.0)  # motion suppress after a clean takeout (hand leaving)
_POST_PULL_SUPPRESS_DIRTY_S = _env_s("DT_POST_PULL_SUPPRESS_DIRTY_S", 1.8)  # longer after a dirty/ceiling takeout — board still settling
# The pull hands back the throw cooldown its own settle started, so the suppress above alone sets the
# first-dart edge. The pull's emit used to
# keep the FSM blind until about +0.9 s whatever the suppress said: with DT_POST_PULL_SUPPRESS_S=0.6
# no dart 1 started before +0.88 s on a board. No effect while the suppress outlasts the cooldown
# (the defaults 1.0 / 1.8). A pull completed by a dart (DT_PULL_DART_IN_WAIT) keeps the dart's
# cooldown. From the suppress end to the old edge a change under the rig's light floor is light
# (decide._release_light_change via=pull_release), as the cooldown kept it out before. 0 restores.
PULL_RELEASES_COOLDOWN = env_flag("DT_PULL_RELEASES_COOLDOWN", True)
# Empty-board photograph quality (slow players / hand-in-frame at game start
# or "Reset round" poisoned the visit reference → constant phantom dart 1). When we have an
# empty_anchor judge, refuse to accept frames residual ≥ _EMPTY_THRESH; without one, require two
# consecutive captures that agree. Always returns a best-effort frame set after the last try so
# play is never hard-blocked — only delayed.
_CLEAN_BOARD_TRIES = env_num("DT_CLEAN_BOARD_TRIES", 4, int)
_CLEAN_BOARD_WAIT_S = _env_s("DT_CLEAN_BOARD_WAIT_S", 1.0)
# Accepted-dirty streak: when every ACCEPTED takeout leaves residual ≥ _EMPTY_THRESH
# for K visits and the residuals are flat OR climbing, the empty_anchor is offset (lighting /
# AE / mid-session drift) but still "playable" — confirm waits burn the full 3s every pull.
# Auto-heal rewrites empty_anchor from a quiet POST-takeout capture (never verdict frames).
_OFFSET_STREAK_K = 3
_OFFSET_STREAK_CV = 0.15      # (max−min)/mean; 932–970 ≈ 0.04 on the reboot case
# The player's heads-up ("the board has not looked empty after the last N pulls") comes after this
# many dirty pulls in a row — deliberately BELOW _OFFSET_STREAK_K, which arms the heal: at the same
# count the notice led the heal by seconds. 1 would fire on every stray dirty pull.
_OFFSET_WARN_K = env_num("DT_OFFSET_WARN_K", 2, int)
# A SMALL steady offset counts too (knocked number ring, pulls read 114/105/112/94 against the anchor
# — under the LED-sized 300 floor, so it never healed and every empty photograph was refused). Window all >= this and
# within max(_OFFSET_SMALL_TOL, CV x mean) of each other.
_OFFSET_SMALL_FLOOR = _env_s("DT_OFFSET_SMALL_FLOOR", _EMPTY_THRESH * 2)
_OFFSET_SMALL_TOL = _env_s("DT_OFFSET_SMALL_TOL", 30)
# A SMALL offset after a pull (from _EMPTY_THRESH up to this, far under a dart's ~500) re-learns the
# empty board at the first quiet recheck — no streak, no warning (the board is
# already slow for a pull or two before the warning and the heal came; a board's run read 100, 90,
# 66, 66 and healed only at the fourth pull). Larger offsets keep the streak + warning path.
# 0 = off (the streak only, as before 0.11.33).
_OFFSET_FAST_MAX = _env_s("DT_OFFSET_FAST_MAX", 200)
# A "throw" seen by ONE camera only (every other below _PHANTOM_OTHER_MAX px), with motion under
# _PHANTOM_PEAK_MAX and no new content, while darts are already in, is a dart in the board settling,
# not a new one: ignored (trainer/pipeline/decide.phantom_one_cam, 0.11.33). DT_PHANTOM_ONE_CAM=0 = off.
_PHANTOM_ONE_CAM = env_flag("DT_PHANTOM_ONE_CAM", True)
_PHANTOM_OTHER_MAX = _env_s("DT_PHANTOM_OTHER_MAX", 30)
_PHANTOM_PEAK_MAX = _env_s("DT_PHANTOM_PEAK_MAX", 150)
# revalidate arm: board_change(new_seat_frames, prior empty_anchor) at or above this
# rolls back to prior and pending-retries. Empty-board noise is ~0–5; a lighting phase
# flip is hundreds–thousands. Same floor as the offset-streak detector.
_SEAT_REVALIDATE_REJECT_PX = max(_EMPTY_THRESH * 10, 200)
# How long after leg_complete / game_over frames are unusable (rainbow, then a hard revert).
# The rainbow is 2.5s (ocd_wled config.celebrate_s, DT_LED_CELEBRATE_S) — halved
# because pace beats celebration length.
# The revert to zoned player+status at +5.17s read as IGNORE auto-bounce
# (peak 1215, empty board, nothing thrown) — start of the next leg.
# DERIVES from the rainbow length: guard = DT_LED_CELEBRATE_S + 1.0s margin (both services read
# the same env; ocd_wled/state_machine.py consumes DT_LED_CELEBRATE_S for the effect itself).
# DT_CELEBRATE_GUARD_S set explicitly wins over the derivation.
_CELEBRATE_GUARD_S = _env_s("DT_CELEBRATE_GUARD_S", _env_s("DT_LED_CELEBRATE_S", 2.5) + 1.0)
# game_new writes its anchor at once, then RE-CAPTURES it from decide_once this long after the
# game started (lighting + motion quiet, no darts down). The game_start event repaints the strip
# a few ms after the anchor frames were grabbed (anchor .208, LED POST .213), so
# the first anchor shows the idle colour and the game plays under another — 650–880 px on every
# empty board until offset_heal, four minutes later. 1.5 s covers the LED consumer's POST, the
# strip, and the cameras' AWB settling; the rainbow guard (_CELEBRATE_GUARD_S) is the other clock.
_GAME_START_ANCHOR_SETTLE_S = _env_s("DT_GAME_START_ANCHOR_SETTLE_S", 1.5)
# A settle burst that straddles the landing: the dart is in
# the newest of the three frames only, and their per-pixel median erases it in that camera. The
# check compares each camera's median with its newest frame (board_change_per_cam, 320x180): on 320
# normal throws (960 camera bursts, three rigs) that is 0 px at the MAXIMUM; a straddling throw read
# 289 / 124 / 412. At or above BURST_STRADDLE_PX on any camera the monitor waits
# BURST_STRADDLE_WAIT_S and takes a fresh three-frame burst, at most BURST_STRADDLE_RETRIES times,
# then hands on what it has. BURST_STRADDLE_PX 0 turns the check off.
BURST_STRADDLE_PX = env_num("DT_BURST_STRADDLE_PX", 40, int)
BURST_STRADDLE_WAIT_S = _env_s("DT_BURST_STRADDLE_WAIT_S", 0.2)
BURST_STRADDLE_RETRIES = env_num("DT_BURST_STRADDLE_RETRIES", 1, int)
# How long a re-capture may wait past BURST_STRADDLE_WAIT_S for three fresh frames on every camera
# (a stalled camera must never hold the emit).
BURST_STRADDLE_FRAME_WAIT_S = _env_s("DT_BURST_STRADDLE_FRAME_WAIT_S", 0.3)
_LED_FLASH_S = _env_s("DT_LED_FLASH_S", 1.5)   # the LED sidecar's verdict flash (ocd_wled Config.flash_s)
# The flash going OFF, at the verdict + _LED_FLASH_S, settles as a small change on the camera the
# strip lights (cam0, landed + 2.06-2.07 s, peak 40-64). Within this long after that
# moment a settle under the rig's light floor (multi_dart.drift_floor), seen by ONE camera (every
# other under _PHANTOM_OTHER_MAX) and moving little (peak under _PHANTOM_PEAK_MAX) is light, not a
# dart (decide._flash_off_change; one settle: inc 58 on cam0, scored a no-position
# MISS). Shape, not time: real darts land in this window all the time. 0 = off.
_FLASH_OFF_GUARD_S = _env_s("DT_FLASH_OFF_GUARD_S", 0.8)
# While the verdict flash is lit, a change on one camera only, smaller than a dart and without
# an impact, is the strip lighting a spot beside the board. The other two cameras stay under
# this count; 0 turns this rule off, and the size floor still applies.
_FLASH_OTHER_MAX = _env_s("DT_FLASH_OTHER_MAX", 10)
# Size cap until the rig knows its median dart; after that the cap is the median itself.
_FLASH_ONE_CAM_MAX = _env_s("DT_FLASH_ONE_CAM_MAX", 400)
# Peak / change. A real bounce-out in the same window reads far above this.
_FLASH_PEAK_RATIO = _env_s("DT_FLASH_PEAK_RATIO", 2.5)
_ANCHOR_FLASH_GUARD_S = _env_s("DT_ANCHOR_FLASH_GUARD_S", _LED_FLASH_S + 0.3)  #  how long after a VERDICT event (dart_landed / throw) frames are
                             # unusable as an empty_anchor. Mirrors ocd_wled Config.flash_s (DT_LED_FLASH_S)
                             # (1.5s) plus SSE + WLED-POST latency. Since 0.9.22 that flash is
                             # FULL-BRIGHT WHITE (mapping.py: green-on-green read as a dead strip)
                             # — photometrically the opposite of the dim green it
                             # replaced, which is why it never mattered before. An anchor written
                             # from a frame lit by it poisons the empty-board anchor:
                             # 81/81 takeouts read a constant ~575px against a
                             # phase-coloured anchor. Raise this if the flash gets longer; do NOT
                             # solve it by making the flash dim again (that is the bug the bright flash fixed).
_BOUNCE_PEAK = 120           # motion peak >= this with NO board change = bounce-out CANDIDATE
                             # (hint / bounce_candidate). Hand blips sit lower; real hits higher.
                             # Rim/double darts (Bob's 27) are small in the downscaled view: on-Pi
                             # those throws read inc 45-56 (missed at 60); noise floor is near 0.
                             # The IGNORE-path hint is suppressed at inc==0: that
                             # signature is deflection-off-dart, not a bounce. Auto-record still
                             # needs _BOUNCE_PEAK_AUTO.
_BOUNCE_PEAK_AUTO = 250      # IGNORE-path auto-record needs a STRONGER impact than the hint.
# The pull-hand's tail
# arrives the instant the post-pull suppress expires (~1.8s) and lands on the next evaluation at
# a mechanical 2.05–2.13s after the takeout — high peak, tiny content delta, the exact signature
# of a real bounce-out. Within this window after a takeout NO bounce may be recorded or hinted:
# a human cannot pull, walk, throw, hit and drop a dart in 2.5s (real first darts: p5 = 3.5s,
# n=271 same day; real mid-visit bounces sat at 7.6–20s and are untouched).
_BOUNCE_TAKEOUT_LOCKOUT_S = _env_s("DT_BOUNCE_TAKEOUT_LOCKOUT_S", 2.5)
# Out-of-turn parked early darts (decide.buffer_out_of_turn): the motion that fired was NOT necessarily
# ours — the opponent's takeout seen by one camera looks the same — so the tip has to be clearer
# than for a live dart before it is kept. Two phantoms parked at
# confidence 0.053 / 0.056 and flushed into the next visit as S8 / S7; every real hold that night
# was ≥ 0.17 (p10 0.38, median 0.71). A no-position proposal is never parked either.
OOT_MIN_CONF = env_num("DT_OOT_MIN_CONF", 0.1, float)
# A hold the motion path did not make (the out-of-turn flush; a handover hold later) publishes
# dart_landed, and the LED flash it starts is not covered by the FSM cooldown a motion emit
# starts. For this long after such a hold, a settle whose change is under the rig's light floor
# (multi_dart.drift_floor: _REF_ADOPT_MAX or a fraction of the rig's median dart) is taken for
# light, not scored. A 107 px cam0-only settle 0.59 s after a flush
# was held as a MISS; 6 of 24 flushes drew one, 5 scored.
# Defaults to the flash guard's length.
_RELEASE_LIGHT_GUARD_S = _env_s("DT_RELEASE_LIGHT_GUARD_S", _ANCHOR_FLASH_GUARD_S)

# Camera standby: the cameras
# close after this many idle minutes (no game, held visit, calibration or online seat). 0 = never
# (the default until ocd-dartswitch knows "asleep"); the cameras button
# works either way. A view that needs live frames (cameras pane, live calibration view) holds them
# awake for CAMERA_LEASE_S after its last request — never longer, so a closed tab cannot.
CAMERA_STANDBY_MIN = env_num("DT_CAMERA_STANDBY_MIN", 0.0, float)
CAMERA_LEASE_S = _env_s("DT_CAMERA_LEASE_S", 30.0)
# `board_wake` goes out at most this often: the calibration's live view asks for a picture about
# once a second, and the event list is short. It must stay under the shortest time after which a
# light may go dark by itself (ocd_wled.config.MIN_IDLE_OFF_MIN), or a wake is left out in the dark.
BOARD_WAKE_REPEAT_S = _env_s("DT_BOARD_WAKE_REPEAT_S", 30.0)
# The pull-time
# `turn` publication flips the player-zone LED ~instantly, while the new visit's reference was
# photographed under the OLD lighting — AE + reflection drift then crosses the trigger at the same
# mechanical 2.1s and diffs 59-75px against the stale reference → phantom THROW → "phantom to
# MISS" as dart 1. Two halves, both required: the flip is DEFERRED into the post-pull suppress
# window, and the post-takeout recheck ADOPTS a fresh reference under the final turn lighting.
_TURN_FLIP_DELAY_S = _env_s("DT_TURN_FLIP_DELAY_S", 0.4)
                             # must stay < _POST_PULL_SUPPRESS_S (1.0): a flip outside the suppress
                             # window re-creates v14 at a different timestamp (test-pinned).
_REF_ADOPT_MAX = _env_s("DT_REF_ADOPT_MAX", 150)
                             # recheck drift below this (and > 0, zero darts down) = lighting, adopt
                             # as ref_frames; a real dart reads >= ~500 and motion claims it first.

# Two darts in one detection (trainer/multi_dart.py). A dart that lands during the
# after-pull check is seen by that check only; the next detection then holds two darts under one
# position. The check remembers a dart-sized change, the next detection is compared with it. All of
# it is relative to the rig's own numbers; none of these is a pixel count.
# The round's stored reference (trainer/pipeline/round_ref.py): a round opened on frames that
# did not read empty (a pull executed at the confirm ceiling, a manual Pull, a new game or a resume on a
# board that did not read empty) takes its stored reference again once the board reads empty against
# the rig's own empty judge (_EMPTY_THRESH, never a new pixel count), before dart 1. Looks run on quiet
# ticks only, from the monitor's freshest frames (no capture, nothing in the throw path).
_REF_RETAKE_AFTER_S = _env_s("DT_REF_RETAKE_AFTER_S", 0.7)    # first look this long after the round opened
_REF_RETAKE_EVERY_S = _env_s("DT_REF_RETAKE_EVERY_S", 0.5)    # at most one look per this many seconds
_REF_RETAKE_MAX_S = _env_s("DT_REF_RETAKE_MAX_S", 20.0)       # no empty reading by then: the round is ref_dirty
# Quiet 0-dart idle reference refresh (trainer/pipeline/idle_ref.py).
# Cold USB cameras waking
# from standby warm up over ~15 min (0.6-0.8 px radial expansion + focus shift at 1280x720 while
# 320x180 board_change still reads 0 px), and afternoon daylight shifts slowly while a game sits open.
# Roll st.ref_frames, st.empty_anchor and the stored round reference forward periodically on a
# continuously quiet 0-dart board. 0 = off.
# OFF by default: switch it on per rig with DT_IDLE_REF_EVERY_S=60 in
# /etc/ocd-core/config.env.
IDLE_REF_EVERY_S = _env_s("DT_IDLE_REF_EVERY_S", 0.0)
IDLE_REF_QUIET_S = _env_s("DT_IDLE_REF_QUIET_S", 10.0)
IDLE_REF_MAX_DRIFT = env_num("DT_IDLE_REF_MAX_DRIFT", _REF_ADOPT_MAX, int)
# Empty-board lamp change (trainer/pipeline/light_ref.py). A lamp switched off on an empty
# board changes every camera; the settle is dropped as an obstruction, but the old empty
# picture stays, so the next dart and the pull are misread. When the board judge still reads
# the playing area empty, the new picture becomes the empty reference once the board is still.
# 0 = off. A lamp switched while darts are in the board still needs a manual pull; a lamp
# that also changes the playing area is not adopted.
LIGHT_REF = env_flag("DT_LIGHT_REF", True)
LIGHT_REF_QUIET_S = _env_s("DT_LIGHT_REF_QUIET_S", 1.0)
LIGHT_REF_LOOK_S = _env_s("DT_LIGHT_REF_LOOK_S", 0.5)
LIGHT_REF_MAX_S = _env_s("DT_LIGHT_REF_MAX_S", 60.0)
# Pause detection (trainer/pipeline/pause.py): Resume waits until the board has
# kept still (motion under RECONCILE_QUIET_PX, no LED flash) this long, gives up and stays paused after
# PAUSE_RESUME_MAX_S, and takes a change up to PAUSE_ADOPT_MAX px (the after-pull check's own "light,
# not a dart" ceiling) as the board's new baseline. Above it the board cannot tell a moved ring from a
# dart: it asks to be cleared.
PAUSE_RESUME_QUIET_S = _env_s("DT_PAUSE_RESUME_QUIET_S", 1.0)
PAUSE_RESUME_MAX_S = _env_s("DT_PAUSE_RESUME_MAX_S", 15.0)
PAUSE_ADOPT_MAX = env_num("DT_PAUSE_ADOPT_MAX", _REF_ADOPT_MAX, int)
MULTI_DART_HINT = os.environ.get("DT_MULTI_DART_HINT", "1") != "0"   # 0: no hint, no stamp, no memory
_MULTI_DART_RATIO = _env_s("DT_MULTI_DART_RATIO", 1.25)
                             # the detection's change / the remembered change, at or above = two
                             # darts. Three rigs, 30 days: not flagged read 0.44-1.22 (n=189, median
                             # 1.00, the same dart detected late), flagged 1.28-2.95 (n=34). 1.25
                             # sits in that gap, chosen on the same rows.
_MULTI_DART_DRIFT_FRAC = _env_s("DT_MULTI_DART_DRIFT_FRAC", 0.4)
                             # a change at the check is remembered from this fraction of the rig's
                             # median dart (known after 20 darts of this run); never under
                             # _REF_ADOPT_MAX, which is also the floor until then.
_MULTI_DART_MAX_AGE_S = _env_s("DT_MULTI_DART_MAX_AGE_S", 30.0)
                             # a remembered change older than this is not held against a detection
                             # (a lamp switched on is a change too). Field cases were 0.5-9 s old.
_MULTI_DART_SIZE_RATIO = _env_s("DT_MULTI_DART_SIZE_RATIO", 0)
                             # 0 = off. >0: also flag a detection this many times the rig's median
                             # dart with nothing remembered. Off because at 3.0 it was wrong more
                             # often than right on every rig; poll_throw logs size_ratio either way.
PULL_WINDOW_SHADOW = env_flag("DT_PULL_WINDOW_SHADOW", True)
                             # Log-only: after a pull, a quiet dart-sized change on >= 2 cameras
                             # is scored against the visit reference and written as
                             # pull_window_shadow. Nothing is held or committed. 0 turns the
                             # log off. There is no switch that scores that dart.
                             # An obstruction is never a dart: an arm in front of the
                             # board read inc 11254 (content 0 -> 17741) with no position, was held as a MISS, and its leaving
                             # 53 ms after the hold read as a pull that committed it as the player's whole visit. Measured on
                             # the stored decision logs (38 logs, 2147 detections): per log, median dart 347-630, 99.9th pct 649-2065,
                             # largest change with a position 2596. A detection is an obstruction when it
                             # has NO position and its change is at least the larger of these two:
_OCCLUSION_INC = _env_s("DT_OCCLUSION_INC", 4000)
                             # pixels (max over cameras) — the floor until the rig knows its median
                             # dart, and the floor after that too. 1.54x the largest change with a
                             # position on any rig (2596, on a board whose median dart is only 347);
                             # the incident was 2.8x this. 3114 (no position, left a
                             # dart-sized residue: an arm WITH a dart, most likely) stays below it.
_OCCLUSION_SIZE_RATIO = _env_s("DT_OCCLUSION_SIZE_RATIO", 8.0)
                             # x the rig's own median dart (multi_dart.SizeTrack, after 20 darts):
                             # follows a rig whose cameras see bigger darts. The widest spread seen
                             # was 2596 at 7.5x that board's median 347; darts on one board read
                             # <= 1.72x the median that session; the incident read 23.35x.
_OCCLUSION_LEAVE_S = _env_s("DT_OCCLUSION_LEAVE_S", 10.0)
                             # the settle after a discarded obstruction within this long is that
                             # obstruction leaving: its motion records no bounce-out.
_TAKEOUT_MIN_AFTER_HOLD_S = _env_s("DT_TAKEOUT_MIN_AFTER_HOLD_S", 1.0)
                             # a pull this soon after a dart was held is not a pull: nobody reaches
                             # the board that fast. 812 real pulls in the same logs: the fastest came
                             # 2.04 s after the last hold (the only faster ones, 0.053 s and 1.88 s,
                             # were both obstructions). Such a takeout commits nothing.
                             # When a player pins a model and starts a game, the swap is idle-only and
                             # a pin that lands after dart 1 would otherwise wait until the next game. When a MANUAL pin is
                             # not yet serving at game start, wait for the download/swap this long (the measured download is
                             # ~1s), then start anyway on the current model with an explicit warning. One wait per pinned
                             # version: an unreachable central must not tax every offline game start (offline-first rule).
_MODEL_GATE_S = _env_s("DT_MODEL_GATE_S", 8.0)
                             # Residual settle after a stuck dart
                             # re-fired peak 163/166 with inc=0 + darts still in → phantom
                             # auto-bounce (player removed as phantom). Hint still at 120 so the
                             # button can light; auto only when peak is clearly a hit-and-left.
_BOUNCE_CONTENT_DELTA = 70   # content_after − content_before at or below this, WITH peak ≥
                             # _BOUNCE_PEAK, is a mid-visit bounce on the THROW path (auto-record
                             # when AUTO_BOUNCE is on — held, late_add, undoable before Confirm).
                             # After maxcam (0.3.79) `inc` no longer separates bounces from darts;
                             # content delta does for "nothing stuck" bounces. Started at 100
                             # (bounces ≤69; real floor ~244), then cut to 70 after
                             # empty-board noise Δ=98 auto-bounced with nothing thrown (phantom
                             # removed) — keeps the bounce max (+69) and kills
                             # that FP. Does NOT catch stick-then-fall.
_BOUNCE_CONTENT_DELTA_MIN = -180  # more negative than this is pull-settling, not a bounce.
                             # Measured bounces bottomed at −129;
                             # leftover motion after a dirty takeout auto-bounced at Δ=-409/-513/-562
                             # (peak 161–267). Lighting step change: Δ=-433 on a real T20.
_ANCHOR_STALE_READS = 4      # consecutive DISPUTED reads on ONE live dispute before the anchor is
                             # declared SUSPECT (a pull nudged cam1 ~1°
                             # — under the 2.5° drift gate, but the pixel-space empty anchor read
                             # ~4200 forever, so the dispute looped 12 reads/11 min with the player
                             # throwing darts into it). Advisory only: the UI escalates to "pull ALL
                             # darts, then tap 🖐 Pulled — re-sync" (POST /visit/new re-anchors,
                             # human authority). Never an auto-takeout — a stale anchor cannot tell
                             # "camera moved, board empty" from "darts still standing".
_CAL_MAX_REPROJ_MM = CAL_TRUST_REPROJ_MM    # 12.0 — /calibrate rejects + keeps the old if any camera
                             # fits worse. Clean fits are ~8mm; the solver's bad mode (geometry 6.5°
                             # off) is >=15.26mm. The old limit of 20.0 let the bad mode go live and
                             # poisoned three weeks of training.
_CAL_MIN_RING_FLIPS = CAL_MIN_RING_FLIPS    # shared with Phase-A reclassify (model.constants)
_CAL_MAX_COLORED_SAME = CAL_MAX_COLORED_SAME
_CAL_MIN_WIRES = CAL_MIN_WIRES
# 16 or 17 wires pass when both rings and the wire colours agree (model.constants). Set the first to 18 to switch
# that off.
_CAL_MIN_WIRES_CONFIRMED = env_num("DT_CAL_MIN_WIRES_CONFIRMED", CAL_MIN_WIRES_CONFIRMED, int)
_CAL_CONFIRM_FLIPS = env_num("DT_CAL_CONFIRM_FLIPS", CAL_CONFIRM_FLIPS, int)
_CAL_MAX_INTERP = CAL_MAX_INTERP
# A camera that does not fit gets this many pictures in one press on Calibrate, the first one included; no new one is
# taken once this many seconds have gone by.
CAL_PICTURES = env_num("DT_CAL_PICTURES", 4, int)
CAL_PICTURES_S = _env_s("DT_CAL_PICTURES_S", 12.0)
# What a camera that failed is told about its picture (trainer.calib_attempt.picture_facts). Good pictures measure
# 200-250 / under 5 % / 0.27-0.40; the solver starts to fail near 125 / 20 % / 0.70. Only a clear case gets a hint.
CAL_HINT_DARK = env_num("DT_CAL_HINT_DARK", 150.0)
CAL_HINT_WASHED_OUT_PCT = env_num("DT_CAL_HINT_WASHED_OUT_PCT", 20.0)
CAL_HINT_BLUR = env_num("DT_CAL_HINT_BLUR", 0.65)
# A camera done in an earlier attempt still counts while the board sits within this many pixels of where it was, and
# the two pictures match at least this well. One pixel is at most 2 mm on the board; an untouched camera measured
# 0.9 and more, a board turned by two fields (which looks almost the same) 0.73 at best.
CAL_KEEP_MOVED_PX = env_num("DT_CAL_KEEP_MOVED_PX", 1.0)
CAL_KEEP_MATCH = env_num("DT_CAL_KEEP_MATCH", 0.8)
# The reconcile net is OFF unless asked for. See _reconcile() for why: motion-based new-dart and
# pull-out detection was reported 100% correct over weeks; a net that second-guesses it can only add
# darts, never remove them. It invented phantoms on both rigs within hours of being switched on.
RECONCILE_ON = env_flag("DT_RECONCILE")
# The SHADOW reconcile: a settled-state chain kept on every motion segment and a
# visit-end `shadow_reconcile` event that drives nothing. Its bias is documented (phantom_risk = 1 on
# nearly every takeout) and nothing reads it. Off by default since
# 0.11.15: the chain cost a full 3-frame median per motion segment, waggles and pulls included, on the
# motion thread (Step 1). 1 = back on.
SHADOW_RECONCILE = env_flag("DT_SHADOW_RECONCILE", False)
# Geometry shadow: 0 = off (no thread, no rows), 1 = run the classical
# huber tip estimator on a low-priority worker beside every live proposal and LOG the pair. It never
# touches a score. ON by default: a measured settle p50
# 0.258 s on / 0.261 s off, fps 29.9 on every camera both halves, 96.5 ms p50 / 192 ms max per answered
# throw off the decide path. DT_GEOM_SHADOW=0
# in /etc/ocd-core/config.env turns it off per rig, like every other DT_* tunable.
try:
    GEOM_SHADOW = int(os.environ.get("DT_GEOM_SHADOW", "1") or "1")
except ValueError:
    GEOM_SHADOW = 1
# Which diff patches are "the dart" for the GEOMETRY estimators (arbiter + shadow): `colinear` = the largest patch
# plus the patches on its own line, `largest` = the largest patch alone (what shipped before 0.9.158). A shaft with no
# contrast against what is behind it (a black shaft over the black ring) splits the dart into
# flight + barrel, and `largest` threw the barrel away in 372 of that session's 417 camera views. Pairing run over
# 29,367 throws: coverage 0.35 -> 0.47 (huber) / 0.52 -> 0.66 (huber_shaft), error and bias unchanged.
# Geometry only: TipNet's own input keeps `largest` until a cache
# rebuild and retrain use the merged lines — train and serve must match.
GEOM_BLOB_VARIANTS = ("largest", "colinear")
GEOM_BLOB = (os.environ.get("DT_GEOM_BLOB", "") or "colinear").strip().lower()
if GEOM_BLOB not in GEOM_BLOB_VARIANTS:
    print("[params] DT_GEOM_BLOB=%r is not one of %s — using colinear" % (GEOM_BLOB, GEOM_BLOB_VARIANTS), flush=True)
    GEOM_BLOB = "colinear"
# Geometry ARBITRATION.
# ON by default, 0 = off. On = geometry serves the dart where it answered (trainer/pipeline/geom_arbiter.py) within
# DT_GEOM_ARB_DEADLINE_MS of the estimate's start, TipNet everywhere else (a seeded DT_GEOM_ARB_HOLDBACK share of
# games can be kept on TipNet). The guard stands it down when more than DT_GEOM_ARB_GUARD_SHARE of the last
# DT_GEOM_ARB_GUARD_N three-line estimates spread >= 5 mm. The radial bias is learned per calibration from the
# segments of every committed geometry dart (DT_GEOM_ARB_BIAS_MIN_N of them before it applies) — never set by hand.
GEOM_ARBITRATE = env_flag("DT_GEOM_ARBITRATE", True)
# Geometry first, also for "the model cannot tell" (0.9.149): a proposal below the
# model's no_position_conf used to become a sector-less MISS without geometry ever being asked — a
# dart the model put on the board (miss_mass 0.04) and geometry put 2 mm from the true S20 scored MISS.
# Such a dart now goes to the geometry arbiter like any other and is scored where geometry ANSWERED;
# where geometry is silent too it stays the no-position MISS (TipNet's vague dot is never claimed).
NOPOS_GEOMETRY = env_flag("DT_NOPOS_GEOMETRY", True)
# Board judge: empty = nearest of the last 15 confirmed-empty references,
# counted inside the playing area. 0 off, 1 SHADOW (default: logs its own verdict beside today's and decides no settle
# verdict; its empty reading does let a dirty pull skip the confirm wait, PULL_JUDGE_EMPTY), 2 the settle verdict uses
# its numbers.
BOARD_JUDGE = env_num("DT_BOARD_JUDGE", 1, int)


# A 150 ms deadline left 13% of darts falling back to TipNet
# on the clock alone. 350 ms: the shaft fallback costs p50 120 / p90 237 ms on hard darts
# on a Pi 5, and another board runs about 1.5x slower. A rig that answers sooner never waits this long.
GEOM_ARB_DEADLINE_MS = env_num("DT_GEOM_ARB_DEADLINE_MS", 350.0)
# Share of games whose geometry reads the pictures the "guided" way:
# the shaft fit first, the squat-blob fit,
# and a search for the third camera's line where two lines cross; +0.61 darts per 100 right on one board, fewer
# accepted darts changed. Drawn per game beside the arm, stamped as context.arb.vision. 1.0:
# all 7 pre-registered bar checks held across 356 games /
# ~15.3k darts (stage-1 wrong -1.47 pts, p = 0.006; timeouts flat; p90 97-159 ms < 250 ms).
# Revert with DT_GEOM_VISION_SHARE=0.
GEOM_VISION_SHARE = env_num("DT_GEOM_VISION_SHARE", 1.0)
# The guided reading's shift-tolerant second pass (+0.42 darts right per 100 offline). OFF by default: on a Pi it about
# doubles the estimate on the darts it runs on, and with the 350 ms deadline only ~6-23 % of its offline
# rescues would land in time (estimated from the benchmark's own timings). 1 = on (the pass is then
# skipped wherever it could not finish by the deadline).
GEOM_TOLERANT = env_flag("DT_GEOM_TOLERANT", False)
# 0 by default: per-model stats judge TipNet's own point (context.arb.tipnet_mm) against the
# final answer on every dart, so no game has to be held back to keep them clean. The knob stays for a deliberate
# comparison window.
GEOM_ARB_HOLDBACK = env_num("DT_GEOM_ARB_HOLDBACK", 0.0)
# Share of games in arm c: arm b, and where geometry is silent the segment the model's heatmap
# names, dot snapped into it. 0 since 0.11.28: the field A/B closed with arm d ahead (below), and arm d
# already carries the head. A model without the fourth output makes arm c behave as b. 0 = off, 1 = every game.
GEOM_ARB_HEAD_SHARE = env_num("DT_GEOM_ARB_HEAD_SHARE", 0.0)
# Share of games in arm d (0.9.140): arm c, and where geometry is silent the cameras' tip ends back the head
# or replace it (geom_arbiter.third_source). 1: on the darts where the
# arms differ, d was right on 73.5 % against c's 44.0 % (+29.5 points, 95 % CI +15.0 to +57.6, permutation
# p 0.0086). Every game is arm d now; 0 = off.
GEOM_ARB_TIP_SHARE = env_num("DT_GEOM_ARB_TIP_SHARE", 1.0)
# The tip ends replace the head only when they agree with each other: at least two of them within this many
# mm of their median (0.11.30). A scattered set says nothing; on a board's stamped darts it was right 0 of 7
# times against the dot's 5, an agreeing set 17 of 23 against 8. 0 = the old rule (any set may serve).
GEOM_ARB_TIP_AGREE_MM = env_num("DT_GEOM_ARB_TIP_AGREE_MM", 15.0)
# A MISS from the head moves an on-board dot past the ring only at this much mass (0.9.138).
GEOM_ARB_HEAD_MISS_MIN_MASS = env_num("DT_GEOM_ARB_HEAD_MISS_MIN_MASS", 0.5)
GEOM_ARB_BIAS_MIN_N = env_num("DT_GEOM_ARB_BIAS_MIN_N", 200, int)
GEOM_ARB_GUARD_N = env_num("DT_GEOM_ARB_GUARD_N", 40, int)
GEOM_ARB_GUARD_SHARE = env_num("DT_GEOM_ARB_GUARD_SHARE", 0.30)
# The wire refiner (trainer/pipeline/wire_refine.py): a second model that looks at the
# native pictures around the point stage 1 serves and picks among the fields around it. off = nothing runs;
# shadow = its answer is stamped beside every dart, nothing served changes; serve = where it names another
# field in time, that field is served. Default shadow: a board serves it only where its owner set it.
WIRE_REFINER = os.environ.get("DT_WIRE_REFINER", "")
# The model file; empty = data/wire_refiner.onnx beside the code (the deb ships it).
WIRE_REFINER_MODEL = os.environ.get("DT_WIRE_REFINER_MODEL", "").strip()
# Serve mode waits this long for the answer, from the moment stage 1 finished. A miss serves stage 1.
WIRE_REFINER_DEADLINE_MS = env_num("DT_WIRE_REFINER_DEADLINE_MS", 120.0)
# onnxruntime threads for the refiner: 2 leaves two cores to the cameras (12.6 ms on a Pi 5, 9.7 with 4).
WIRE_REFINER_THREADS = env_num("DT_WIRE_REFINER_THREADS", 2, int)
# How far inside the new field a dart is drawn after the refiner changed it (mm from the wire it crossed).
# The refiner names a field, not a position; half a millimetre drew the dot on the wire.
WIRE_REFINER_MARGIN_MM = env_num("DT_WIRE_REFINER_MARGIN_MM", 3.0)
# Serve mode scores a changed field only at this probability or more; below it stage 1 is served and the
# answer is stamped (`low_p`). On the 2,163 replay throws one change lay below 0.6 and it was wrong; the
# first field one (0.52) came from pictures that did not contain the dart.
WIRE_REFINER_MIN_P = env_num("DT_WIRE_REFINER_MIN_P", 0.6)
# A change from a miss onto the board is scored only at this probability or more. A dart the
# first estimate placed outside the scoring area is moved inside only when the refiner is sure;
# a wrong move gives points for a miss. Other field changes stay on MIN_P.
WIRE_REFINER_MIN_P_ONTO_BOARD = env_num("DT_WIRE_REFINER_MIN_P_ONTO_BOARD", 0.90)
# Shadow only: the distance (mm) the refiner's target field may sit from the bias-shifted
# step-3 point before a field change would be refused. Serving still uses MIN_P alone.
WIRE_REFINER_DIST_MM = env_num("DT_WIRE_REFINER_DIST_MM", 8.0)
# TipNet v2 step 3 (trainer/pipeline/step3_shadow.py, 0.11.32+): CoarseVoteFinder -> PerCamTipNet ->
# WireRefiner (zero TipNet v1, classical geometry fallback only on ~7%).
#   off    = disabled (reverts to legacy TipNet v1 + geometry + WireRefiner)
#   shadow = runs on a low-priority thread after the dart is decided, stamped as arb.step3 (reverts serving)
#   live   = default; serves Stage 3 synchronously as the primary detector with fail-safe fallback to legacy propose.
STEP3 = os.environ.get("DT_STEP3", "")
STEP3_MODEL = os.environ.get("DT_STEP3_MODEL", "").strip()      # empty = data/percam_tipnet.onnx
# Serve-time camera-roll alignment (`model.wire_crops.extract_cam_vert_crops`):
# turns sideways/angled camera crops (|angle from nearest vertical| > deadzone) to nearest vertical
# before PerCamTipNet and WireRefiner, leaving upright and upside-down rigs bit-identical.
CAM_VERT = env_flag("DT_CAM_VERT", default=True)
CAM_VERT_DEADZONE_DEG = env_num("DT_CAM_VERT_DEADZONE_DEG", 20.0)
# Auto-record a detected bounce-out instead of only hinting at the button. Armed by default:
# a bounce is held for batch review rather than committed at once, so a wrong one is removed
# with one tap before it reaches the data. Safe to arm because it lands in BATCH REVIEW — the dart is held, not
# committed, so a wrong one is removed with one tap before it reaches the data. Set DT_AUTO_BOUNCE=0
# to fall back to hint-only if the false-positive rate ever justifies it; `auto_bounce` events in
# the log are there to measure exactly that.
AUTO_BOUNCE = env_flag("DT_AUTO_BOUNCE", default=True)
RECONCILE_EVERY_S = _env_s("DT_RECONCILE_EVERY_S", 1.5)      # how often the "did motion miss a dart?" check may run (cheap: 1 camera)
RECONCILE_QUIET_PX = 40      # board must be STILL to reconcile — same px scale as the monitor's
RECONCILE_MIN_PEAK = 10      # something must have MOVED since we last agreed on the board, or the
                             # "change" is not a dart. A landing dart always produces a transient
                             # (48-99 px on a development board, 6262 on the second one); a slow lighting or
                             # auto-exposure drift produces ~0 frame-to-frame while board_change vs an
                             # older reference creeps past _THROW_THRESH. 10 sits far below the 40
                             # motion TRIGGER, so a dart too quiet to trigger is still reconciled —
                             # it only rejects the case where nothing moved AT ALL.
                             # motion threshold. A hand reaching in must never be read as a dart.
                             # A takeout deferred behind a still-dirty crosshair edit (pipeline.decide's pending_takeout branch)
                             # executes anyway after this many consecutive deferrals — a client that never clears `dirty`
                             # (stuck, buggy, closed mid-drag) must not be able to wedge detection forever. Pathological case
                             # only: the ordinary path clears `dirty` on the very next tick (crosshair.ts nulls the edit
                             # synchronously, before the network round-trip even starts).
_MAX_SAVE_FIRST_DEFERS = env_num("DT_MAX_SAVE_FIRST_DEFERS", 10, int)

# How long a DISPUTED verdict may wait for the settle that re-evaluates it before the decide
# loop stops waiting and asks the board itself (pipeline.takeout.dispute_timeout_frames).
# "Re-evaluate ONLY on the next settle, never a timer" was an UNBOUNDED wait: nothing
# re-checks the board, and `st.disputed` is read by no decision path at all — only reported in
# _game_view. If the settle never comes, the dispute never ends. A dispute at
# 14:46:12 stood until 14:48:26, and the only lines in that window were `near_miss` — motion
# bursts that peaked under the trigger. Worse, the state that PRODUCES rule-4 DISPUTED is a full
# visit, and `visit_full` stays true for as long as the dispute does, so gate.classify's rule 4
# pre-empts rule 5 for every settle in the window: a dart thrown into a hanging dispute could
# only ever re-arm the same dispute, never be scored. Both darts and minutes vanished.
# 60s is chosen against the human loop it is bounding, not against detection: it is far longer
# than the seconds a player takes to actually pull, so a real "walk to the board and pull" never
# trips it, and short enough that a hang costs one visit's patience instead of a game's.
_DISPUTE_MAX_S = _env_s("DT_DISPUTE_MAX_S", 60.0)

_SAVE_FIRST_MAX_S = _env_s("DT_SAVE_FIRST_MAX_S", 4.0)      # how long a takeout may wait for an open crosshair edit to save.
                             # Backs up _MAX_SAVE_FIRST_DEFERS (poll ticks, ~4s at 400ms). Wall-clock
                             # once the rig drives its own loop.
                             # Passive per-throw cross-camera agreement monitor. ON by default since 0.11.82; DT_DRIFT_MONITOR=0 turns it off. Never auto-recalibrates, never shows the player
                             # anything: it writes /status.calibration.agreement and a `drift_observe` decision-log line, on a
                             # background thread off the commit path (pipeline/score.py drift_observe_async).
DRIFT_MONITOR = env_flag("DT_DRIFT_MONITOR", default=True)
DRIFT_WINDOW = env_num("DT_DRIFT_WINDOW", 8, int)       # last N three-camera samples per camera
DRIFT_WARN_MM = env_num("DT_DRIFT_WARN_MM", 8.0)        # a sample this far off the median is a hit
DRIFT_MIN_HITS = env_num("DT_DRIFT_MIN_HITS", 4, int)   # hits within the window that flag a camera
_DRIFT_WARN_DEG = 2.5        # /calibrate/drift: composed-frame delta (live board vs the calibration in
                             # use) above this = a camera moved -> recalibrate. Same threshold the
                             # retrain gate refuses at, so a
                             # rig that looks clean here can't surprise you at training time.
                             # The PULL GUARD (inside trainer.gate.classify now). board_change (the
                             # throw gate) is ABSOLUTE — a pulled dart changes as many pixels as a thrown one — so the empty-board
                             # takeout check only catches a FULL pull. A PARTIAL pull (board not yet empty) reads exactly like a
                             # throw and gets scored as a phantom: a pull was read as a second throw.
                             # The gate checks DIRECTION instead: a throw ADDS content vs the anchor, a pull REMOVES it. It can only
                             # ever turn a phantom throw INTO a takeout (never invent a dart — the opposite failure mode from the
                             # reconcile net above), so unlike the old flag-gated guard it is ALWAYS on (no more DT_PULL_GUARD).
_PULL_RATIO = env_num("DT_PULL_RATIO", 0.7)   # content must drop below this fraction of
                             # the last settled board to count as a REMOVAL. 0.7 = a clear >30% drop, so
                             # frame-to-frame content noise never trips it. Raw content is a per-rig
                             # pixel sum — the RATIO is portable, the absolute never was.

# The visit-full DISPUTE needs something that really moved (gate rule 4). A small change with the
# darts' content in place is the player walking up after dart 3: 13 of 13
# prompts were ONE camera, inc 69-85, content -2..-6 %, and a real pull (inc 400-2400, content
# -> 0) followed 2-10 s later every time. Below BOTH floors the settle is ignored and the real
# pull is a takeout when it comes. inc is a per-rig pixel count like _THROW_THRESH; the content
# fraction is portable. Set DT_DISPUTE_MIN_INC=0 to ask on every visit-full motion again.
_DISPUTE_MIN_INC = env_num("DT_DISPUTE_MIN_INC", 120)
_DISPUTE_MIN_CONTENT_FRAC = env_num("DT_DISPUTE_MIN_CONTENT_FRAC", 0.10)


# How a camera picture is STORED: "picture" = the rig's median, lossless
# (every rig before this); "jpeg3" = the camera's own three JPEGs, written as they came — no encode on
# the Pi — wherever a camera delivers original JPEGs (it falls back to the picture per camera).
# DEFAULT since 0.11.15 (opt-in on a development board since 0.11.8): every rig stores
# what its cameras sent, which skips the Pi's PNG encode (17.6 % of its CPU) and
# keeps the frames the burst-aggregation research needs. DT_FRAME_STORE=picture opts out; an unknown
# value is the picture. A rig whose JPEG decoder fails the canary at start stores the picture
# (resolve_frame_store): its bursts would fail their fingerprint at every training build.
def frame_store_from_env() -> str:
    v = (os.environ.get("DT_FRAME_STORE", "") or "jpeg3").strip().lower()
    return v if v in ("picture", "jpeg3") else "picture"


def resolve_frame_store(setting: str, decoder_ok: bool) -> str:
    """What this rig stores, given the setting and the decoder canary's verdict at start: camera JPEGs
    only where this machine decodes them as recorded. Fail closed toward the old form."""
    return "jpeg3" if setting == "jpeg3" and decoder_ok else "picture"


FRAME_STORE = frame_store_from_env()


# The moved-camera check (0.11.45,
# per round, per camera, the empty-board reference against its calibration's rings (model.ring_fit).
# Measured offline on 9,415 rounds of three rigs: 0 false alarms, 7 of 10 real moves, 1 round delay
# (Every value below is that test's; per-rig
# overrides in /etc/ocd-core/config.env.
CAMFIT_ON = env_flag("DT_CAMFIT", default=True)       # off = no check, no stamp beyond "off"
CAMFIT_ABS = env_num("DT_CAMFIT_ABS", 0.40)           # a frame FAILS below this ring score ...
CAMFIT_REL = env_num("DT_CAMFIT_REL", 0.20)           # ... or this far under its calibration's baseline
CAMFIT_BASE_N = env_num("DT_CAMFIT_BASE_N", 3, int)   # baseline = median of the first N judged frames
CAMFIT_PERSIST = env_num("DT_CAMFIT_PERSIST", 2, int)  # consecutive judged fails that raise the alarm
CAMFIT_DARK = env_num("DT_CAMFIT_DARK", 30.0)         # board disc mean gray below this = not judged
# "keeps moving": >= N single-camera steps >= STEP_MM on one physical camera within DAYS; a step
# while another camera moved >= BUMP_MM at the same reference is a board/rig bump, not a mount.
CAMFIT_STEP_MM = env_num("DT_CAMFIT_STEP_MM", 5.0)
CAMFIT_BUMP_MM = env_num("DT_CAMFIT_BUMP_MM", 3.0)
CAMFIT_KEEPS_N = env_num("DT_CAMFIT_KEEPS_N", 3, int)
CAMFIT_KEEPS_DAYS = env_num("DT_CAMFIT_KEEPS_DAYS", 14.0)
CAMFIT_SAVE_S = _env_s("DT_CAMFIT_SAVE_S", 300.0)    # the previous reference goes to the data dir at most this often
# The severe line, "scoring uses 2 cameras". A moved camera is SEVERE after
# N darts in a row that Step 3 served without it, or at once when its last judged ring score is under the
# floor. Every unmoved camera and every mild move scored
# >= 0.43 (6.6 mm: 0.44); every collapsed one <= 0.23 (45 mm: 0.03-0.16).
CAMFIT_SEVERE_DARTS = env_num("DT_CAMFIT_SEVERE_DARTS", 3, int)
CAMFIT_FLOOR = env_num("DT_CAMFIT_FLOOR", 0.30)

# State-based dart acceptance lives in the
# pure watcher trainer/state_watch.py. DT_ACCEPT_MODE: "motion" (default, today's FSM path),
# "state_shadow" (the watcher runs beside it and only logs), "state" (the watcher decides — NOT BUILT
# yet: it runs as "state_shadow" until it is). Anything else reads as "motion" — the
# board must never lose its acceptance path to a typo.
ACCEPT_MODE = (os.environ.get("DT_ACCEPT_MODE", "") or "motion").strip().lower()
if ACCEPT_MODE not in ("motion", "state_shadow", "state"):
    ACCEPT_MODE = "motion"
if ACCEPT_MODE == "state":
    ACCEPT_MODE = "state_shadow"
STATE_STILL_PX = env_num("DT_STATE_STILL_PX", 12, int)      # frame-to-frame change below = still
STATE_STILL_S = _env_s("DT_STATE_STILL_S", 0.25)            # still + lights quiet this long → first look
STATE_RECHECK_S = _env_s("DT_STATE_RECHECK_S", 1.0)         # look again this often while still
STATE_CUT_MIN_S = _env_s("DT_STATE_CUT_MIN_S", 0.12)        # still this long when the lights light = look at the pre-light frames (margin + 2 frames at 30 fps)
STATE_CUT_MARGIN_S = _env_s("DT_STATE_CUT_MARGIN_S", 0.05)  # on a lights cut, only frames this much older than the cut (the cut is seen within a frame)
STATE_LOOK_PX = env_num("DT_STATE_LOOK_PX", _THROW_THRESH, int)   # settled change above = something new
STATE_MIN_SHAPE_CAMS = env_num("DT_STATE_MIN_SHAPE_CAMS", 2, int)  # cameras that must see a dart line
# A camera "sees a dart line" when the largest blob of the new content fits a line above this
# confidence (calibration.dart_line.line_confidence) — model.geometry_tip.MIN_LINE_CONF, the floor
# the live geometry uses before it trusts a camera's line.
STATE_SHAPE_CONF = env_num("DT_STATE_SHAPE_CONF", 0.1, float)
# Which shape check gates a shadow look:
# "current" = state_shadow.shape_per_cam (huber + huber_shaft on the plain difference); "guided" =
# shape_per_cam_guided (the live GUIDED_FITTERS, plus the shift-tolerant difference where the plain
# one leaves too few cameras). Both are computed and logged on every look either way, so the field
# counts guided's recoveries and its new phantoms before it gates. Anything else reads "current".
STATE_SHAPE = (os.environ.get("DT_STATE_SHAPE", "") or "current").strip().lower()
if STATE_SHAPE not in ("current", "guided"):
    STATE_SHAPE = "current"
