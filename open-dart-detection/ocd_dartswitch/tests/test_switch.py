"""The board runs autodarts OR ocd-core, never both — they fight for the cameras.

ocd-dartswitch is the always-on toggle between them. These tests pin the two invariants that keep a
non-technical user safe: (1) the switch NEVER enables/disables a unit, so a reboot always lands on
autodarts (autodarts stays enabled, ocd-core never is); (2) only the two intended units are ever
touched, with the exact verbs the scoped sudoers permits.
"""
import pathlib

import pytest

from ocd_dartswitch import switch

CTL_STOP = ["sudo", switch.AUTODARTS_CTL, "stop"]
CTL_START = ["sudo", switch.AUTODARTS_CTL, "start"]


def test_current_mode_reads_which_unit_is_active():
    assert switch.current_mode(lambda u: u == "ocd-core") == "trainer"
    assert switch.current_mode(lambda u: u == "autodarts") == "autodarts"
    assert switch.current_mode(lambda u: False) == "off"


def test_trainer_wins_if_both_somehow_active():
    # transient during a swap: prefer trainer so we never report "autodarts" while the trainer holds
    # the cameras.
    assert switch.current_mode(lambda u: True) == "trainer"


def test_switch_commands_to_trainer_stops_autodarts_then_starts_trainer():
    cmds = switch.switch_commands("trainer")
    assert cmds == [
        CTL_STOP,
        ["sudo", "systemctl", "start", "ocd-core"],
    ]


def test_switch_commands_to_autodarts_stops_trainer_then_starts_autodarts():
    cmds = switch.switch_commands("autodarts")
    assert cmds == [
        ["sudo", "systemctl", "stop", "ocd-core"],
        CTL_START,
    ]


def test_switch_commands_rejects_anything_else():
    with pytest.raises(ValueError):
        switch.switch_commands("reboot")


def test_switch_commands_to_off_stops_trainer_then_autodarts():
    # Order is load-bearing: ocd-core's ExecStopPost hands the board back by STARTING
    # autodarts, so autodarts must be stopped AFTER the trainer, never before.
    cmds = switch.switch_commands("off")
    assert cmds == [
        ["sudo", "systemctl", "stop", "ocd-core"],
        CTL_STOP,
    ]


def test_settle_off_restops_a_unit_the_handoff_revived():
    # the ExecStopPost race: autodarts can come back to life just after our stop landed
    calls = []
    switch.settle_off(lambda u: u == "autodarts", lambda cmd: calls.append(cmd))
    assert calls == [CTL_STOP]


def test_settle_off_is_quiet_when_everything_is_already_off():
    calls = []
    switch.settle_off(lambda u: False, lambda cmd: calls.append(cmd))
    assert calls == []


def test_no_command_ever_enables_or_disables_a_unit():
    # THE boot-default invariant. If this ever fails, a reboot could land on ocd-core and strand
    # a non-technical user in a mode with no way out.
    for target in switch.ALLOWED_TARGETS:
        for cmd in switch.switch_commands(target):
            assert "enable" not in cmd and "disable" not in cmd and "mask" not in cmd


def _fetch_ok(url):
    if "8788" in url:   # trainer /status
        return {"fps": {"0": 30.0, "1": 30.0, "2": 30.0}, "model_version": "20260714.1828",
                "central_rejected": ""}
    return {"ok": True}


def test_status_trainer_mode_is_healthy_when_cameras_fast_and_model_loaded():
    st = switch.build_status(lambda u: u == "ocd-core", _fetch_ok)
    assert st["mode"] == "trainer"
    assert st["healthy"] is True
    assert st["detail"]["fps"] == {"0": 30.0, "1": 30.0, "2": 30.0}
    assert st["detail"]["model_version"] == "20260714.1828"
    assert st["trainer_port"] == switch.trainer_port()


def test_status_trainer_mode_unhealthy_when_a_camera_is_slow():
    def slow(url):
        return {"fps": {"0": 30.0, "1": 7.5, "2": 30.0}, "model_version": "x", "central_rejected": ""}
    st = switch.build_status(lambda u: u == "ocd-core", slow)
    assert st["healthy"] is False


