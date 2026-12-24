"""Opt-in rig-local A/B over the motion SAMPLING CADENCE (off unless DT_SAMPLING_AB=1).

Arm `a` = the shipped gate (`motion_sample_period == motion_period`, which ALIASES against 30fps
arrivals to 15 Hz effective and drops half of every camera's frames).
Arm `b` = every delivered frame (`motion_sample_period == 0.0`), ~+8.8% of one core, rig-measured.

WHAT IT MEASURES, AND NOTHING ELSE
----------------------------------
**Did the player have to press "+ add dart" or "Detect now"** — `review_add` / `detect_forced` per
committed dart. This change cannot affect scoring accuracy (it changes WHEN the board looks, not
where it thinks the dart is), so accuracy is not an endpoint here and a difference in it would be
noise. Pooled post-fix baseline is 1 rescue in 126 darts (0.79%), so this needs THOUSANDS of darts
per arm — it is built to run for months when enabled, not to conclude quickly.

WHY THE ARM SWAPS AT A GAME BOUNDARY
------------------------------------
When the sampling period changes, the next motion reading diffs against a frame captured at the OLD
interval — one transitional sample belonging to neither arm. At a game boundary that lands on an
idle board. Mid-visit it could land on a dart, and a visit is the exact unit the failure mode lives
in (a dart landing beside its neighbour).

WHY PERMUTED AND NOT ALTERNATING
--------------------------------
Strict alternation ties the arm to slot position, which invites confounds and voids
the permutation verdict (exact only if arm labels are exchangeable). Blocks are paired; each pair
holds one block of each arm, and a seeded hash picks the order inside the pair. So the window is
balanced at every pair boundary without the arm being predictable from the block index.

It is ORTHOGONAL to a model fieldab: this randomises independently, so the two form a factorial
design and neither confounds the other. It never needs to wait for the model pipeline.
"""
import hashlib
import json
import os
from pathlib import Path

_STATE = "sampling_ab.json"
# SD-durable evidence for an opt-in multi-week window. The full decision log lives on /dev/shm
# (upload buffer) and dies on reboot; these few event types are the only ones needed to compare
# arms, so they get a durable dual-write next to sampling_ab.json when enabled.
_EVIDENCE_DIR = "sampling_ab"
_EVIDENCE_FILE = "events.jsonl"
# Event types kept in the durable sampling_ab evidence log. Anything else stays in the ramdisk log.
EVIDENCE_TYPES = frozenset({"sampling_ab_arm", "commit", "review_add", "detect_forced"})


def _pair_order(seed: str, pair_index: int) -> tuple:
    """Deterministic, seed-dependent order of the two arms inside one pair of blocks."""
    h = hashlib.sha256(("%s|%d" % (seed, pair_index)).encode()).digest()
    return ("a", "b") if (h[0] & 1) == 0 else ("b", "a")


