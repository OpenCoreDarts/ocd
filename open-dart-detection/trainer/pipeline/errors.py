"""The pipeline's one refusal type. Domain code raises PipelineConflict(status, detail); the
app layer (trainer.server) translates it into the HTTP response a route would have sent —
same status code, same {"detail": ...} body — so the pipeline imports no web framework and a
non-HTTP caller (the tournament runner, the decision worker, a plugin) gets a plain exception."""
from __future__ import annotations


# commit() raises PipelineConflict(409, GAME_REFUSED) when the game will not count the dart.
# The dart is kept as a removed record (reason "refused"); a card flush catches this one
# refusal and does not count it. Any other conflict stays an error.
GAME_REFUSED = "the game did not count that dart"


class PipelineConflict(Exception):
    """The game/board state refuses this request. `status` is the HTTP status the app layer
    answers with; `detail` is the user-facing refusal string (tests assert both)."""

    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status = int(status)
        self.detail = detail