def test_a_trainer_still_coming_up_after_a_switch_is_starting_not_a_problem():
    """pressing the trainer button always showed an error first."""
    def active(u):
        return u == "ocd-core"
    st = switch.build_status(active, lambda url: None, starting=True)
    assert st["starting"] is True and st["healthy"] is False
    slow = {"fps": {"0": 3.0}, "model_version": "m"}
    assert switch.build_status(active, lambda url: slow, starting=True)["starting"] is True
    good = {"fps": {"0": 30.0, "1": 30.0, "2": 30.0}, "model_version": "m"}
    assert switch.build_status(active, lambda url: good, starting=True)["starting"] is False


def test_a_trainer_that_never_comes_up_is_a_problem_once_the_grace_is_over():
    st = switch.build_status(lambda u: u == "ocd-core", lambda url: None, starting=False)
    assert st["starting"] is False and st["healthy"] is False and st["detail"]["reason"]


def test_status_trainer_mode_unhealthy_when_status_unreachable():
    # the trainer just started / crashed: fetch returns None. Must degrade, not raise.
    st = switch.build_status(lambda u: u == "ocd-core", lambda u: None)
    assert st["mode"] == "trainer"
    assert st["healthy"] is False
    assert "reason" in st["detail"]


def test_status_autodarts_mode_is_healthy_when_its_unit_is_active():
    # We do not introspect the closed autodarts stack (no reliable endpoint, and it has its own tablet
    # UI for detection health). "In autodarts mode and the unit is up" is all we assert — and all we
    # honestly can. fetch is irrelevant here.
    st = switch.build_status(lambda u: u == "autodarts", lambda u: None)
    assert st["mode"] == "autodarts"
    assert st["healthy"] is True


def test_status_off_is_a_calm_state_not_a_problem():
    # OFF is a first-class mode the user chose — never render it as a failure. Runtime-only:
    # a reboot still lands on autodarts (nothing was enabled/disabled to get here).
    st = switch.build_status(lambda u: False, lambda u: None)
    assert st["mode"] == "off"
    assert st["healthy"] is True
    assert "off" in st["detail"]["reason"]


def test_status_reports_switching_when_told():
    st = switch.build_status(lambda u: True, _fetch_ok, switching=True)
    assert st["mode"] == "switching"
    assert st["healthy"] is False   # not a settled state


import json as _json


def _deps(mode_unit="autodarts", calls=None):
    calls = calls if calls is not None else []
    return {
        "is_active": lambda u: u == mode_unit,
        "fetch": lambda u: {"ok": True} if "3180" in u else
                 {"fps": {"0": 30.0, "1": 30.0, "2": 30.0}, "model_version": "v", "central_rejected": ""},
        "run": lambda cmd: calls.append(cmd),
        "page": b"<html>PAGE</html>",
        "set_switching": lambda v: None,
    }


def _post(body, deps, content_type="application/json"):
    """POST /api/mode the way the page sends it (switch_ui.html sets Content-Type: application/json)."""
    return switch.route("POST", "/api/mode", body, deps, content_type=content_type)


def test_get_root_serves_the_page():
    status, ctype, body = switch.route("GET", "/", b"", _deps())
    assert status == 200 and ctype.startswith("text/html") and body == b"<html>PAGE</html>"


def test_get_api_mode_returns_status_json():
    status, ctype, body = switch.route("GET", "/api/mode", b"", _deps("ocd-core"))
    assert status == 200 and ctype == "application/json"
    assert _json.loads(body)["mode"] == "trainer"


def test_post_api_mode_runs_the_switch_commands():
    calls = []
    body = _json.dumps({"mode": "trainer"}).encode()
    status, _c, _b = _post(body, _deps("autodarts", calls))
    assert status == 200
    assert calls == [CTL_STOP,
                     ["sudo", "systemctl", "start", "ocd-core"]]


