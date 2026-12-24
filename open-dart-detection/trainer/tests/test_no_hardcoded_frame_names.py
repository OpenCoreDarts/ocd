"""No file but trainer/frames_io.py names a stored throw/reference picture. A hardcoded "cam%d.webp" reads nothing from a throw stored as the camera's JPEGs — silently:
cv2.imread returns None and the tool skips the throw."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# cam<N>.<ext> built from a format string or f-string (incl. interpolated ext), a literal cam0.webp|png, or a burst name
PATTERN = re.compile(
    r"""cam%[ds]\.(?:webp|png|%[ds])|cam\{[^}]*\}\.(?:webp|png|\{[^}]*\})|cam[0-2]\.(?:webp|png)|\.burst\."""
)

# Files that read OTHER layouts — never a rig's throw folders — with the reason. Adding a file here
# is a claim that it can never be pointed at session-*/round-*/throw-*.
ALLOWED = {
    "trainer/frames_io.py": "the reader itself",
    "model/report.py": "the certified colour set (data/certified/…/empty-board), git-tracked webp",
    "calibration/tip_extract.py": "the certified set and anchor captures",
    "calibration/io_util.py": "the certified set",
    "calibration/multiview_calibration.py": "calibration capture sets (set_0000/cam0.png), a docstring",
    "model/throw_iter.py": "a comment describing the layout",
    "trainer/central_client.py": "the upload's multipart FIELD names (central's contract: camN.burst.<k>); "
                                 "the files themselves come from frames_io.cam_files",
    "trainer/throw_store.py": "a docstring (flight frames are not throw pictures)",
}
# The bench layout lives only in the development tree. Name it only when that file is present,
# so a tree without the bench does not carry a dead exception.
_BENCH = Path("scripts") / "bench" / "twoline_lines.py"
if (ROOT / _BENCH).is_file():
    ALLOWED[_BENCH.as_posix()] = "its own bench layout frames/<capture_id>.camN.webp"
SKIP_DIRS = {"tests", "archive", "research", "node_modules", "__pycache__", "data", "docs", "design"}


def _hits():
    out = {}
    for p in ROOT.rglob("*.py"):
        rel = p.relative_to(ROOT).as_posix()
        if SKIP_DIRS & set(p.relative_to(ROOT).parts):
            continue
        n = len(PATTERN.findall(p.read_text(errors="replace")))
        if n:
            out[rel] = n
    return out


def test_only_the_reader_and_named_exceptions_name_a_stored_picture():
    hits = _hits()
    new = sorted(set(hits) - set(ALLOWED))
    assert not new, ("a stored picture is named outside trainer/frames_io.py — read it with "
                     "frames_io.read_cam / has_cam / cam_files instead: %s" % new)


def test_the_exception_list_holds_no_dead_entries():
    hits = _hits()
    dead = sorted(set(ALLOWED) - set(hits) - {"trainer/frames_io.py"})
    assert not dead, "these no longer name a stored picture — drop them from ALLOWED: %s" % dead
