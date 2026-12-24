"""The dart a caller hands to commit() (pipeline.score). Its own leaf module so the decide
loop can build one without importing the scoring stage (score imports decide)."""
from __future__ import annotations

import dataclasses
from typing import Any


@dataclasses.dataclass(frozen=True)
class Dart:
    """What the CALLER knows about one dart it commits — the batch flush, the decide tick,
    /throw, /detect. commit() adds what only it can know (visit slot, label, pre-apply target,
    throw context, run id) and builds the DartFacts every record is written from."""
    confirmed: dict | None              # the final point (None: bounce / no position)
    proposed: dict | None               # what the model said
    source: str
    late_add: bool = False
    confidence: Any = None
    bounce: bool = False
    model_version: str | None = None    # the model that proposed it (a held dart keeps its own)
    visit_uncertain: bool = False
    miss_mass: Any = None
    no_position: bool = False
    shown_miss: bool = False            # the board showed it as a no-position MISS (score.is_corrected)
    arb: dict | None = None
    label_only: bool = False            # tapped beyond the model's extent: the segment is gold, the position is not
    # "pre_settle" when the MODEL's proposal was a speculative one, computed on frames from just
    # before the dart came to rest and kept (the stored picture is from after). About the model's
    # point only: where the geometry stage decided (arb.estimator == "geom") the label came from the
    # settled frames anyway. None = computed on the settled frames.
    proposal_frames: str | None = None
    # The record index (capture tNN / dart_index) this dart already has on central: set on a dart
    # brought back by ↩ Revert pull, so its re-commit relabels ITS capture, not a neighbour's.
    record_index: int | None = None
    # trainer/multi_dart.py's verdict when this detection very likely holds more than one new dart:
    # {"arm", "inc", "drift", "ratio", ...}. commit() stamps the throw context `multi_dart_suspect`
    # so training leaves the throw out; a correction or an added dart does not remove it.
    multi_dart: dict | None = None
    # The first dart recorded after a resume from a pause that re-read the board around standing
    # darts (trainer/pipeline/pause.py): its stored picture-before is the dart before the pause, so
    # the board between the two may have moved (the ring straightened). commit() stamps the throw
    # context `after_pause`; training leaves the throw out (model/data._skip_label).
    after_pause: bool = False
