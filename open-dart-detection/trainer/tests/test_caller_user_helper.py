"""caller-user: enable or disable one user unit, and refuse before systemctl.

Fakes for getent, loginctl and systemctl are prepended to PATH. The real
binaries are not used.
"""
import os
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "packaging" / "ocd-core"
HELPER = PKG / "caller-user"

GRANT = (
    "opendarts ALL=(root) NOPASSWD: "
    "/usr/lib/ocd-core/caller-user enable *, "
    "/usr/lib/ocd-core/caller-user disable *"
)
AUTODARTS = (
    "opendarts ALL=(root) NOPASSWD: "
    "/usr/lib/ocd-core/autodarts-ctl start, "
    "/usr/lib/ocd-core/autodarts-ctl stop, "
    "/usr/bin/systemctl start autodarts, "
    "/usr/bin/systemctl stop autodarts, "
    "/usr/bin/systemctl restart autodarts, "
    "/usr/bin/systemctl reset-failed autodarts"
)


def _q(path):
    return "'" + str(path).replace("'", "'\\''") + "'"


def _write(path, body):
    path.write_text(body)
    path.chmod(0o755)


def _env(tmp_path, users, rows=None):
    bindir = tmp_path / "bin"
    logdir = tmp_path / "log"
    bindir.mkdir()
    logdir.mkdir()
    for name in ("getent", "systemctl", "loginctl", "seq",
                 "systemctl.args", "loginctl.args"):
        (logdir / name).write_text("")
    _write(bindir / "getent", _getent(logdir, users, rows or {}))
    _write(bindir / "systemctl", _logger("systemctl", logdir))
    _write(bindir / "loginctl", _logger("loginctl", logdir))
    env = os.environ.copy()
    env["PATH"] = str(bindir) + os.pathsep + env.get("PATH", "")
    return env, logdir


def _getent(logdir, users, rows):
    log = _q(logdir / "getent")
    lines = [
        "#!/bin/sh",
        "printf '%s\\n' \"$*\" >> " + log,
        'if [ "${1:-}" != "passwd" ] || [ -z "${2:-}" ]; then',
        "  exit 2",
        "fi",
        'case "$2" in',
    ]
    for key, line in rows.items():
        safe = key.replace("'", "'\\''")
        escaped = line.replace("'", "'\\''")
        lines.append("  '%s') printf '%%s\\n' '%s'; exit 0 ;;" % (safe, escaped))
    for name, uid in users.items():
        safe = name.replace("'", "'\\''")
        lines.append(
            "  '%s') printf '%%s:x:%%s:0:::\\n' \"$2\" '%s'; exit 0 ;;" % (safe, uid))
    lines += ["  *) exit 2 ;;", "esac", ""]
    return "\n".join(lines)


def _logger(cmd, logdir):
    log = _q(logdir / cmd)
    args = _q(logdir / (cmd + ".args"))
    seq = _q(logdir / "seq")
    return "\n".join([
        "#!/bin/sh",
        "printf '%s\\n' \"$*\" >> " + log,
        "printf '%s\\n' \"" + cmd + " $*\" >> " + seq,
        'for a in "$@"; do',
        "  printf '%s\\n' \"$a\" >> " + args,
        "done",
        "exit 0",
        "",
    ])


def _run(args, env):
    return subprocess.run([str(HELPER), *args], env=env, capture_output=True, text=True)


def _logs(logdir):
    return (
        (logdir / "systemctl").read_text(),
        (logdir / "loginctl").read_text(),
        (logdir / "getent").read_text(),
        (logdir / "seq").read_text(),
    )


def test_sudoers_keeps_the_autodarts_line_and_adds_only_caller_user():
    text = (PKG / "sudoers").read_text()
    assert AUTODARTS in text.splitlines()
    assert GRANT in text.splitlines()
    caller_lines = [ln for ln in text.splitlines() if "caller-user" in ln and not ln.startswith("#")]
    assert caller_lines == [GRANT]


def test_both_packages_ship_the_user_unit_and_the_helper():
    for name in ("nfpm.yaml", "nfpm-offline.yaml"):
        text = (PKG / name).read_text()
        unit = text.index("src: packaging/ocd-core/ocd-core-caller.service")
        unit_win = text[unit:unit + 280]
        assert "dst: /usr/lib/systemd/user/ocd-core-caller.service" in unit_win
        assert "mode: 0644" in unit_win
        helper = text.index("src: packaging/ocd-core/caller-user")
        helper_win = text[helper:helper + 220]
        assert "dst: /usr/lib/ocd-core/caller-user" in helper_win
        assert "mode: 0755" in helper_win


def test_user_unit_has_no_user_line_and_enables_for_a_user_session():
    unit = (PKG / "ocd-core-caller.service").read_text()
    assert not re.search(r"(?m)^User\s*=", unit)
    assert "ExecStart=/usr/bin/python3 -m trainer.caller.player" in unit
    assert "Environment=PYTHONPATH=/opt/ocd-core\n" in unit
    assert "Restart=always" in unit
    assert "WantedBy=default.target" in unit
    assert "WorkingDirectory=/opt/ocd-core" in unit
    assert "EnvironmentFile=-/etc/ocd-core/port.env" in unit
    assert "EnvironmentFile=-/etc/ocd-core/config.env" not in unit


def test_helper_does_not_eval_the_user():
    text = HELPER.read_text()
    assert text.startswith("#!/bin/sh\n")
    assert "eval" not in text
    assert "sh -c" not in text


