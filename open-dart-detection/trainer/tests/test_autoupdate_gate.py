"""The auto-update timer must not restart the trainer under a live game.

The guard is packaging/ocd-core/autoupdate_gate.py — stdlib-only, run by the timer's wrapper
(/usr/bin/ocd-core-autoupdate) before it lets apt upgrade (and therefore restart) the trainer.
Its decision function is pure, so the whole defer/proceed matrix is testable off-rig; only the
actual apt/systemd choreography needs a rig.

The one asymmetry that matters: every failure to LEARN the state reads as proceed. A trainer so
broken its /status is down is exactly the trainer the pending upgrade is meant to fix — deferring
on doubt would let a rig wedge itself out of ever updating.
"""
import http.server
import importlib.util
import json
import pathlib
import re
import socket
import threading

import pytest

PKG = pathlib.Path(__file__).resolve().parents[2] / "packaging" / "ocd-core"

spec = importlib.util.spec_from_file_location("autoupdate_gate", PKG / "autoupdate_gate.py")
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def _status(state=None, is_over=False, bound=False, **extra):
    d = {"state": state, "is_over": is_over, "online": {"bound": bound}, "mode": "x01"}
    d.update(extra)
    return d


# ---- decide(): the defer/proceed matrix ------------------------------------------------------

def test_local_game_live_defers():
    v, reason = gate.decide(_status(state={"players": 2}))
    assert v == "defer" and "game" in reason


def test_online_match_bound_defers_even_with_no_local_game():
    # Bound to an online match while no local game object exists.
    v, reason = gate.decide(_status(state=None, bound=True))
    assert v == "defer" and "online" in reason


def test_finished_game_on_screen_proceeds():
    # A game-over screen is not a reason to hold an update overnight.
    assert gate.decide(_status(state={"players": 2}, is_over=True))[0] == "proceed"


def test_idle_rig_proceeds():
    assert gate.decide(_status())[0] == "proceed"


def test_unreachable_status_proceeds():
    # A dead trainer must not block its own fix.
    assert gate.decide(None)[0] == "proceed"


@pytest.mark.parametrize("garbage", ["oops", 17, ["state"], b"{}"])
def test_non_dict_status_proceeds(garbage):
    assert gate.decide(garbage)[0] == "proceed"


def test_malformed_online_field_proceeds():
    # online must be POSITIVE evidence; a string/None there is not a bound match.
    assert gate.decide({"state": None, "online": "yes"})[0] == "proceed"


# ---- safe_moment(): after the defer cap, wait for a moment between visits -------------------
# (a match): the cap (2850 s >= 2700 s, counted across two back-to-back
# matches) upgraded with two darts held; the trainer restarted 1 s after dart 3, the pull
# happened while it was down, and the match stalled. Past the cap the gate no longer upgrades
# "anyway": it waits for a moment nobody is throwing on this board — but only for a short
# second cap, so an update still always lands.

def _online(is_my_turn=False, bull=None, **extra):
    return {"bound": True, "match_id": "m1", "is_my_turn": is_my_turn, "bull": bull, **extra}


