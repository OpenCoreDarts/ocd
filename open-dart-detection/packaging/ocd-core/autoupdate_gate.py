"""Is it safe to restart the trainer for an upgrade RIGHT NOW?

prerm stops the unit unconditionally, so an upgrade that lands mid-game freezes the tablet
under an open match and leaves a dart uncorrectable. This gate is the wrapper's question before
it lets apt touch the package: probe the RUNNING trainer's /status and answer proceed/defer.

Exit codes (the wrapper's contract):
    0  proceed — idle, or the trainer is unreachable/broken (a dead trainer must never block
       the upgrade that fixes it)
    1  defer   — a local game is live, or the board is bound to an online match
Anything else (uncaught crash) is treated as proceed by the wrapper, for the same reason.

`--after-cap`: the wrapper's first cap has run out while play is still live. The question is
then no longer "is anyone playing?" but "is this a moment between visits?" (safe_moment):
nothing held, nothing counted in this board's visit, no pull owed, not the bull-off, and online
not this board's turn. Without this check an upgrade at the cap can land with two darts
held: the trainer restarts right after dart 3, the pull happens while it is down and the
match stalls. The wrapper bounds this second wait too (DT_UPDATE_SAFE_CAP_S): an update must
always land in the end.

Stdlib only, on purpose: this runs from a root timer on every supported distribution; it must
not depend on a library that a broken install could be missing.

Decision fields (see trainer/pipeline/events.py game_view):
    online.bound  — bound to an online match; other people are waiting on this board
    state         — a game object exists (None when no game has been started)
    is_over       — that game already finished; a finished game on screen is not a reason to wait
"""
import json
import os
import sys
import urllib.request


def decide(status):
    """(status dict | anything else) -> ("proceed" | "defer", reason).

    Anything that is not a well-formed status dict means we could not learn that play is live,
    and the failure mode of guessing "defer" is a rig that can never update itself out of the
    very bug that broke its /status. So every non-dict, and every malformed field, reads as
    proceed — only positive evidence of live play defers.
    """
    if not isinstance(status, dict):
        return ("proceed", "no readable /status — a dead trainer must not block its own fix")
    online = status.get("online")
    if isinstance(online, dict) and online.get("bound"):
        return ("defer", "online match bound (match_id=%s)" % online.get("match_id"))
    state = status.get("state")
    if state is not None and not status.get("is_over", False):
        return ("defer", "local game live (mode=%s)" % status.get("mode"))
    return ("proceed", "idle")


def _count(v):
    """len() of a list, an int as is, 0 for anything else (malformed reads as nothing there)."""
    if isinstance(v, list):
        return len(v)
    if isinstance(v, bool):
        return 0
    return v if isinstance(v, int) and v > 0 else 0


def safe_moment(status):
    """(status | anything) -> (bool, reason): may the trainer restart NOW, between visits?

    Used only past the first defer cap. Anything unreadable is safe, for the same reason as
    decide(): a trainer that cannot answer must not block its own fix. Positive evidence of a
    visit under way (a held dart, a counted dart, an owed pull, the bull-off, this board's turn
    or an unknown turn while bound) is not."""
    if not isinstance(status, dict):
        return (True, "no readable /status")
    held = _count(status.get("held"))
    counted = _count(status.get("throw_in_visit"))
    if held:
        return (False, "%d dart(s) held" % held)
    if counted:
        return (False, "%d dart(s) of this visit in the board, not pulled yet" % counted)
    if status.get("pull_owed") is True:
        return (False, "a pull is owed")
    online = status.get("online")
    if isinstance(online, dict) and online.get("bound"):
        if online.get("bull"):
            return (False, "bull-off under way")
        early = _count(online.get("pending_early"))
        if early:
            # thrown into the other player's pull window, parked until the turn comes back
            return (False, "%d early dart(s) parked on this board" % early)
        turn = online.get("is_my_turn")
        if turn is None and online.get("hub_status") == "done":
            return (True, "the match is over")
        if turn is not False:
            return (False, "this board's turn" if turn is True else "whose turn is not known")
        return (True, "between visits: the other player's turn, nothing of ours in the board")
    return (True, "between visits")


def probe(port, timeout_s=3.0):
    """GET /status from the local trainer; None on ANY failure (connection, HTTP, JSON)."""
    url = "http://127.0.0.1:%d/status" % int(port)
    try:
        with urllib.request.urlopen(url, timeout=timeout_s) as r:  # noqa: S310 — fixed localhost
            if r.status != 200:
                return None
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


DEFAULT_CONFIG_ENV = "/etc/ocd-core/config.env"


def _port_from_file(env_path):
    """DT_PORT from one EnvironmentFile, or None."""
    if not env_path:
        return None
    try:
        found = None
        with open(env_path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "DT_PORT":
                    v = v.strip().strip('"').strip("'")
                    if v:
                        found = v
        return found
    except OSError:
        return None


def _configured_port(env_path=None):
    """DT_PORT from the environment, else from the unit's settings file, else 8788.

    `env_path` names another file to read instead (tests).
    """
    port = _port_from_file(env_path or DEFAULT_CONFIG_ENV)
    env_port = os.environ.get("DT_PORT")
    if env_port:
        return env_port
    return port or "8788"


def main(argv):
    port = _configured_port()
    after_cap = False
    args = list(argv)
    while args:
        a = args.pop(0)
        if a == "--port" and args:
            port = args.pop(0)
        elif a == "--after-cap":
            after_cap = True
    try:
        port = int(port)
    except ValueError:
        port = 8788
    status = probe(port)
    verdict, reason = decide(status)
    if after_cap and verdict == "defer":
        safe, why = safe_moment(status)
        verdict, reason = ("proceed", "safe moment: %s" % why) if safe else \
            ("defer", "%s; waiting for a moment between visits: %s" % (reason, why))
    print("%s: %s" % (verdict, reason))
    return 0 if verdict == "proceed" else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
