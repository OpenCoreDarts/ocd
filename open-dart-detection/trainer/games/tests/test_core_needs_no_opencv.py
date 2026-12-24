"""games/tests runs in CI's core job, which has no OpenCV on purpose (trainer/games must work
without it). A test here that imports the pipeline passes on a workstation with OpenCV and fails only
in CI — a game test that imported the pipeline once did. Pipeline checks belong in trainer/tests."""
import pathlib
import re

HERE = pathlib.Path(__file__).parent
NEEDS_OPENCV = re.compile(r"^\s*(from|import)\s+(trainer\.(pipeline|throw_store|server|routes|capture)|cv2)\b", re.M)


def test_no_test_here_imports_the_pipeline_or_opencv():
    bad = [p.name for p in sorted(HERE.glob("test_*.py")) if NEEDS_OPENCV.search(p.read_text())]
    assert not bad, "move these to trainer/tests (CI's core job has no OpenCV): %s" % bad
