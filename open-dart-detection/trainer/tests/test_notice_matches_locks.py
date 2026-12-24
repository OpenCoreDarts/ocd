"""NOTICE names every locked Python distribution and every web-UI licence type.

The notice is NOTICE at the repository root. A development checkout that has
not placed that file yet still holds the same text beside the package. The
lock and the web UI package-lock stay under open-dart-detection/.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ODD = Path(__file__).resolve().parents[2]


def _notice_path() -> Path:
    root = ODD.parent / "NOTICE"
    if root.is_file():
        return root
    extras = sorted(
        p for p in ODD.iterdir()
        if p.is_file() and p.name.startswith("NOTICE.") and p.suffix != ".md"
    )
    if len(extras) == 1:
        return extras[0]
    raise AssertionError("neither ../NOTICE nor the checkout notice is a file")


def _notice() -> str:
    return _notice_path().read_text(encoding="utf-8")


def _lock_versions() -> dict[str, str]:
    lock = json.loads((ODD / "packaging/pydeps/trainer.lock.json").read_text(encoding="utf-8"))
    versions: dict[str, set[str]] = {}
    for target in lock["targets"].values():
        for entry in target["files"]:
            versions.setdefault(entry["name"], set()).add(entry["version"])
        ort = target.get("onnxruntime")
        if ort:
            versions.setdefault(ort["name"], set()).add(ort["version"])
    out = {}
    for name, found in versions.items():
        assert len(found) == 1, "%s has more than one locked version: %s" % (name, sorted(found))
        out[name] = next(iter(found))
    assert "onnxruntime" in out, "the lock has no onnxruntime entry"
    return out


def _web_section(text: str) -> str:
    start = text.index("Web UI Dependencies")
    end = text.index("Android Companion App")
    return text[start:end]


def _package_lock_licences() -> set[str]:
    data = json.loads((ODD / "trainer/ui/package-lock.json").read_text(encoding="utf-8"))
    licences = set()
    for meta in data["packages"].values():
        lic = meta.get("license")
        if lic:
            licences.add(lic)
    return licences


def test_notice_names_every_locked_distribution_at_the_locked_version():
    text = _notice()
    missing = []
    wrong = []
    for name, version in sorted(_lock_versions().items()):
        line = None
        for raw in text.splitlines():
            if re.search(r"(?i)(?:^|[\s\-])%s(?:\s|\(|$)" % re.escape(name), raw):
                line = raw
                break
        if line is None:
            missing.append(name)
            continue
        quoted = re.findall(r"\(([0-9][^)]*)\)", line)
        if version not in quoted:
            wrong.append("%s: notice %r, lock %s" % (name, line.strip(), version))
        elif any(q != version for q in quoted):
            wrong.append("%s: notice quotes %s, lock %s" % (name, quoted, version))
    assert not missing, "NOTICE does not name locked distributions: %s" % missing
    assert not wrong, "NOTICE version differs from the lock: %s" % wrong


def test_notice_names_uvloop_as_mit_or_apache():
    text = _notice()
    line = None
    for raw in text.splitlines():
        if re.search(r"(?i)(?:^|[\s\-])uvloop(?:\s|\(|$)", raw):
            line = raw
            break
    assert line is not None, "NOTICE does not name uvloop"
    assert "MIT OR Apache-2.0" in line, "uvloop licence in NOTICE: %r" % line.strip()


def test_notice_web_section_names_every_package_lock_licence_type():
    section = _web_section(_notice())
    missing = [lic for lic in sorted(_package_lock_licences()) if lic not in section]
    assert not missing, "web section of NOTICE is missing licence types: %s" % missing


def test_notice_names_the_shipped_ui_licence_texts():
    section = _web_section(_notice())
    assert "Tailwind CSS" in section
    assert "modulepreload" in section
    assert "Vite" in section
    lock = json.loads((ODD / "trainer/ui/package-lock.json").read_text(encoding="utf-8"))
    packages = lock["packages"]
    assert packages["node_modules/tailwindcss"]["version"] in section
    vite_ver = packages["node_modules/vite"]["version"]
    assert vite_ver in section
    for name in ("tailwindcss-MIT.txt", "vite-MIT.txt"):
        path = ODD / "packaging/ocd-core/licenses" / name
        text = path.read_text(encoding="utf-8")
        assert "MIT License" in text
        assert "/opt/ocd-core/licenses/%s" % name in section
    for name in ("OFL-Bungee.txt", "OFL-AtkinsonHyperlegible.txt"):
        path = ODD / "packaging/ocd-core/licenses" / name
        text = path.read_text(encoding="utf-8")
        assert "SIL OPEN FONT LICENSE" in text
        assert "/opt/ocd-core/licenses/%s" % name in section
    assert "Bungee" in section and "Atkinson Hyperlegible" in section
