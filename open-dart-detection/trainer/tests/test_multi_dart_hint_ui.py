"""The two-darts hint in the status line: plain words, in the warning slot, after
the warnings that stop scoring or saving and before everything that can wait for the pull. What
raises it and what ends it: trainer/tests/test_multi_dart.py."""
import os


def test_ui_says_it_in_the_warning_slot_in_plain_words():
    here = os.path.dirname(os.path.abspath(__file__))
    ts = open(os.path.join(here, "..", "ui", "src", "app", "render.ts")).read()
    lib = open(os.path.join(here, "..", "ui", "src", "lib", "multi_dart_notice.ts")).read()
    text = "Two darts may have landed together. Check this visit: one may be missing."
    assert text in lib
    assert "—" not in text and "–" not in text
    assert "multiDartNotice(v)" in ts
    # the order is the one inside statusWarning() (batch A also reads the notice earlier, to rank it)
    ts = ts[ts.index("function statusWarning("):]
    at = ts.index("multiDartNotice(v)")
    for earlier in ("v.central_rejected", "v.stats_unsaved", "!v.has_model"):
        assert at > ts.index(earlier), "a warning that stops scoring or saving comes first: " + earlier
    for later in ("cameraNotice(cal.camera_fit", "v.free_gb<2", "v.outbox_pending>50", "v.central_unconnected"):
        assert at < ts.index(later), "it is about the darts in the board now: before " + later
    html = open(os.path.join(here, "..", "static", "index.html")).read()
    assert "Two darts may have landed together" in html, "the BUILT UI must carry it (npm run build)"