def test_bad_usage_does_not_call_getent_or_systemctl(tmp_path):
    env, logdir = _env(tmp_path, {"u": "1000"})
    for args in ([], ["enable"], ["disable"], ["nope", "u"], ["enable", "u", "extra"]):
        result = _run(args, env)
        assert result.returncode != 0, args
    systemctl, loginctl, getent, seq = _logs(logdir)
    assert systemctl == ""
    assert loginctl == ""
    assert getent == ""
    assert seq == ""


def test_refused_users_do_not_reach_loginctl_or_systemctl(tmp_path):
    env, logdir = _env(tmp_path, {
        "root": "0",
        "low": "999",
        "opendarts": "1000",
        "nobody": "65534",
        "u": "1000",
    })
    for args in (["enable", "root"], ["enable", "low"], ["enable", "nosuch"],
                 ["enable", "opendarts"], ["enable", "nobody"], ["disable", "root"]):
        result = _run(args, env)
        assert result.returncode != 0, args
    systemctl, loginctl, _getent, seq = _logs(logdir)
    assert systemctl == ""
    assert loginctl == ""
    assert seq == ""


def test_enable_lingers_then_starts_the_user_unit(tmp_path):
    env, logdir = _env(tmp_path, {"u": "1000"})
    result = _run(["enable", "u"], env)
    assert result.returncode == 0, result.stderr
    assert (logdir / "loginctl").read_text() == "enable-linger u\n"
    assert (logdir / "systemctl").read_text() == (
        "--user -M u@ enable --now ocd-core-caller.service\n")
    assert (logdir / "loginctl.args").read_text().splitlines() == ["enable-linger", "u"]
    assert (logdir / "systemctl.args").read_text().splitlines() == [
        "--user", "-M", "u@", "enable", "--now", "ocd-core-caller.service"]
    assert (logdir / "seq").read_text().splitlines() == [
        "loginctl enable-linger u",
        "systemctl --user -M u@ enable --now ocd-core-caller.service",
    ]


def test_enable_quotes_a_user_name_as_one_argument(tmp_path):
    env, logdir = _env(tmp_path, {"a b": "1000"})
    result = _run(["enable", "a b"], env)
    assert result.returncode == 0, result.stderr
    assert (logdir / "loginctl.args").read_text().splitlines() == ["enable-linger", "a b"]
    assert (logdir / "systemctl.args").read_text().splitlines() == [
        "--user", "-M", "a b@", "enable", "--now", "ocd-core-caller.service"]


def test_disable_stops_the_unit_and_does_not_touch_linger(tmp_path):
    env, logdir = _env(tmp_path, {"u": "1000"})
    result = _run(["disable", "u"], env)
    assert result.returncode == 0, result.stderr
    assert (logdir / "systemctl").read_text() == (
        "--user -M u@ disable --now ocd-core-caller.service\n")
    assert (logdir / "loginctl").read_text() == ""
    assert (logdir / "seq").read_text().splitlines() == [
        "systemctl --user -M u@ disable --now ocd-core-caller.service",
    ]


def test_a_uid_lookup_is_not_that_users_name(tmp_path):
    """getent passwd 1000 is the account for uid 1000. Its name is not 1000."""
    env, logdir = _env(tmp_path, {}, rows={"1000": "alice:x:1000:1000:::"})
    result = _run(["enable", "1000"], env)
    assert result.returncode != 0
    systemctl, loginctl, getent, seq = _logs(logdir)
    assert systemctl == ""
    assert loginctl == ""
    assert seq == ""
    assert "passwd 1000" in getent


def test_upgrade_reloads_the_user_player_and_remove_stops_it():
    """try-restart is a no-op when the unit is down. prerm must not stop it on upgrade,
    or postinst cannot bring the new code up. Remove is the only time it is disabled."""
    post = (PKG / "postinst.sh").read_text()
    code = "\n".join(line for line in post.splitlines() if not line.lstrip().startswith("#"))
    assert "try-restart ocd-core-caller.service" in code
    assert 'systemctl --user -M "$user@" daemon-reload' in code
    assert "disable --now ocd-core-caller.service" not in code
    assert "stop ocd-core-caller" not in code

    prerm = (PKG / "prerm.sh").read_text()
    before, body, after = _remove_branch(prerm)
    assert "disable --now ocd-core-caller.service" in body
    assert [line.strip() for line in before.splitlines() if "ocd-core-caller" in line] == [
        'if systemctl --user -M "$user@" is-enabled --quiet ocd-core-caller.service 2>/dev/null; then']
    assert "ocd-core-caller" not in after
    assert "systemctl stop ocd-core" in before


def _remove_branch(text):
    marker = 'if [ "$1" = "remove" ]; then'
    start = text.rindex(marker)                # the first one only notes what is on
    depth = 0
    i = start
    while i < len(text):
        line_end = text.find("\n", i)
        if line_end == -1:
            line_end = len(text)
        line = text[i:line_end].strip()
        if line.startswith("if ") or line == "if":
            depth += 1
        elif line == "fi" or line.startswith("fi ") or line.startswith("fi;"):
            depth -= 1
            if depth == 0:
                return text[:start], text[start:line_end], text[line_end:]
        i = line_end + 1
    raise AssertionError("remove branch has no fi")


def test_a_non_integer_uid_is_refused(tmp_path):
    env, logdir = _env(tmp_path, {"weird": "abc"})
    result = _run(["enable", "weird"], env)
    assert result.returncode != 0
    systemctl, loginctl, getent, seq = _logs(logdir)
    assert systemctl == ""
    assert loginctl == ""
    assert seq == ""
    assert "passwd weird" in getent
