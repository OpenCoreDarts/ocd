"""An online bull-off froze a one-dart visit on both
boards; the match was ended and a plain 501 followed through resume_board, which did
not re-freeze the cap — each board's first visit closed on a single dart until the
first pull. start_game and the bull-off handover freeze it; this path must too."""
import numpy as np

from trainer.games.registry import make_game
from trainer.server import create_app


def test_resume_board_freezes_the_visit_cap_of_the_game_it_installs(tmp_path):
    frames = {c: np.zeros((720, 1280, 3), np.uint8) for c in (0, 1, 2)}
    app = create_app(str(tmp_path), capture_fn=lambda: frames, ts_fn=lambda: "1", batch_review=True)
    pipe = app.state.pipe
    pipe.st.visit_cap = 1                      # what the online bull phase leaves behind
    pipe.resume_board(make_game("match501", {"players": ["a", "b"], "legs": 1}), "online-m1")
    assert pipe.st.visit_cap == 3
    assert pipe.frozen_visit_cap() == 3
