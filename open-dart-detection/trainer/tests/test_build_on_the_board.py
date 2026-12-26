"""The public build guide: one prompt and the same scripts on the page and in the doc.

The listener scripts are the ones a hobbyist copies. This runs them against a live
board and a dart committed through POST /throw, and checks they print that dart.
"""
from __future__ import annotations

import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from calibration.board_geometry import score_parts

OCD = Path(__file__).resolve().parents[2]
DOC = OCD / "docs" / "BUILD_ON_THE_BOARD.md"

_DART = re.compile(
    r"^score=T20 segment=20 ring=triple "
    r"x_mm=(?!None\b)(?!null\b)(?!undefined\b)(?!absent\b)\S+ "
    r"y_mm=(?!None\b)(?!null\b)(?!undefined\b)(?!absent\b)\S+ "
    r"visit_total=60 visit_band=absent$"
)

# element id on the page, and the first line of the matching fenced block in the doc.
_PAIRS = (
    ("listen-py", "import json, sys, urllib.request"),
    ("listen-js", "function points(score) {"),
    ("sse-frame", "id: EPOCH-N"),
    ("plugin-py", "from pathlib import Path"),
    ("widget-js", "(function () {"),
    ("plugins-sfx", "DT_PLUGINS=sfx=ocd_sfx:register"),
    ("plugins-mine", "DT_PLUGINS=mine=my_addon:register"),
    ("entry-points", "[ocd_core.plugins]"),
    ("ai-prompt", "You are helping a hobby developer"),
    ("listen-run", "python3 listen.py"),
    ("restart", "sudo systemctl try-restart"),
    ("sfx-install", "sudo apt install ocd-sfx"),
)


def _fences(text: str) -> list[str]:
    out: list[str] = []
    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        if lines[i].startswith("```"):
            i += 1
            body: list[str] = []
            while i < len(lines) and not lines[i].startswith("```"):
                body.append(lines[i])
                i += 1
            out.append("".join(body))
        i += 1
    return out


def _fence(text: str, start: str) -> str:
    hits = [body for body in _fences(text) if body.startswith(start)]
    assert len(hits) == 1, start
    return hits[0]


def _block(html: str, element_id: str) -> str:
    pre = re.search(
        r'<pre id="%s"><code>(.*?)</code></pre>' % re.escape(element_id), html, re.DOTALL)
    if pre:
        return pre.group(1)
    area = re.search(
        r'<textarea id="%s" readonly spellcheck="false">(.*?)</textarea>'
        % re.escape(element_id),
        html,
        re.DOTALL,
    )
    assert area is not None, element_id
    return area.group(1)


def test_the_prompt_states_the_contract():
    prompt = _fence(DOC.read_text(encoding="utf-8"), "You are helping a hobby developer")
    for needle in (
        "GET http://BOARD:8788/events",
        "Last-Event-ID",
        "subscriber cap reached",
        "visit_band",
        "throw_in_visit",
        "dart_landed",
        "Never call GET /poll",
        "DT_PLUGINS=mine=my_addon:register",
        "default_enabled set to false",
        "__OCD_EXT__.onEvent",
        "ocd:ext-toggle",
        "Do not open EventSource",
        "ocd_core.plugins",
        "MIT OR Apache-2.0",
        "https://github.com/opencoredarts/ocd",
        "_opendarts._tcp",
        "Do not import trainer internals",
        "PASTE YOUR IDEA HERE",
    ):
        assert needle in prompt, needle
    assert "```" not in prompt
    assert prompt.rstrip("\n").endswith("PASTE YOUR IDEA HERE")
    py = _fence(DOC.read_text(encoding="utf-8"), "import json, sys, urllib.request")
    js = _fence(DOC.read_text(encoding="utf-8"), "function points(score) {")
    fmt = "score=%s segment=%s ring=%s x_mm=%s y_mm=%s visit_total=%s visit_band=%s"
    assert fmt in py
    assert 'visit_band=" + band' in js


