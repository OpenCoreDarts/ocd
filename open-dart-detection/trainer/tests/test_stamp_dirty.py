# trainer/tests/test_stamp_dirty.py
import time
from typing import Any
from trainer.routes.detect import stamp_dirty

class _St:
    client_contact_ts: Any = None
    crosshair_dirty_ts: Any = None
    crosshair_dirty_by = None

def test_stamp_dirty_sets_and_clears():
    st = _St()
    t0 = time.time()
    stamp_dirty(st, True)
    assert st.client_contact_ts >= t0 and st.crosshair_dirty_ts >= t0
    stamp_dirty(st, False)
    assert st.crosshair_dirty_ts is None and st.client_contact_ts >= t0

def test_ctx_exposes_stamp_dirty(tmp_path):
    from trainer.tests.test_batch_review import _cl
    cl = _cl(tmp_path, True)
    ctx = cl.app.state.ctx
    ctx.stamp_dirty(True)
    assert ctx.st.crosshair_dirty_ts is not None


def test_only_the_page_that_set_the_hold_releases_it():
    st = _St()
    stamp_dirty(st, True, "tablet")
    stamp_dirty(st, False)                     # any other open board page, polling quietly
    stamp_dirty(st, False, "laptop")
    assert st.crosshair_dirty_ts is not None
    stamp_dirty(st, False, "tablet")
    assert st.crosshair_dirty_ts is None


def test_a_page_without_an_id_still_releases_its_own_hold():
    """A page loaded before the update says no id, on the edit and after it."""
    st = _St()
    stamp_dirty(st, True)
    stamp_dirty(st, False)
    assert st.crosshair_dirty_ts is None


def test_a_board_page_does_not_release_the_relayed_page_s_hold(tmp_path):
    from trainer.tests.test_batch_review import _cl
    cl = _cl(tmp_path, True)
    ctx = cl.app.state.ctx
    ctx.stamp_dirty(True)                      # the relayed page, correcting a dart
    cl.get("/poll")
    assert ctx.st.crosshair_dirty_ts is not None
    ctx.stamp_dirty(False)
    assert ctx.st.crosshair_dirty_ts is None