def test_post_api_mode_off_stops_both_and_settles_the_handoff_race():
    # is_active says autodarts is (still) alive after the stops — the ExecStopPost revival.
    # The POST must issue the two ordered stops AND one more stop for the revived unit.
    calls = []
    body = _json.dumps({"mode": "off"}).encode()
    status, _c, _b = _post(body, _deps("autodarts", calls))
    assert status == 200
    assert calls == [["sudo", "systemctl", "stop", "ocd-core"],
                     CTL_STOP,
                     CTL_STOP]


def test_content_length_rejects_a_bad_or_huge_value():
    """A negative length reads until the client closes; a huge one reads without a limit."""
    assert switch.body_length(None) == (0, None)
    assert switch.body_length("") == (0, None)
    assert switch.body_length("0") == (0, None)
    assert switch.body_length("12") == (12, None)
    assert switch.body_length(str(64 * 1024)) == (64 * 1024, None)
    assert switch.body_length("nope")[1] == 400
    assert switch.body_length("-1")[1] == 400
    assert switch.body_length(str(64 * 1024 + 1))[1] == 413


def test_the_handler_rejects_a_bad_content_length_before_reading():
    import http.client
    import threading
    srv = switch.make_server(0, host="127.0.0.1", page=b"x",
                             is_active=lambda u: False, which=lambda: None,
                             fetch=lambda u: None, run=lambda cmd: None)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def ask(length):
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
        conn.request("POST", "/api/mode", body=b"", headers={
            "Content-Length": length,
            "Content-Type": "application/json",
        })
        resp = conn.getresponse()
        code = resp.status
        resp.read()
        conn.close()
        return code

    try:
        assert ask("nope") == 400
        assert ask("-1") == 400
        assert ask(str(64 * 1024 + 1)) == 413
    finally:
        srv.shutdown()


def test_server_strings_are_escaped_before_innerHTML():
    page = (pathlib.Path(switch.__file__).resolve().parent / "switch_ui.html").read_text()
    assert "function esc(" in page
    for needle in ("s.detail.reason", "j.detail || j.error", "j.error || 'Not now'"):
        assert any("esc(" in line and needle in line for line in page.splitlines()), needle


def test_post_api_mode_rejects_a_bad_target():
    body = _json.dumps({"mode": "reboot"}).encode()
    status, _c, _b = _post(body, _deps())
    assert status == 400


def test_unknown_path_is_404():
    status, _c, _b = switch.route("GET", "/nope", b"", _deps())
    assert status == 404


def test_post_api_mode_returns_500_when_a_command_raises():
    # A failed switch must degrade to a clean HTTP error, never a broken/reset connection — this is
    # a one-tap toggle for a non-technical user.
    switching_calls = []
    deps = _deps("autodarts")
    deps["set_switching"] = lambda v: switching_calls.append(v)

    def _boom(cmd):
        raise RuntimeError("systemctl exploded")
    deps["run"] = _boom

    body = _json.dumps({"mode": "trainer"}).encode()
    status, ctype, _b = _post(body, deps)
    assert status == 500
    assert ctype == "application/json"
    # the switching flag must still reset even though the command blew up
    assert switching_calls == [True, False]


def test_post_api_mode_rejects_a_non_object_json_body_int():
    status, _c, _b = _post(b"5", _deps())
    assert status == 400


def test_post_api_mode_rejects_a_non_object_json_body_list():
    status, _c, _b = _post(b"[1,2]", _deps())
    assert status == 400


from pathlib import Path as _Path


def test_web_page_is_self_contained_and_labelled():
    html = (_Path(__file__).resolve().parents[1] / "switch_ui.html").read_text()
    # user-facing labels — never the internal unit name
    assert "AUTODARTS" in html and "OCD TRAINER" in html and "OFF" in html
    assert "<title>Dart Switcher by OCD</title>" in html, "findable among the tabs"
    assert "ocd-core" not in html and "DART DETECTION" not in html
    # talks to the API
    assert "/api/mode" in html
    # self-contained: no external asset fetches (works on a LAN with no internet)
    for bad in ("http://", "https://", "//cdn", "src=\"//"):
        assert bad not in html, "page must not reference external assets: %r" % bad
    # installable to the home screen
    assert "manifest" in html and "apple-mobile-web-app" in html