def _t20() -> dict[str, float]:
    deg = 0
    while deg < 360:
        for radius in (3, 10, 60, 103, 130, 166, 190):
            x = radius * math.cos(math.radians(deg))
            y = radius * math.sin(math.radians(deg))
            score, sector, ring = score_parts(x, y)
            if score == "T20" and sector == 20 and ring == "triple":
                return {"x": x, "y": y}
        deg += 3
    raise AssertionError("no point scores T20")


def _post(base: str, path: str, body: dict) -> tuple[int, str]:
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        base + path, data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode("utf-8", "replace")


def _stderr(proc: subprocess.Popen[bytes]) -> str:
    if proc.stderr is None:
        return ""
    os.set_blocking(proc.stderr.fileno(), False)
    try:
        return os.read(proc.stderr.fileno(), 4000).decode("utf-8", "replace")
    except BlockingIOError:
        return ""


def _stop(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is None:
        proc.kill()
    proc.wait(timeout=5)


def _line(proc: subprocess.Popen[bytes], timeout: float) -> str:
    assert proc.stdout is not None
    fd = proc.stdout.fileno()
    os.set_blocking(fd, False)
    buf = b""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            chunk = os.read(fd, 4096)
        except BlockingIOError:
            chunk = b""
        if chunk:
            buf += chunk
            if b"\n" in buf:
                return buf.split(b"\n", 1)[0].decode("utf-8", "replace")
        if proc.poll() is not None:
            break
        time.sleep(0.05)
    raise AssertionError("no dart line: %r stderr: %r code: %s" % (buf, _stderr(proc), proc.poll()))


def _wait_subscribed(bus, timeout: float = 10.0) -> None:
    """subscribers is incremented before the stream records its tail, so wait past that."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if bus.subscribers >= 1:
            time.sleep(0.3)
            return
        time.sleep(0.05)
    raise AssertionError("listener did not subscribe")


def _throw_once(base: str) -> None:
    status, raw = _post(base, "/game/new", {
        "mode": "count_up", "player": "ada", "config": {"rounds": 3, "players": ["ada"]},
    })
    assert status == 200, raw
    status, raw = _post(base, "/throw", {"confirmed_mm": _t20()})
    assert status == 200, raw


def _listen(cmd: list[str], source: str, live_server: str, tmp_path: Path) -> str:
    from trainer.tests.conftest import LIVE_APPS

    scratch = tmp_path / "scratchpad"
    scratch.mkdir()
    script = scratch / Path(cmd[-1]).name
    # cmd is [binary, script, url] but the script path is filled in here.
    script.write_text(source, encoding="utf-8")
    proc = subprocess.Popen([cmd[0], str(script), live_server], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        bus = LIVE_APPS[live_server].state.test_hooks["events"]
        _wait_subscribed(bus)
        _throw_once(live_server)
        return _line(proc, 15.0)
    finally:
        _stop(proc)


def test_python_example_prints_the_dart(live_server, tmp_path):
    source = _fence(DOC.read_text(encoding="utf-8"), "import json, sys, urllib.request")
    line = _listen([sys.executable, "listen.py"], source, live_server, tmp_path)
    assert _DART.match(line), line


def _node() -> str:
    try:
        found = subprocess.run(["node", "--version"], capture_output=True, text=True, timeout=10)
    except FileNotFoundError:
        pytest.skip("node is not installed, so the JavaScript example was not run")
    text = (found.stdout or "").strip()
    if found.returncode != 0 or not text.startswith("v"):
        pytest.skip("node --version failed, so the JavaScript example was not run")
    major = int(text[1:].split(".", 1)[0])
    if major < 18:
        pytest.skip("node %s has no fetch, so the JavaScript example was not run" % text)
    return "node"


def test_javascript_example_prints_the_dart(live_server, tmp_path):
    binary = _node()
    source = _fence(DOC.read_text(encoding="utf-8"), "function points(score) {")
    line = _listen([binary, "listen.mjs"], source, live_server, tmp_path)
    assert _DART.match(line), line