def test_mid_visit_in_an_online_match_is_not_a_safe_moment():
    st = _status(state={"p": 2}, online=_online(is_my_turn=True), held=[{}, {}], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is False


def test_the_hub_rotated_at_dart_three_but_the_darts_are_still_in_is_not_safe():
    # The hub moves the turn on at dart 3; this board's visit is not over until its pull.
    st = _status(state={"p": 2}, online=_online(is_my_turn=False), held=[], throw_in_visit=3)
    assert gate.safe_moment(st)[0] is False
    st = _status(state={"p": 2}, online=_online(is_my_turn=False), held=[{}, {}, {}], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is False


def test_a_pull_owed_or_the_bull_off_is_not_safe():
    st = _status(state={"p": 2}, online=_online(), held=[], throw_in_visit=0, pull_owed=True)
    assert gate.safe_moment(st)[0] is False
    st = _status(state={"p": 2}, online=_online(bull={"round": 1}), held=[], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is False


def test_an_unknown_turn_is_not_safe():
    st = _status(state={"p": 2}, online=_online(is_my_turn=None), held=[], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is False


def test_darts_parked_in_the_opponents_pull_window_are_not_safe():
    # Thrown early, parked on this board until the turn comes back: a restart loses them.
    st = _status(state={"p": 2}, online=_online(is_my_turn=False, pending_early=1),
                 held=[], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is False


def test_an_unknown_turn_after_the_match_is_over_is_safe():
    st = _status(state={"p": 2}, online=_online(is_my_turn=None, hub_status="done"),
                 held=[], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is True
    st = _status(state={"p": 2}, online=_online(is_my_turn=None, hub_status="live"),
                 held=[], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is False


def test_the_opponents_turn_with_nothing_of_ours_in_the_board_is_safe():
    st = _status(state={"p": 2}, online=_online(is_my_turn=False), held=[], throw_in_visit=0)
    assert gate.safe_moment(st)[0] is True


def test_between_matches_and_a_dead_trainer_are_safe():
    assert gate.safe_moment(_status())[0] is True
    assert gate.safe_moment(None)[0] is True
    assert gate.safe_moment("garbage")[0] is True


def test_a_local_game_between_visits_is_safe_and_mid_visit_is_not():
    assert gate.safe_moment(_status(state={"p": 1}, held=[], throw_in_visit=0))[0] is True
    assert gate.safe_moment(_status(state={"p": 1}, held=[{}], throw_in_visit=0))[0] is False


def test_main_after_cap_defers_mid_visit_and_proceeds_between_visits(monkeypatch):
    mid = _status(state={"p": 2}, online=_online(is_my_turn=True), held=[{}], throw_in_visit=0)
    monkeypatch.setattr(gate, "probe", lambda port, timeout_s=3.0: mid)
    assert gate.main(["--after-cap"]) == 1
    between = _status(state={"p": 2}, online=_online(is_my_turn=False), held=[], throw_in_visit=0)
    monkeypatch.setattr(gate, "probe", lambda port, timeout_s=3.0: between)
    assert gate.main(["--after-cap"]) == 0
    assert gate.main([]) == 1, "before the cap a bound match still defers"


def test_wrapper_waits_for_a_safe_moment_past_the_cap_but_only_for_a_bounded_time():
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    assert "--after-cap" in sh
    assert "DT_UPDATE_SAFE_CAP_S" in sh, "the wait for a safe moment has its own hard cap"
    assert "SAFE MOMENT CAP REACHED" in sh


@pytest.mark.parametrize("bad", ["", "abc", "0", "-5", "1.5", "30s"])
def test_a_bad_tunable_falls_back_to_its_default(tmp_path, bad):
    """A bad env value must not make a hot loop (poll 0) or skip a cap (cap 0 / garbage)."""
    import subprocess
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    start = sh.index("# --- tunables ---")
    end = sh.index("# --- end tunables ---")
    block = sh[start:end]
    probe = block + 'echo "$CAP $POLL $SAFE_CAP $SAFE_POLL"\n'
    env = {"PATH": "/usr/bin:/bin", "DT_UPDATE_DEFER_CAP_S": bad, "DT_UPDATE_DEFER_POLL_S": bad,
           "DT_UPDATE_SAFE_CAP_S": bad, "DT_UPDATE_SAFE_POLL_S": bad}
    out = subprocess.run(["sh", "-c", probe], env=env, capture_output=True, text=True,
                         timeout=10).stdout.split()
    assert out == ["2700", "30", "600", "5"]
    env = {"PATH": "/usr/bin:/bin", "DT_UPDATE_DEFER_CAP_S": "60", "DT_UPDATE_DEFER_POLL_S": "7",
           "DT_UPDATE_SAFE_CAP_S": "120", "DT_UPDATE_SAFE_POLL_S": "2"}
    out = subprocess.run(["sh", "-c", probe], env=env, capture_output=True, text=True,
                         timeout=10).stdout.split()
    assert out == ["60", "7", "120", "2"], "a good value is kept"


# ---- probe(): the HTTP half -------------------------------------------------------------------

def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _serve(payload: bytes, code=200):
    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, format, *args):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_probe_reads_a_live_status():
    srv = _serve(json.dumps(_status(state={"p": 1})).encode())
    try:
        st = gate.probe(srv.server_address[1], timeout_s=3)
        assert isinstance(st, dict) and st["state"] == {"p": 1}
        assert gate.decide(st)[0] == "defer"
    finally:
        srv.shutdown()


def test_probe_connection_refused_is_none():
    assert gate.probe(_free_port(), timeout_s=0.5) is None


def test_probe_bad_json_is_none():
    srv = _serve(b"<html>not json</html>")
    try:
        assert gate.probe(srv.server_address[1], timeout_s=3) is None
    finally:
        srv.shutdown()


def test_probe_http_error_is_none():
    srv = _serve(b"{}", code=500)
    try:
        assert gate.probe(srv.server_address[1], timeout_s=3) is None
    finally:
        srv.shutdown()


# ---- main(): the wrapper contract (exit 0 proceed / 1 defer) ----------------------------------

def test_main_exit_codes(monkeypatch, capsys):
    monkeypatch.setattr(gate, "probe", lambda port, timeout_s=3.0: _status(state={"p": 1}))
    assert gate.main(["--port", "8788"]) == 1
    monkeypatch.setattr(gate, "probe", lambda port, timeout_s=3.0: None)
    assert gate.main([]) == 0


# ---- packaging: the guard must actually SHIP -------------------------------------------------

@pytest.mark.parametrize("manifest", ["nfpm.yaml", "nfpm-offline.yaml"])
def test_debs_ship_the_gate_wrapper_and_units(manifest):
    """The guard only exists on a board if the package carries it."""
    text = (PKG / manifest).read_text()
    for dst in ("/usr/bin/ocd-core-autoupdate",
                "/usr/lib/ocd-core/autoupdate_gate.py",
                "/usr/lib/systemd/system/ocd-core-autoupdate.service",
                "/usr/lib/systemd/system/ocd-core-autoupdate.timer"):
        assert "dst: %s" % dst in text, "%s must ship %s" % (manifest, dst)


def test_pi_build_ships_the_gate_too():
    build = (PKG / "build-deb.sh").read_text()
    for f in ("ocd-core-autoupdate.sh", "autoupdate_gate.py",
              "ocd-core-autoupdate.service", "ocd-core-autoupdate.timer"):
        assert f in build, "build-deb.sh must install %s" % f


def test_configured_port_reads_config_env_with_env_and_flag_precedence(tmp_path, monkeypatch):
    cfg = tmp_path / "config.env"
    cfg.write_text('# comment\nDT_RIG_ID="r1"\nDT_PORT="9876"\n')
    monkeypatch.delenv("DT_PORT", raising=False)
    assert gate._configured_port(str(cfg)) == "9876"

    seen = []
    monkeypatch.setattr(gate, "DEFAULT_CONFIG_ENV", str(cfg))
    monkeypatch.setattr(gate, "probe", lambda port, timeout_s=3.0: (seen.append(port) or None))
    assert gate.main([]) == 0
    assert seen[-1] == 9876

    monkeypatch.setenv("DT_PORT", "9111")
    assert gate.main([]) == 0
    assert seen[-1] == 9111

    assert gate.main(["--port", "9222"]) == 0
    assert seen[-1] == 9222

    monkeypatch.delenv("DT_PORT", raising=False)
    assert gate._configured_port(str(tmp_path / "missing.env")) == "8788"


def test_the_gate_reads_the_one_settings_file():
    assert gate.DEFAULT_CONFIG_ENV == "/etc/ocd-core/config.env"
    paths = [name for name in vars(gate) if name.startswith("DEFAULT_")]
    assert paths == ["DEFAULT_CONFIG_ENV"], "a second file is a second place a port can hide"


def test_wrapper_never_wedges_and_stays_capped():
    """Two lines the wrapper must never lose: the hard cap (a deferred update must not become a
    never-update) and treating a crashed gate as proceed (never wedge on our own guard)."""
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    assert "DT_UPDATE_DEFER_CAP_S" in sh
    assert "DEFER CAP REACHED" in sh
    assert '[ "$rc" -ne 1 ]' in sh, "only exit 1 defers; 0 and crashes (>=2) both proceed"


def test_wrapper_default_is_ocd_core_and_drop_ins_can_install():
    """The base is ocd-core, with no second name to fall back to: apt installs its Depends
    with it. --only-upgrade stays off so a drop-in can newly install a package the board
    does not have yet."""
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    assert "\nBOARD=ocd-core\n" in sh and "BASE=${DT_AUTOUPDATE_PKGS:-$BOARD}\n" in sh
    assert len(re.findall(r"^\s*BASE=", sh, re.M)) == 1
    assert re.findall(r"apt-cache policy (\S+)", sh) == ['"$p"'], "apt is asked about the list only"
    assert "ocd-core-deps" not in sh
    assert "DROP=${DT_AUTOUPDATE_D:-/etc/ocd-core/autoupdate.d}\n" in sh
    assert "*.list" in sh
    assert "GATE=/usr/lib/ocd-core/autoupdate_gate.py\n" in sh
    install_cmds = [
        l for l in sh.splitlines()
        if "apt-get" in l and "install" in l and not l.lstrip().startswith("#")
        and "log " not in l
    ]
    assert len(install_cmds) == 2, install_cmds
    assert any("-s install" in l for l in install_cmds)
    for l in install_cmds:
        assert "--only-upgrade" not in l, l


def test_wrapper_refreshes_only_the_ocdarts_list():
    """The rest of the system's sources are not this timer's business."""
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    assert "LIST=/etc/apt/sources.list.d/ocdarts.list\n" in sh
    assert re.findall(r"sources\.list\.d/(\S+)", sh) == ["ocdarts.list"]
    update = sh[sh.index("apt-get update"):sh.index("will try with the stale list")]
    assert '-o Dir::Etc::SourceList="$LIST"' in update
    assert '-o Dir::Etc::SourceParts="/dev/null"' in update


def test_timer_units_are_not_enabled_by_postinst():
    """Following a channel stays a deliberate act; postinst only puts it back where the other build
    of the board had it on a moment ago."""
    code = [l.strip() for l in (PKG / "postinst.sh").read_text().splitlines() if not l.lstrip().startswith("#")]
    named = [i for i, l in enumerate(code) if "ocd-core-autoupdate" in l]
    assert [code[i] for i in named] == [
        "ocd-core-autoupdate.timer) systemctl enable --now ocd-core-autoupdate.timer 2>/dev/null || true ;;"]
    assert code.index("swapped=1") < named[0] < code.index('done < "$note"')


_WRAPPER_LOG = []
# An edited settings file stays as it is, without a question: nobody is there to answer one, and
# dpkg then stops with the package unpacked and not set up.
INSTALL = "install -y -o Dpkg::Options::=--force-confold "


def _run_wrapper(tmp_path, candidates, dropin=None, pkgs=None, holds=(), pending=False, installed="ocd-core",
                 removed=()):
    """Run the wrapper with stub apt binaries and an isolated drop-in directory.
    `installed`: the package names on the board, split at spaces. `removed`: names that only left
    their settings behind.
    `pending`: the simulated install reports something to do, so the real one follows."""
    import os
    import subprocess
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "apt-cache").write_text(
        '#!/bin/sh\ncase "$2" in\n  %s)\n'
        '    printf "%%s:\\n  Installed: 1.0\\n  Candidate: 1.1-1+trixie\\n" "$2";;\n'
        '  *)\n'
        '    printf "%%s:\\n  Installed: (none)\\n  Candidate: (none)\\n" "$2";;\n'
        'esac\nexit 0\n' % "|".join(candidates))
    (bin_ / "apt-get").write_text(
        '#!/bin/sh\necho "$@" >> "%s"\n'
        'if [ "$1" = -s ] && [ -n "$PENDING" ]; then echo "Inst ocd-core (1.1)"; fi\nexit 0\n'
        % (tmp_path / "asked"))
    (bin_ / "systemctl").write_text("#!/bin/sh\nexit 3\n")
    hold_text = "".join("%s\\n" % name for name in holds)
    (bin_ / "apt-mark").write_text("#!/bin/sh\nprintf '%s'\nexit 0\n" % hold_text)
    states = {name: "install ok installed" for name in installed.split()}
    states.update((name, "deinstall ok config-files") for name in removed)
    (bin_ / "dpkg-query").write_text(
        '#!/bin/sh\nfor p in "$@"; do\n  case "$p" in\n%s  esac\ndone\nexit 1\n'
        % "".join('    %s) echo "%s"; exit 0;;\n' % item for item in states.items()))
    for f in bin_.iterdir():
        f.chmod(0o755)
    drop = tmp_path / "autoupdate.d"
    drop.mkdir()
    if dropin is not None:
        (drop / "extra.list").write_text(dropin)
    env = dict(os.environ, PATH="%s:%s" % (bin_, os.environ["PATH"]), DT_AUTOUPDATE_D=str(drop))
    env.pop("DT_AUTOUPDATE_PKGS", None)
    env["PENDING"] = "1" if pending else ""
    if pkgs is not None:
        env["DT_AUTOUPDATE_PKGS"] = pkgs
    ran = subprocess.run(["sh", str(PKG / "ocd-core-autoupdate.sh")], env=env,
                         check=False, timeout=20, capture_output=True, text=True)
    asked = tmp_path / "asked"
    text = asked.read_text() if asked.exists() else ""
    _WRAPPER_LOG.clear()
    _WRAPPER_LOG.append(ran.stdout + ran.stderr)
    return text


def _sim_line(asked):
    lines = [l for l in asked.splitlines() if l.startswith("-s install ")]
    assert len(lines) == 1, asked
    return lines[0]


def test_wrapper_without_a_drop_in_installs_ocd_core_only(tmp_path):
    asked = _run_wrapper(tmp_path, ["ocd-core", "board-online"], pending=True)
    assert _sim_line(asked) == "-s install ocd-core"
    assert "board-online" not in asked
    assert asked.splitlines()[-1] == INSTALL + "ocd-core"
    assert "upgrade complete" in _WRAPPER_LOG[0]


def test_wrapper_does_nothing_when_the_list_does_not_carry_ocd_core(tmp_path):
    """No other name stands in for the base package."""
    asked = _run_wrapper(tmp_path, ["board-online"])
    assert "install" not in asked.replace("List-Cleanup", "")


def test_wrapper_drop_in_names_are_installed_in_order_after_ocd_core(tmp_path):
    """A board whose drop-ins name add-ons and voice packs installs all of them, in that
    order, after ocd-core."""
    names = [
        "board-online", "board-mascot", "dart-trainer-voice-ljspeech",
        "dart-trainer-voice-thorsten", "dart-trainer-voices-v2",
    ]
    asked = _run_wrapper(tmp_path, ["ocd-core", *names], dropin="\n".join(names) + "\n")
    assert _sim_line(asked) == "-s install ocd-core " + " ".join(names)


def test_a_package_the_repo_does_not_carry_does_not_stop_the_others(tmp_path):
    """An unknown name must be dropped before `apt-get -s install`, or one
    missing deb makes the wrapper treat the whole day as a no-op."""
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    assert sh.index('apt-cache policy "$p"') < sh.index("apt-get -s install $PKGS")
    asked = _run_wrapper(
        tmp_path,
        ["ocd-core", "board-online"],
        dropin="board-online\ndart-trainer-voice-thorsten\n",
    )
    assert _sim_line(asked) == "-s install ocd-core board-online"
    assert "voice" not in asked


def test_a_drop_in_ignores_comments_and_hostile_tokens(tmp_path):
    drop = "# $(echo pwned)\n$(echo pwned)\n../../etc/passwd\nboard-online\nnot a name\n"
    asked = _run_wrapper(tmp_path, ["ocd-core", "board-online"], dropin=drop)
    assert _sim_line(asked) == "-s install ocd-core board-online"
    assert "pwned" not in asked
    assert "passwd" not in asked


def test_pkgs_replaces_the_base_and_drop_ins_still_append(tmp_path):
    asked = _run_wrapper(
        tmp_path,
        ["other-base", "board-online"],
        dropin="board-online\n",
        pkgs="other-base",
    )
    assert _sim_line(asked) == "-s install other-base board-online"
    assert "ocd-core" not in asked


def test_a_held_ocd_core_leaves_every_package_alone(tmp_path):
    asked = _run_wrapper(tmp_path, ["ocd-core", "board-online"], dropin="board-online\n",
                         holds=("ocd-core",))
    assert "install" not in asked.replace("List-Cleanup", "")
    assert "held ocd-core" in _WRAPPER_LOG[0]
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    assert '| grep -qxF "$BOARD"; then' in sh


def test_a_board_with_the_offline_build_keeps_it(tmp_path):
    """The two builds replace each other: asking for ocd-core would take the offline one away."""
    asked = _run_wrapper(tmp_path, ["ocd-core", "ocd-core-offline", "board-online"],
                         dropin="board-online\n", installed="ocd-core-offline", pending=True)
    assert _sim_line(asked) == "-s install ocd-core-offline board-online"
    assert asked.splitlines()[-1] == INSTALL + "ocd-core-offline board-online"


def test_a_held_offline_build_leaves_every_package_alone(tmp_path):
    asked = _run_wrapper(tmp_path, ["ocd-core-offline", "board-online"], dropin="board-online\n",
                         holds=("ocd-core-offline",), installed="ocd-core-offline")
    assert "install" not in asked.replace("List-Cleanup", "")
    assert "held ocd-core-offline" in _WRAPPER_LOG[0]


def test_a_held_add_on_stays_and_does_not_stop_the_update(tmp_path):
    """apt refuses the whole install when it is asked, unattended, for a held package by name."""
    asked = _run_wrapper(tmp_path, ["ocd-core", "board-online", "ocd-wled"], dropin="board-online\n",
                         holds=("board-online", "ocd-wled"), installed="ocd-core ocd-wled")
    assert _sim_line(asked) == "-s install ocd-core"


OPTIONAL = ("ocd-dartswitch", "ocd-sfx", "ocd-wled")


def test_our_optional_packages_follow_when_the_board_has_them(tmp_path):
    asked = _run_wrapper(tmp_path, ["ocd-core", *OPTIONAL], installed="ocd-core " + " ".join(OPTIONAL),
                         pending=True)
    assert _sim_line(asked) == "-s install ocd-core " + " ".join(OPTIONAL)
    assert asked.splitlines()[-1] == INSTALL + "ocd-core " + " ".join(OPTIONAL)


@pytest.mark.parametrize("has", OPTIONAL)
def test_an_optional_package_the_board_does_not_have_is_not_added(tmp_path, has):
    """Never installed, or removed with its settings left behind: both stay away."""
    gone = OPTIONAL[OPTIONAL.index(has) - 1]
    asked = _run_wrapper(tmp_path, ["ocd-core", *OPTIONAL], installed="ocd-core " + has, removed=(gone,))
    assert _sim_line(asked) == "-s install ocd-core " + has


def test_an_optional_package_a_drop_in_also_names_is_asked_for_once(tmp_path):
    asked = _run_wrapper(tmp_path, ["ocd-core", "ocd-sfx"], dropin="ocd-sfx\n",
                         installed="ocd-core ocd-sfx")
    assert _sim_line(asked) == "-s install ocd-core ocd-sfx"


def test_the_updater_names_the_optional_packages_once():
    sh = (PKG / "ocd-core-autoupdate.sh").read_text()
    line = re.search(r'^OPTIONAL="([^"]+)"$', sh, re.M)
    assert line and tuple(line.group(1).split()) == OPTIONAL