def test_page_palette_matches_the_dart_room_theme():
    """The page inlines the dart-room tokens (it must render while the trainer is OFF, so it
    cannot fetch /theme.css). This pin is what makes the inlining safe: if theme.css moves a
    token, this fails instead of the switch page silently drifting off-brand."""
    root = _Path(__file__).resolve().parents[2]
    html = (_Path(__file__).resolve().parents[1] / "switch_ui.html").read_text()
    theme = (root / "trainer" / "ui" / "styles" / "theme.css").read_text()
    block = theme.split('[data-theme="dart-room"]', 1)[1].split("}", 1)[0]

    def triplet(token):
        import re
        m = re.search(r"--c-%s:\s*(\d+)\s+(\d+)\s+(\d+)" % token, block)
        assert m, "token --c-%s missing from the dart-room theme block" % token
        return "#%02x%02x%02x" % tuple(int(v) for v in m.groups())

    for token in ("app", "surface-1", "surface-2", "line", "accent", "accent-soft",
                  "accent-text", "accent-contrast", "ok-text", "warn-text", "danger-text"):
        assert triplet(token) in html.lower(), (
            "switch page is missing the dart-room value of --c-%s (%s) — theme.css moved, "
            "re-inline it" % (token, triplet(token)))


# --- autodarts v2: a board whose service was never installed -----------------------------------

def test_off_with_a_v2_board_and_no_service_is_a_problem_not_a_calm_off():
    # v2's installer writes no service; tapping AUTODARTS then has nothing to start. Saying
    # "board is off" would leave a user tapping forever.
    st = switch.build_status(lambda u: False, lambda u: None,
                             which=lambda: ["v2-no-service autodarts"])
    assert st["mode"] == "off"
    assert st["healthy"] is False
    assert "Service" in st["detail"]["reason"]


def test_off_is_calm_when_a_startable_board_exists():
    for lines in (["v1"], ["v2 autodarts"], ["v2 autodarts", "v2-no-service bob"]):
        st = switch.build_status(lambda u: False, lambda u: None, which=lambda: lines)
        assert st["healthy"] is True, lines


def test_off_says_nothing_when_the_helper_could_not_be_asked():
    st = switch.build_status(lambda u: False, lambda u: None, which=lambda: None)
    assert st["healthy"] is True


def test_off_with_no_autodarts_at_all_says_so():
    st = switch.build_status(lambda u: False, lambda u: None, which=lambda: ["none"])
    assert st["healthy"] is False and "not installed" in st["detail"]["reason"]


def test_which_is_only_asked_when_off():
    asked = []
    switch.build_status(lambda u: u == "autodarts", lambda u: None,
                        which=lambda: asked.append(1))
    assert asked == []


# --- cross-site POSTs and concurrent switches -------------------------------------------------

@pytest.mark.parametrize("ctype", [None, "", "text/plain", "text/plain;charset=UTF-8",
                                   "application/x-www-form-urlencoded", "multipart/form-data"])
def test_post_without_json_content_type_is_refused_and_runs_nothing(ctype):
    """A "simple" cross-site request (text/plain, form) is sent WITHOUT a CORS preflight, so any
    page a LAN user opens could otherwise flip the board. Only application/json is accepted."""
    calls = []
    body = _json.dumps({"mode": "off"}).encode()
    status, ctype_out, _b = _post(body, _deps("autodarts", calls), content_type=ctype)
    assert status == 415 and ctype_out == "application/json"
    assert calls == []


@pytest.mark.parametrize("ctype", ["application/json", "application/json; charset=utf-8",
                                   "Application/JSON"])
def test_post_with_json_content_type_is_accepted(ctype):
    calls = []
    status, _c, _b = _post(_json.dumps({"mode": "trainer"}).encode(),
                           _deps("autodarts", calls), content_type=ctype)
    assert status == 200 and calls


