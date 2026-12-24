"""The throw/visit pipeline: one module per stage, and the Pipeline that wires them
(trainer/pipeline/core.py).

  core        Pipeline — binds the stages to the session, owns the scoring lock
  decide      the decision loop (one tick of /poll / the DecisionWorker)
  score       commit a dart, highscores, the training record
  hold        batch review: hold / preview / commit the held visit
  takeout     takeouts, the pull-confirmation wait, the dispute timeout probe
  visit       visit lifecycle (begin / reset in place)
  anchor      the empty-board judge and the visit reference
  bulloff     bull-off handover, decider, the visit flush to central
  events      the event bus publishers and the /status envelope
  geom_shadow / geom_arbiter   the geometry shadow worker and the arbitration A/B

This file deliberately imports nothing: importing one stage (`trainer.pipeline.anchor`)
must not load core.py and, through it, every other stage. `Pipeline` is resolved lazily
so `from trainer.pipeline import Pipeline` keeps working."""
from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from trainer.pipeline.core import Pipeline

__all__ = ["Pipeline"]


def __getattr__(name: str):
    if name == "Pipeline":
        from trainer.pipeline.core import Pipeline
        return Pipeline
    raise AttributeError("module %r has no attribute %r" % (__name__, name))