def arm_for_block(seed: str, block: int) -> str:
    """Which arm block `block` belongs to. Balanced within every consecutive PAIR of blocks."""
    return _pair_order(seed, block // 2)[block % 2]


class SamplingAB:
    """Assigns the motion sample cadence per block of games and applies it to the monitor.

    Off by default (`enabled=False`; opt-in via `DT_SAMPLING_AB=1`). When enabled, the active arm
    is stamped into the decision log so offline analysis can split on it later.

    Evidence durability: when enabled, `sampling_ab/events.jsonl` on out_dir (SD) dual-writes the
    few event types needed for comparison so a reboot does not wipe an opt-in window.
    """

    def __init__(self, out_dir: str, games_per_block: int = 10, monitor=None,
                 enabled: bool = False, seed: str | None = None):
        self.out_dir = out_dir
        self.path = os.path.join(out_dir, _STATE)
        self.evidence_path = os.path.join(out_dir, _EVIDENCE_DIR, _EVIDENCE_FILE)
        self.games_per_block = max(1, int(games_per_block))
        self.monitor = monitor
        self.enabled = bool(enabled)
        self._state = self._load()
        # The seed pins the permutation for this rig's whole window. It is persisted on first use
        # so a restart cannot re-draw it and silently re-balance the arms mid-window.
        if seed and not self._state.get("seed"):
            self._state["seed"] = seed
        self._state.setdefault("seed", os.path.basename(os.path.abspath(out_dir)) or "rig")
        self._state.setdefault("games", 0)

    def _load(self) -> dict:
        """The persisted window, or {} for a fresh one. Missing is normal; CORRUPT is not — it
        silently restarts a months-long window — so it says so."""
        try:
            with open(self.path) as fh:
                return json.load(fh)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:
            print("[sampling_ab] state %s unreadable (%s) — starting a new window"
                  % (self.path, e), flush=True)
            return {}

    def _save(self):
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump(self._state, fh)
            os.replace(tmp, self.path)
        except (OSError, TypeError, ValueError) as e:
            # a window that outlives debs must never take the board down — but say once that it
            # is not persisting, or a read-only/full SD loses the whole window silently
            if not getattr(self, "_save_warned", False):
                self._save_warned = True
                print("[sampling_ab] could not save %s (%s) — the window lives in memory only "
                      "until the next restart; further failures are not repeated"
                      % (self.path, e), flush=True)

    def append_evidence(self, record: dict) -> None:
        """Best-effort dual-write of one verdict-relevant event to the durable SD log."""
        if not self.enabled:
            return
        if (record or {}).get("type") not in EVIDENCE_TYPES:
            return
        try:
            os.makedirs(os.path.dirname(self.evidence_path), exist_ok=True)
            with open(self.evidence_path, "a") as fh:
                # sort_keys so harvest() dedup matches dual-write form
                fh.write(json.dumps(record, default=str, sort_keys=True) + "\n")
        except (OSError, TypeError, ValueError) as e:
            # never takes the board down — but a read-only/full SD would otherwise lose the
            # durable verdict evidence without a word; say it once per process
            if not getattr(self, "_evidence_warned", False):
                self._evidence_warned = True
                print("[sampling_ab] could not append evidence to %s (%s) — the durable window "
                      "is not growing; further failures are not repeated"
                      % (self.evidence_path, e), flush=True)

    def harvest(self, *roots: str) -> int:
        """Import evidence lines from ramdisk/forensics logs into the durable file.

        Dedup by exact serialised line so re-harvesting the same session is a no-op. Returns
        how many NEW lines were appended. Safe to call on every startup.
        """
        if not self.enabled:
            return 0
        seen: set[str] = set()
        try:
            if os.path.exists(self.evidence_path):
                with open(self.evidence_path) as fh:
                    for line in fh:
                        line = line.strip()
                        if line:
                            seen.add(line)
        except (OSError, ValueError) as e:
            # dedup needs the existing lines: harvesting blind would re-append every one of them
            # and double-count the window, so refuse this harvest instead
            print("[sampling_ab] could not read %s for dedup (%s) — skipping harvest"
                  % (self.evidence_path, e), flush=True)
            return 0

        added = 0
        paths = []
        for root in roots:
            if not root:
                continue
            p = Path(root)
            if p.is_file() and p.suffix == ".jsonl":
                paths.append(p)
                continue
            if not p.is_dir():
                continue
            paths.extend(sorted(p.glob("events-*.jsonl")))
            paths.extend(sorted(p.glob("**/events-*.jsonl")))
        # de-dupe path list while preserving order
        seen_paths = set()
        unique_paths = []
        for p in paths:
            rp = str(p.resolve()) if p.exists() else str(p)
            if rp in seen_paths:
                continue
            seen_paths.add(rp)
            unique_paths.append(p)

        new_lines = []
        for path in unique_paths:
            try:
                with open(path) as fh:
                    for line in fh:
                        line = line.strip()
                        if not line or line in seen:
                            continue
                        try:
                            rec = json.loads(line)
                        except ValueError:
                            continue
                        if rec.get("type") not in EVIDENCE_TYPES:
                            continue
                        # re-serialize for a stable durable form (source line may differ in key order)
                        out = json.dumps(rec, default=str, sort_keys=True)
                        if out in seen:
                            continue
                        seen.add(out)
                        seen.add(line)
                        new_lines.append(out)
            except OSError:
                continue

        if not new_lines:
            return 0
        try:
            os.makedirs(os.path.dirname(self.evidence_path), exist_ok=True)
            with open(self.evidence_path, "a") as fh:
                for out in new_lines:
                    fh.write(out + "\n")
            added = len(new_lines)
        except Exception:
            return 0
        return added

    def on_game_start(self) -> dict | None:
        """Call at game_new. Returns what was applied (for the decision log), or None when off."""
        if not self.enabled:
            return None
        block = self._state["games"] // self.games_per_block
        arm = arm_for_block(self._state["seed"], block)
        self._state["games"] += 1
        self._save()

        sample_hz = 0.0 if arm == "b" else None      # None => the shipped gate
        if self.monitor is not None:
            period = getattr(self.monitor, "motion_period", 1.0 / 20.0)
            self.monitor.motion_sample_period = 0.0 if arm == "b" else period
        return {"arm": arm, "block": block, "sample_hz": sample_hz,
                "games_per_block": self.games_per_block, "seed": self._state["seed"]}