def test_the_page_posts_json():
    html = (_Path(__file__).resolve().parents[1] / "switch_ui.html").read_text()
    post = html[html.index("method:'POST'"):][:200]
    assert "'Content-Type':'application/json'" in post


def _blocking_runner():
    """A fake unit runner whose first command parks until released — a hand-off in flight."""
    import threading
    entered, release, calls = threading.Event(), threading.Event(), []

    def run(cmd):
        calls.append(cmd)
        entered.set()
        assert release.wait(5), "test never released the runner"
    return run, entered, release, calls


def test_a_second_concurrent_switch_gets_409_busy_and_runs_nothing():
    import threading
    run, entered, release, calls = _blocking_runner()
    deps = _deps("autodarts")
    deps["run"] = run
    deps["switch_lock"] = threading.Lock()
    flags = []
    deps["set_switching"] = flags.append
    first = {}
    t = threading.Thread(target=lambda: first.setdefault(
        "r", _post(_json.dumps({"mode": "trainer"}).encode(), deps)))
    t.start()
    assert entered.wait(5)
    n_before = len(calls)

    status, _c, body = _post(_json.dumps({"mode": "off"}).encode(), deps)
    assert status == 409
    st = _json.loads(body)
    assert st["error"] == "busy" and st["mode"] == "switching"   # the page keeps "Switching…"
    assert len(calls) == n_before, "the refused switch must not touch a unit"
    assert flags == [True], "the refused switch must not clear the in-flight switching flag"

    release.set()
    t.join(5)
    assert first["r"][0] == 200
    assert flags == [True, False]
    # and the lock is free again: the next switch goes through
    status, _c, _b = _post(_json.dumps({"mode": "autodarts"}).encode(), deps)
    assert status == 200


def test_threaded_server_serializes_switches_end_to_end():
    """The real ThreadingHTTPServer + Handler, with a fake runner: while one POST is mid-hand-off a
    second gets 409, a status poll says switching, and a text/plain POST is 415."""
    import threading
    import urllib.error
    import urllib.request
    run, entered, release, calls = _blocking_runner()
    srv = switch.make_server(0, host="127.0.0.1", run=run, page=b"<html></html>",
                             is_active=lambda u: u == "autodarts", which=lambda: None,
                             fetch=lambda u: None)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d/api/mode" % port

    def post(mode, ctype="application/json"):
        req = urllib.request.Request(base, data=_json.dumps({"mode": mode}).encode(),
                                     method="POST", headers={"Content-Type": ctype})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status, _json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, _json.loads(e.read())

    try:
        first = {}
        t = threading.Thread(target=lambda: first.setdefault("r", post("trainer")))
        t.start()
        assert entered.wait(5)
        n_before = len(calls)
        assert post("off")[0] == 409
        assert post("off", ctype="text/plain")[0] == 415
        with urllib.request.urlopen(base, timeout=10) as r:
            assert _json.loads(r.read())["mode"] == "switching"
        assert len(calls) == n_before
        release.set()
        t.join(10)
        assert first["r"][0] == 200
    finally:
        release.set()
        srv.shutdown()
        srv.server_close()


# --- a trainer that was (re)started by something other than this switch ---------------------
# with the tablet app stuck on "trainer — detector starting or not
# responding": "This does not properly detect the pi states." `starting` only knew about a
# switch made through THIS service, so a trainer restarted by an update, a crash restart or a
# manual `systemctl restart` was reported as a problem for its whole start-up.
def test_a_trainer_restarted_by_an_update_is_starting_too():
    assert switch.started_recently(lambda: 12.0, grace=90.0) is True
    assert switch.started_recently(lambda: 400.0, grace=90.0) is False
    assert switch.started_recently(lambda: None, grace=90.0) is False       # cannot tell: not starting


def test_the_uptime_is_only_asked_when_the_trainer_is_not_healthy():
    asked = []
    def starting():
        asked.append(1)
        return True
    def active(u):
        return u == "ocd-core"
    good = {"fps": {"0": 30.0, "1": 30.0, "2": 30.0}, "model_version": "m"}
    assert switch.build_status(active, lambda url: good, starting=starting)["starting"] is False
    assert asked == [], "a healthy trainer must not cost a second subprocess on every poll"
    assert switch.build_status(lambda u: u == "autodarts", lambda url: None, starting=starting)["mode"] == "autodarts"
    assert asked == []
    assert switch.build_status(active, lambda url: None, starting=starting)["starting"] is True
    assert asked == [1]


