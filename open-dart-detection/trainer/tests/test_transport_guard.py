"""One board client, or the hosted build silently talks to the hub.

On ocdarts.com the origin is the hub, not the Pi. A bare fetch('/poll') there
resolves against the hub and either 404s or — worse — reaches an unrelated hub
route. Every board-relative call must go through lib/transport.boardFetch, so
the transport can be swapped once at boot.

This guard catches:
  - Direct calls: fetch(...), window.fetch(...), globalThis.fetch(...)
  - Variable args: fetch(someVar)
  - Multi-line calls: fetch(\n  '/status')
  - Whitespace before paren: fetch (...)
  - EventSource(…) / new EventSource(…), including a variable argument (same
    failure mode as fetch: on the hosted build a plain '/events' resolves
    against the HUB, which has no such route — a permanent 404 plus
    EventSource's own automatic retry loop, from every hosted tab)

Legitimate non-board calls can be exempted by adding a comment marker WITH REASON
on the same line: // not-a-board-path: <reason>
The colon and reason are required to prevent accidental exemptions.
EventSource constructions may also use // lan-only: <reason> (LAN_ONLY) — the
hosted build never constructs a board EventSource, so a line gated by isRelay()
is the LAN doorbell, not a hub-relative fetch.

A bare method-DEFINITION line — a `fetch(...) {` signature with nothing after
the opening brace, e.g. a BoardTransport implementer's `async fetch(path, opts) {`
— is exempt without any marker: it declares a method named fetch, it does not
call the global fetch(). The marker stays reserved for genuine calls that are
not board paths (see panes/feedback.ts). The definition skip is anchored to
end-of-line on purpose: `fetch(path, opts) { return fetch(path, opts) }` is a
one-line method that forwards straight to the real global fetch — exactly the
regression this guard exists to catch — and must NOT be exempted just because
it starts with a definition-shaped prefix.
"""
import re
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "ui" / "src"
# Match 'fetch' as an identifier (not preceded by alphanumeric, _, $, or .)
# followed by optional whitespace and opening paren.
# Note: . is NOT in the character class, so window.fetch( IS caught.
# boardFetch( is not caught because 'd' is in [A-Za-z0-9_$].
FETCH_CALL = re.compile(r"(?<![A-Za-z0-9_$])fetch\s*\(")
# A bare method-definition signature line: 'fetch(...) {' with nothing after
# the opening brace but whitespace or a trailing `// comment`. End-of-line is
# load-bearing — see the module docstring for the one-line-forwarder hole.
# Typed signatures (`fetch(path: string): Promise<Response> {`) must match.
# `[^)]*` (not greedy `.*`) is load-bearing: `fetch(url).then(r => {` is a call.
DEF = re.compile(r"^\s*(async\s+)?fetch\s*\([^)]*\)\s*(:[^{]*)?\{\s*(//.*)?$")
LAN_ONLY = re.compile(r"//\s*lan-only\s*:\s*\S")
# Any EventSource(…)/new EventSource(…) identifier call, including EventSource(variable).
# Literal board paths AND variable forms both 404 on the hub; exempt with
# not-a-board-path or lan-only.
EVENTSOURCE_CALL = re.compile(r"(?<![A-Za-z0-9_$])(?:new\s+)?EventSource\s*\(")


def _sources():
    for p in sorted(SRC.rglob("*.ts")):
        if p.name.endswith(".test.ts"):
            continue
        yield p


def test_no_raw_relative_fetch_outside_transport():
    offenders = []
    for p in _sources():
        if p.relative_to(SRC).as_posix() == "lib/transport.ts":
            continue
        for n, line in enumerate(p.read_text().splitlines(), 1):
            if re.search(r"not-a-board-path\s*:\s*\S", line):
                # Explicit opt-out with reason required
                continue
            if DEF.match(line):
                # Bare 'fetch(...) {' signature — a method definition, not a call.
                continue
            if FETCH_CALL.search(line):
                offenders.append(f"{p.relative_to(SRC)}:{n}: {line.strip()}")
    assert not offenders, (
        "fetch() outside lib/transport.ts — route through boardFetch() or "
        "mark with // not-a-board-path: reason if this is not a board call:\n  "
        + "\n  ".join(offenders))


