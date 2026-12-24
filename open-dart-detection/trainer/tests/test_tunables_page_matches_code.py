"""docs/tunables.html (published on ocdarts.com/trainer/) states each DT_* setting and its default.
A hand-written "reviewed for v0.9.59" label went stale while the content stayed right, so the page carries no version and THIS test keeps it honest instead: every listed name
exists in the code, and every plain-number default equals the code's literal default."""
import re
from pathlib import Path

ODD = Path(__file__).resolve().parents[2]
PAGE = ODD / "docs" / "tunables.html"
# The board tree only. Sidecars that are not in the public repo are checked
# from the maintainers' suite (test_private_export_needles.py), which is not exported.
CODE_DIRS = [ODD / "trainer"]


def _code() -> str:
    out = []
    for d in CODE_DIRS:
        if not d.is_dir():
            continue
        for p in d.rglob("*.py"):
            if "tests" not in p.parts:
                out.append(p.read_text(encoding="utf-8", errors="replace"))
    return "\n".join(out)


def _rows():
    s = PAGE.read_text(encoding="utf-8")
    for r in re.findall(r'<article class="ref-row".*?</article>', s, re.S):
        name = re.search(r"<code>(DT_[A-Z0-9_]+)</code>", r)
        val = re.search(r'<span class="value">(.*?)</span>', r)
        if name:
            yield name.group(1), (val.group(1).strip() if val else "")


def test_every_listed_setting_exists_and_plain_defaults_match():
    code = _code()
    missing, wrong = [], []
    for name, val in _rows():
        if '"%s"' % name not in code and "'%s'" % name not in code:
            missing.append(name)
            continue
        m = re.fullmatch(r"(-?\d+(?:\.\d+)?)(?: s)?", val)
        if not m:
            continue                                   # derived ("flash + 0.3") or a word: name only
        lit = re.search(r"""["']%s["']\s*,\s*(-?\d+(?:\.\d+)?)""" % name, code)
        if lit and float(lit.group(1)) != float(m.group(1)):
            wrong.append("%s page=%s code=%s" % (name, m.group(1), lit.group(1)))
    assert not missing, "on the page but not in the code: %s" % missing
    assert not wrong, "page default differs from the code: %s" % wrong


def test_every_setting_named_anywhere_on_the_page_exists():
    """Every DT_ name on the cards exists in the trainer."""
    code = _code()
    names = set(re.findall(r"\b(DT_[A-Z][A-Z0-9_]+)\b", PAGE.read_text(encoding="utf-8")))
    missing = sorted(n for n in names if '"%s"' % n not in code and "'%s'" % n not in code)
    assert not missing, "named on the page but not in the code: %s" % missing


def test_the_page_names_no_version_it_was_reviewed_for():
    s = PAGE.read_text(encoding="utf-8")
    assert "checks this page against the trainer's code" in s.replace("\n  ", " ")
    assert not re.search(r"operator guide · v\d", s), "a version label goes stale"