def test_parse_of_systemds_uptime_answer():
    # ActiveEnterTimestampMonotonic is microseconds on the monotonic clock; 0 = never entered
    assert switch.uptime_from(b"5000000\n", now=12.0) == 7.0
    assert switch.uptime_from(b"0\n", now=12.0) is None
    assert switch.uptime_from(b"", now=12.0) is None
    assert switch.uptime_from(b"garbage", now=12.0) is None


def test_the_server_reports_starting_for_a_young_trainer_without_any_switch():
    srv = switch.make_server(0, host="127.0.0.1", page=b"x", is_active=lambda u: u == "ocd-core",
                             fetch=lambda url: None, run=lambda cmd: None,
                             trainer_up_for=lambda: 5.0)
    try:
        import threading
        import urllib.request
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        port = srv.server_address[1]
        st = _json.loads(urllib.request.urlopen("http://127.0.0.1:%d/api/mode" % port, timeout=5).read())
        assert st["mode"] == "trainer" and st["starting"] is True and st["healthy"] is False
    finally:
        srv.shutdown()
        srv.server_close()


# --- power: shut the board down or restart it from the tablet  ----------
def _power(body, deps=None, content_type="application/json"):
    ran, later = [], []
    d = {"run": ran.append, "later": later.append, "switch_lock": __import__("threading").Lock()}
    d.update(deps or {})
    code, ctype, out = switch.route("POST", "/api/power", body, d, content_type=content_type)
    return code, _json.loads(out), ran, later


def test_power_answers_first_and_runs_the_command_afterwards():
    for action, argv in (("shutdown", ["sudo", "/usr/bin/systemctl", "poweroff"]),
                         ("restart", ["sudo", "/usr/bin/systemctl", "reboot"])):
        code, out, ran, later = _power(_json.dumps({"action": action}).encode())
        assert code == 202 and out == {"power": action}
        assert ran == [], "the command must not run before the answer is on its way"
        assert len(later) == 1
        later[0]()
        assert ran == [argv]


def test_power_saves_the_decision_log_before_the_board_goes_down():
    # The log lives on a ramdisk, so the restart the tablet asks for erased it
    order = []
    d = {"save_logs": lambda: order.append("save"), "run": lambda cmd: order.append("run")}
    code, out, ran, later = _power(b'{"action":"restart"}', d)
    assert code == 202 and order == []
    later[0]()
    assert order == ["save", "run"]


def test_a_failing_log_save_never_stops_the_shutdown():
    def boom():
        raise OSError("card full")
    ran = []
    code, out, _, later = _power(b'{"action":"shutdown"}', {"save_logs": boom, "run": ran.append})
    later[0]()
    assert ran == [["sudo", "/usr/bin/systemctl", "poweroff"]]


def test_save_decision_logs_copies_only_the_log_and_drops_old_copies(tmp_path):
    import os
    stage, dest = tmp_path / "stage", tmp_path / "keep"
    stage.mkdir()
    dest.mkdir()
    (stage / "events-session-1.jsonl").write_text("a\n")
    (stage / "events-session-2.jsonl").write_text("b\n")
    (stage / "frame.jpg").write_bytes(b"x" * 10)
    old = dest / "events-session-0.jsonl"
    old.write_text("old\n")
    now = 1_000_000_000.0
    os.utime(old, (now - 20 * 86400, now - 20 * 86400))
    fresh = dest / "events-session-9.jsonl"
    fresh.write_text("fresh\n")
    os.utime(fresh, (now - 86400, now - 86400))
    n = switch.save_decision_logs(str(stage), str(dest), keep_days=14, now=now, free_bytes=10**12)
    assert n == 2
    assert sorted(p.name for p in dest.iterdir()) == [
        "events-session-1.jsonl", "events-session-2.jsonl", "events-session-9.jsonl"]
    assert (dest / "events-session-2.jsonl").read_text() == "b\n"
    # a second run (two taps, or a restart later the same day) overwrites, never duplicates
    (stage / "events-session-2.jsonl").write_text("b\nc\n")
    assert switch.save_decision_logs(str(stage), str(dest), keep_days=14, now=now, free_bytes=10**12) == 2
    assert (dest / "events-session-2.jsonl").read_text() == "b\nc\n"