def test_no_raw_relative_eventsource_outside_transport():
    offenders = []
    for p in _sources():
        if p.relative_to(SRC).as_posix() == "lib/transport.ts":
            continue
        for n, line in enumerate(p.read_text().splitlines(), 1):
            if re.search(r"not-a-board-path\s*:\s*\S", line) or LAN_ONLY.search(line):
                continue
            if EVENTSOURCE_CALL.search(line):
                offenders.append(f"{p.relative_to(SRC)}:{n}: {line.strip()}")
    assert not offenders, (
        "EventSource() outside lib/transport.ts — this 404s forever on the hosted "
        "build (the hub has no such route) and retries automatically from every "
        "tab. Gate it behind isRelay() and mark with // lan-only: reason or "
        "// not-a-board-path: reason once guarded:\n  " + "\n  ".join(offenders))


def test_transport_refuses_absolute_urls():
    """Offline-first: the board client must not be able to address another host."""
    src = (SRC / "lib" / "transport.ts").read_text()
    assert "board path must be relative" in src


def test_api_req_uses_the_transport():
    # The funnel, not a spelling: req() goes through boardJson(), and boardJson() is the one
    # place in api.ts that calls boardFetch (the transport) — ~60 call sites ride on it.
    src = (SRC / "lib" / "api.ts").read_text()
    req = re.search(r"export async function req\b.*?\n}\n", src, re.S)
    cy = re.search(r"export async function boardJson\b.*?\n}\n", src, re.S)
    assert req and cy, "api.ts must define req() and boardJson()"
    assert "boardJson" in req.group(0), "req() must run on boardJson"
    assert "boardFetch(" in cy.group(0), "boardJson() must run on boardFetch — the transport funnel"
    assert src.count("boardFetch(") == 1, "api.ts calls the transport in exactly one place"


def test_open_ui_never_names_livekit():
    # Case-insensitive "livekit" anywhere in the open UI (source + LAN artifact).
    # The MatchView (src/matchview, @ocd/matchview) is open and in this scan too.
    hits = []
    for p in SRC.rglob("*.ts"):
        if p.name.endswith(".test.ts"):
            continue
        if re.search(r"livekit", p.read_text(), re.I):
            hits.append(str(p))
    ui_html = SRC.parent / "index.html"
    static_html = SRC.parents[1] / "static" / "index.html"
    for p in (ui_html, static_html):
        if p.exists() and re.search(r"livekit", p.read_text(), re.I):
            hits.append(str(p))
    assert hits == [], hits


def test_def_regex_accepts_typed_signature():
    assert DEF.match("  async fetch(path: string, opts?: RequestInit): Promise<Response> {")
    assert not DEF.match("  fetch(url).then(r => {")


def test_lan_only_marker_has_own_regex():
    assert LAN_ONLY.search("new EventSource('/events')  // lan-only: isRelay() returns above")


def _fn_body(src: str, name: str) -> str:
    """Body of `export async function name()` including the outer braces."""
    m = re.search(rf"export async function {re.escape(name)}\s*\([^)]*\)[^{{]*\{{", src)
    assert m, f"{name}() missing"
    i = m.end() - 1
    depth = 0
    for j, ch in enumerate(src[i:], i):
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[i:j + 1]
    raise AssertionError(f"unclosed {name}()")


def test_dartroom_load_does_not_hit_online_routes():
    """openSettings() calls load(); /online/* 404s without the plugin and
    req() writes 'server error 404' into the in-game HUD. Pair/channel
    already arrive on /status — load() must fold that, not fetch /online/.
    The takeover toggle may still POST /online/takeover (section is hidden
    unless paired, which requires the plugin)."""
    src = (SRC / "panes" / "dartroom.ts").read_text()
    body = _fn_body(src, "loadDartroom")
    assert "/online/" not in body, (
        "dartroom.load() must not call /online/* — those 404 without "
        "the online plugin and req() clobbers $('msg') with 'server error 404'"
    )
    assert "req('/status')" in body
    assert "applyStatus" in body
