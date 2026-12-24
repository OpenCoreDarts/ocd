"""Re-export the live-server stand-ins, plus the design-only model stub.

StubMonitor/_blank_frames come from trainer.tests.conftest — do not move them out.
"""
from trainer.tests.conftest import StubMonitor, _blank_frames
from trainer.throw_source import Proposal


class StubModelSource:
    """Paint-fidelity model regime for the design harness.

    Real boards download a model within ~15 min of first boot, so `has_model: True`
    is what a board actually shows — without this the harness could NEVER paint the
    Detect button or the model-regime copy ("throw → Detect → Save"), which is how
    the gap shipped unnoticed (found side-by-side with a real trainer).

    `source = "model"` is the whole /status contract (pipeline.events: has_model =
    throw_source.source == "model"). propose() returns a real T20 contact so the
    Detect button DOES something during design iteration instead of painting dead.
    No ONNX involved — never use outside design/.
    """

    source = "model"

    def propose(self, frames: dict, prev_frames: dict | None = None) -> Proposal:
        from design.scenarios import mm      # deferred: scenarios is the mm() owner
        return Proposal(contact_mm=mm("T20"), source="model", confidence=0.9)


__all__ = ["StubMonitor", "StubModelSource", "_blank_frames"]