def test_save_decision_logs_is_quiet_when_there_is_nothing_or_no_room(tmp_path):
    stage, dest = tmp_path / "stage", tmp_path / "keep"
    assert switch.save_decision_logs(str(stage), str(dest)) == 0      # no stage dir at all
    assert not dest.exists()
    assert switch.save_decision_logs("", str(dest)) == 0              # trainer logs to the card itself
    stage.mkdir()
    (stage / "events-session-1.jsonl").write_text("a\n")
    assert switch.save_decision_logs(str(stage), str(dest), free_bytes=1024) == 0   # card nearly full
    assert list(dest.iterdir()) == []


def test_power_refuses_anything_else():
    assert _power(b'{"action":"halt"}')[0] == 400
    assert _power(b'{"action":"shutdown; rm -rf /"}')[0] == 400
    assert _power(b'{}')[0] == 400
    assert _power(b'not json')[0] == 400
    code, out, ran, later = _power(b'["shutdown"]')
    assert code == 400 and ran == [] and later == []


def test_power_needs_a_json_post_like_a_mode_switch():
    # a cross-site form post is text/plain or urlencoded — it must not be able to turn the board off
    code, out, ran, later = _power(b'{"action":"shutdown"}', content_type="text/plain")
    assert code == 415 and later == []
    assert switch.route("GET", "/api/power", b"", {})[0] == 404


def test_power_waits_for_a_switch_in_progress():
    lock = __import__("threading").Lock()
    lock.acquire()
    code, out, ran, later = _power(b'{"action":"restart"}', {"switch_lock": lock})
    assert code == 409 and out["error"] == "busy" and later == []


def test_the_sudoers_grants_exactly_the_two_power_commands_the_switch_runs():
    from pathlib import Path
    grant = next(l for l in (Path(switch.__file__).resolve().parents[1] / "packaging" / "ocd-dartswitch"
                             / "sudoers").read_text().splitlines() if l.startswith("opendarts "))
    for argv in switch.POWER_COMMANDS.values():
        assert argv[0] == "sudo" and " ".join(argv[1:]) in grant
    assert "systemctl halt" not in grant and "systemctl *" not in grant


def test_a_client_that_never_sends_its_body_does_not_hold_the_thread():
    """A declared body that never arrives must not pin a handler thread."""
    import socket
    import threading
    import time

    srv = switch.make_server(
        0, host="127.0.0.1", timeout=0.3,
        is_active=lambda u: u == "autodarts",
        fetch=lambda _u: None,
        which=lambda: None,
        page=b"ok",
    )
    port = srv.server_address[1]
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    held = socket.create_connection(("127.0.0.1", port), timeout=5)
    try:
        held.sendall(
            b"POST /api/mode HTTP/1.1\r\n"
            b"Host: 127.0.0.1\r\n"
            b"Content-Type: application/json\r\n"
            b"Content-Length: 20\r\n"
            b"\r\n"
        )
        time.sleep(0.6)
        held.settimeout(1)
        try:
            leftover = held.recv(1024)
        except (ConnectionResetError, BrokenPipeError):
            leftover = b""
        except (TimeoutError, socket.timeout) as exc:
            raise AssertionError("hung client was not released") from exc
        assert leftover == b""
        other = socket.create_connection(("127.0.0.1", port), timeout=2)
        other.sendall(b"GET /api/mode HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n")
        data = other.recv(1024)
        other.close()
        assert b"200" in data.split(b"\r\n", 1)[0]
    finally:
        held.close()
        srv.shutdown()
        srv.server_close()
