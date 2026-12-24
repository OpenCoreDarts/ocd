"""Shutting the board down asks the trainer when an admin PIN is set.

No PIN: the switch does what it does today, even if the trainer is down. A PIN: the presented
admin token has to be one the trainer still accepts. A refusal is 403, never 409 (409 is
"busy" to the tablet). The trainer being down while a PIN is set does not power the board off.
"""
import json as _json

from ocd_dartswitch import switch


def _power(body, deps=None, content_type="application/json", headers=None):
    ran, later = [], []
    d = {"run": ran.append, "later": later.append, "switch_lock": __import__("threading").Lock()}
    d.update(deps or {})
    code, _ctype, out = switch.route(
        "POST", "/api/power", body, d, content_type=content_type, headers=headers)
    return code, _json.loads(out), ran, later


def test_power_with_no_pin_still_answers_and_does_not_ask_the_trainer():
    asked = []

    def power_ok(token):
        asked.append(token)
        raise AssertionError("an open board must not ask")

    code, out, ran, later = _power(
        b'{"action":"shutdown"}',
        {"pin_protected": lambda: False, "power_ok": power_ok})
    assert code == 202 and out == {"power": "shutdown"}
    assert asked == [] and ran == []
    later[0]()
    assert ran == [["sudo", "/usr/bin/systemctl", "poweroff"]]


def test_power_on_a_pin_board_refuses_without_a_live_admin_token():
    def power_ok(_token):
        return False

    code, out, ran, later = _power(
        b'{"action":"restart"}',
        {"pin_protected": lambda: True, "power_ok": power_ok},
        headers={"host": "127.0.0.1", "x-ocd-admin": "dead"})
    assert code == 403 and out["code"] == "admin_pin"
    assert later == [] and ran == []
    assert code != 409


def test_power_on_a_pin_board_runs_when_the_trainer_accepts_the_token():
    seen = []

    def power_ok(token):
        seen.append(token)
        return token == "live"

    code, out, ran, later = _power(
        b'{"action":"shutdown"}',
        {"pin_protected": lambda: True, "power_ok": power_ok},
        headers={"host": "127.0.0.1", "x-ocd-admin": "live"})
    assert code == 202 and out == {"power": "shutdown"}
    assert seen == ["live"] and ran == []
    later[0]()
    assert ran == [["sudo", "/usr/bin/systemctl", "poweroff"]]


def test_a_pin_board_does_not_power_off_when_the_trainer_cannot_be_asked():
    def power_ok(_token):
        raise OSError("trainer down")

    code, out, _ran, later = _power(
        b'{"action":"shutdown"}',
        {"pin_protected": lambda: True, "power_ok": power_ok},
        headers={"host": "127.0.0.1", "x-ocd-admin": "live"})
    assert code == 403 and out["code"] == "admin_pin"
    assert later == []


def test_a_pin_in_the_admins_file_is_what_makes_the_board_protected(tmp_path):
    path = tmp_path / "admins.json"
    path.write_text(_json.dumps({"admins": [{"npub": "npub1x", "pin": {"alg": "scrypt"}}]}))
    code, out, _ran, later = _power(
        b'{"action":"restart"}', {"admins_path": str(path)})
    assert code == 403 and out["code"] == "admin_pin"
    assert later == []
    open_path = tmp_path / "open.json"
    open_path.write_text(_json.dumps({"admins": [{"npub": "npub1x", "pin": None}]}))
    code, out, _ran, later = _power(
        b'{"action":"restart"}', {"admins_path": str(open_path)})
    assert code == 202 and out == {"power": "restart"}
    assert len(later) == 1


def test_a_pin_is_an_alternative_to_the_admin_token_and_a_wrong_one_does_not_power_off():
    seen = []

    def power_pin(pin):
        seen.append(pin)
        return ("wrong", 0)

    code, out, ran, later = _power(
        b'{"action":"shutdown","pin":"1357"}',
        {"pin_protected": lambda: True, "power_pin": power_pin})
    assert code == 403
    assert out == {"error": "Wrong PIN. Try again.", "code": "wrong_pin", "seconds": 0}
    assert "1357" not in _json.dumps(out)
    assert seen == ["1357"] and later == [] and ran == []


def test_the_right_pin_powers_the_board_off_without_an_admin_token():
    def power_pin(pin):
        return ("ok", 0) if pin == "2580" else ("wrong", 0)

    code, out, ran, later = _power(
        b'{"action":"restart","pin":"2580"}',
        {"pin_protected": lambda: True, "power_pin": power_pin})
    assert code == 202 and out == {"power": "restart"}
    assert ran == []
    later[0]()
    assert ran == [["sudo", "/usr/bin/systemctl", "reboot"]]


def test_a_lockout_wait_is_refused_with_the_seconds_and_the_same_shape():
    code, out, _ran, later = _power(
        b'{"action":"shutdown","pin":"2580"}',
        {"pin_protected": lambda: True, "power_pin": lambda _pin: ("wait", 45)})
    assert code == 403 and later == []
    assert out == {
        "error": "Wrong PIN. Try again in 45 seconds.", "code": "wait", "seconds": 45}


def test_a_pin_board_that_cannot_be_asked_stays_up_when_a_pin_is_offered():
    def power_pin(_pin):
        raise OSError("trainer down")

    code, out, _ran, later = _power(
        b'{"action":"shutdown","pin":"2580"}',
        {"pin_protected": lambda: True, "power_pin": power_pin})
    assert code == 403 and out["code"] == "admin_pin" and out["seconds"] == 0
    assert "2580" not in _json.dumps(out)
    assert later == []


def test_an_open_board_does_not_ask_about_a_pin():
    def power_pin(_pin):
        raise AssertionError("an open board must not ask")

    code, out, ran, later = _power(
        b'{"action":"shutdown","pin":"2580"}',
        {"pin_protected": lambda: False, "power_pin": power_pin})
    assert code == 202 and out == {"power": "shutdown"}
    assert ran == []
    later[0]()
    assert ran == [["sudo", "/usr/bin/systemctl", "poweroff"]]


def test_a_blank_pin_is_not_an_attempt():
    def power_pin(_pin):
        raise AssertionError("a blank pin is not an attempt")

    code, out, _ran, later = _power(
        b'{"action":"shutdown","pin":"   "}',
        {"pin_protected": lambda: True, "power_ok": lambda _t: False, "power_pin": power_pin})
    assert code == 403 and out["code"] == "admin_pin" and out["seconds"] == 0
    assert later == []


def test_power_refusals_share_one_shape():
    _, need, _, _ = _power(
        b'{"action":"shutdown"}',
        {"pin_protected": lambda: True, "power_ok": lambda _t: False})
    _, wrong, _, _ = _power(
        b'{"action":"shutdown","pin":"1357"}',
        {"pin_protected": lambda: True, "power_pin": lambda _p: ("wrong", 0)})
    _, waiting, _, _ = _power(
        b'{"action":"shutdown","pin":"1357"}',
        {"pin_protected": lambda: True, "power_pin": lambda _p: ("wait", 60)})
    assert set(need) == set(wrong) == set(waiting) == {"error", "code", "seconds"}
    assert need["code"] == "admin_pin" and wrong["code"] == "wrong_pin"
    assert waiting["code"] == "wait" and waiting["seconds"] == 60
    assert waiting["error"] == "Wrong PIN. Try again in 1 minute."


def _mode(body, deps=None, headers=None, active="trainer"):
    ran = []
    d = {
        "is_active": lambda u: u == ("ocd-core" if active == "trainer" else active),
        "fetch": lambda _u: {"fps": {"0": 30}, "model_version": "v1", "camera_state": "on"},
        "run": ran.append,
        "set_switching": lambda _v: None,
        "switch_lock": __import__("threading").Lock(),
    }
    d.update(deps or {})
    code, _ctype, out = switch.route(
        "POST", "/api/mode", body, d, content_type="application/json", headers=headers)
    return code, _json.loads(out), ran


def _cams(body, deps=None, headers=None):
    posted = []
    d = {
        "is_active": lambda u: u == "ocd-core",
        "fetch": lambda _u: {"fps": {"0": 30}, "model_version": "v1", "camera_state": "on"},
        "post": lambda url, payload: (posted.append((url, payload)) or (200, {"camera_state": "asleep"})),
    }
    d.update(deps or {})
    code, _ctype, out = switch.route(
        "POST", "/api/cameras", body, d, content_type="application/json", headers=headers)
    return code, _json.loads(out), posted


def test_mode_requires_admin_pin_on_pin_board():
    code, out, ran = _mode(
        b'{"mode":"off"}', {"pin_protected": lambda: True, "power_ok": lambda _t: False})
    assert code == 403 and out["code"] == "admin_pin" and ran == []

    code, out, ran = _mode(
        b'{"mode":"off","pin":"2580"}',
        {"pin_protected": lambda: True, "power_pin": lambda p: ("ok", 0) if p == "2580" else ("wrong", 0)})
    assert code == 200 and ran != []


def test_cameras_stay_open_on_a_pin_board():
    """POST /api/cameras matches :8788 /cameras/sleep and /cameras/wake: no PIN."""
    asked = []

    def power_ok(token):
        asked.append(token)
        raise AssertionError("camera standby must not ask for a PIN")

    def power_pin(pin):
        asked.append(pin)
        raise AssertionError("camera standby must not ask for a PIN")

    code, out, posted = _cams(
        b'{"state":"asleep"}',
        {"pin_protected": lambda: True, "power_ok": power_ok, "power_pin": power_pin})
    assert code == 200 and len(posted) == 1
    assert asked == []
    assert posted[0][0].endswith("/cameras/sleep")


def test_mode_verifies_pin_offline_when_trainer_is_down(tmp_path):
    """When switched to autodarts/off, ocd-core is stopped; an admin can still switch back with their PIN."""
    from trainer import admins as adm

    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", "2580")
    admins_path = str(tmp_path / adm.FILE)

    # Trainer down (active="autodarts"), wrong PIN -> 403 wrong_pin
    code, out, ran = _mode(
        b'{"mode":"trainer","pin":"1357"}',
        {"admins_path": admins_path, "power_pin": lambda _p: ("down", 0)},
        active="autodarts")
    assert code == 403 and out["code"] == "wrong_pin" and ran == []

    # Trainer down (active="autodarts"), right PIN -> 200 and starts trainer
    code, out, ran = _mode(
        b'{"mode":"trainer","pin":"2580"}',
        {"admins_path": admins_path, "power_pin": lambda _p: ("down", 0)},
        active="autodarts")
    assert code == 200 and ran != []


def test_offline_pin_lockout_escalates_matching_trainer(tmp_path):
    from trainer import admins as adm

    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", "2580")
    admins_path = str(tmp_path / adm.FILE)

    t = 2000.0
    for expected_wait in (60, 300, 900, 3600):
        for _ in range(4):
            assert switch._check_pin_offline(admins_path, "1357", now=t) == ("wrong", 0)
        assert switch._check_pin_offline(admins_path, "1357", now=t) == ("wait", expected_wait)
        t += expected_wait + 1
    assert switch._check_pin_offline(admins_path, "2580", now=t) == ("ok", 0)
    for _ in range(4):
        assert switch._check_pin_offline(admins_path, "1357", now=t) == ("wrong", 0)
    assert switch._check_pin_offline(admins_path, "1357", now=t) == ("wait", 60)


def test_power_verifies_pin_offline_when_trainer_is_down(tmp_path):
    """When the board is in autodarts/off mode, ocd-core is stopped; an admin can still
    shut down or restart the board using their PIN verified offline against admins.json."""
    from trainer import admins as adm

    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", "2580")
    admins_path = str(tmp_path / adm.FILE)

    for mode in ("autodarts", "off"):
        def is_active(u, m=mode):
            return u == m

        code, out, ran, later = _power(
            b'{"action":"shutdown","pin":"1357"}',
            {"admins_path": admins_path, "is_active": is_active,
             "power_pin": lambda _p: ("down", 0)})
        assert code == 403 and out["code"] == "wrong_pin" and later == [] and ran == []

        code, out, ran, later = _power(
            b'{"action":"restart","pin":"2580"}',
            {"admins_path": admins_path, "is_active": is_active,
             "power_pin": lambda _p: ("down", 0)})
        assert code == 202 and out == {"power": "restart"} and len(later) == 1
        later[0]()
        assert ran == [["sudo", "/usr/bin/systemctl", "reboot"]]


def test_hung_trainer_accepts_the_right_pin_offline(tmp_path):
    """The trainer unit is active but HTTP does not answer: a correct PIN still switches and reboots."""
    from trainer import admins as adm

    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", "2580")
    admins_path = str(tmp_path / adm.FILE)

    code, out, ran = _mode(
        b'{"mode":"off","pin":"2580"}',
        {"admins_path": admins_path, "power_pin": lambda _p: ("down", 0)},
        active="trainer")
    assert code == 200 and ran != []

    code, out, ran, later = _power(
        b'{"action":"restart","pin":"2580"}',
        {"admins_path": admins_path, "is_active": lambda u: u == "ocd-core",
         "power_pin": lambda _p: ("down", 0)})
    assert code == 202 and out == {"power": "restart"} and len(later) == 1


def test_hung_trainer_wrong_pin_is_refused_and_counted(tmp_path):
    from trainer import admins as adm

    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", "2580")
    admins_path = str(tmp_path / adm.FILE)

    code, out, ran = _mode(
        b'{"mode":"off","pin":"1357"}',
        {"admins_path": admins_path, "power_pin": lambda _p: ("down", 0)},
        active="trainer")
    assert code == 403 and out["code"] == "wrong_pin" and ran == []
    for _ in range(3):
        code, out, ran = _mode(
            b'{"mode":"off","pin":"1357"}',
            {"admins_path": admins_path, "power_pin": lambda _p: ("down", 0)},
            active="trainer")
        assert code == 403 and out["code"] == "wrong_pin"
    code, out, ran = _mode(
        b'{"mode":"off","pin":"1357"}',
        {"admins_path": admins_path, "power_pin": lambda _p: ("down", 0)},
        active="trainer")
    assert code == 403 and out["code"] == "wait" and ran == []


def test_trainer_wrong_pin_is_not_overridden_by_the_offline_check(tmp_path):
    """A trainer that answered 'wrong' stays authoritative even if admins.json would accept the PIN."""
    from trainer import admins as adm

    store = adm.Admins(str(tmp_path))
    store.write_initial("npub1owner", "Owner", "first_id")
    store.set_pin("npub1owner", "2580")
    admins_path = str(tmp_path / adm.FILE)

    code, out, ran = _mode(
        b'{"mode":"off","pin":"2580"}',
        {"admins_path": admins_path, "power_pin": lambda _p: ("wrong", 0)},
        active="trainer")
    assert code == 403 and out["code"] == "wrong_pin" and ran == []


def test_power_wait_formats_multi_minute_lockouts():
    assert switch._power_refusal("wait", 45)["error"] == "Wrong PIN. Try again in 45 seconds."
    assert switch._power_refusal("wait", 60)["error"] == "Wrong PIN. Try again in 1 minute."
    assert switch._power_refusal("wait", 300)["error"] == "Wrong PIN. Try again in 5 minutes."
    assert switch._power_refusal("wait", 900)["error"] == "Wrong PIN. Try again in 15 minutes."
    assert switch._power_refusal("wait", 3600)["error"] == "Wrong PIN. Try again in 60 minutes."


def test_verify_scrypt_rejects_non_power_of_two_and_oversized_memory():
    import base64

    salt = base64.b64encode(b"0" * 16).decode()
    h = base64.b64encode(b"1" * 32).decode()
    assert not switch._verify_scrypt("2580", {"alg": "scrypt", "n": 1025, "r": 8, "p": 1, "salt": salt, "hash": h})
    assert not switch._verify_scrypt("2580", {"alg": "scrypt", "n": 16384, "r": 16, "p": 1, "salt": salt, "hash": h})


def test_switch_blocks_dns_rebinding_host_and_cross_origin_posts(monkeypatch):
    import http.client
    import threading

    # Unit-level route() checks
    code, _, out = switch.route(
        "POST", "/api/power", b'{"action":"shutdown"}',
        {"run": lambda _c: None, "later": lambda _f: None},
        content_type="application/json",
        headers={"host": "evil.example:8090"})
    assert code == 400 and "Host" in _json.loads(out)["error"]

    code, _, out = switch.route(
        "POST", "/api/power", b'{"action":"shutdown"}',
        {"run": lambda _c: None, "later": lambda _f: None},
        content_type="application/json",
        headers={"host": "192.168.1.50:8090", "origin": "https://evil.example"})
    assert code == 403 and "Cross-origin" in _json.loads(out)["error"]

    code, _, out = switch.route(
        "POST", "/api/power", b'{"action":"shutdown"}',
        {"run": lambda _c: None, "later": lambda _f: None},
        content_type="application/json",
        headers={"host": "192.168.1.50:8090", "origin": "null"})
    assert code == 403

    # Matching local Host + Origin succeeds
    code, _, out = switch.route(
        "POST", "/api/power", b'{"action":"shutdown"}',
        {"run": lambda _c: None, "later": lambda _f: None, "pin_protected": False},
        content_type="application/json",
        headers={"host": "dartboard.local:8090", "origin": "http://dartboard.local:8090"})
    assert code == 202

    # DT_ALLOWED_HOSTS allowlists a custom hostname
    monkeypatch.setenv("DT_ALLOWED_HOSTS", "board.example.com")
    assert switch.host_allowed("board.example.com:8090")
    assert not switch.host_allowed("other.example.com:8090")
    monkeypatch.delenv("DT_ALLOWED_HOSTS")

    # End-to-end HTTP server rejects bad Host even on GET /api/mode
    srv = switch.make_server(
        0, host="127.0.0.1",
        is_active=lambda u: u == "autodarts",
        fetch=lambda _u: None,
        which=lambda: None,
        page=b"ok",
    )
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/api/mode", headers={"Host": "evil.example:%d" % port})
        assert conn.getresponse().status == 400
        conn.close()

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("POST", "/api/power", body=b'{"action":"shutdown"}',
                     headers={"Host": "127.0.0.1:%d" % port,
                              "Origin": "http://evil.example",
                              "Content-Type": "application/json"})
        assert conn.getresponse().status == 403
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


def test_malformed_or_unreadable_admins_file_fails_closed(tmp_path):
    """A missing admins.json is a fresh open board; any corrupt, malformed, or unreadable
    admins.json must fail closed as PIN-protected, and empty offline rows must never return ok."""
    assert switch._admins_have_pin(str(tmp_path / "missing.json")) is False

    corrupt = tmp_path / "corrupt.json"
    corrupt.write_text("{not valid json")
    assert switch._admins_have_pin(str(corrupt)) is True

    wrong_root = tmp_path / "list.json"
    wrong_root.write_text("[]")
    assert switch._admins_have_pin(str(wrong_root)) is True

    wrong_admins = tmp_path / "bad_admins.json"
    wrong_admins.write_text('{"admins": "nope"}')
    assert switch._admins_have_pin(str(wrong_admins)) is True

    unreadable_dir = tmp_path / "dir_not_file"
    unreadable_dir.mkdir()
    assert switch._admins_have_pin(str(unreadable_dir)) is True

    for path in (corrupt, wrong_root, wrong_admins, unreadable_dir):
        code, out, _ran, later = _power(
            b'{"action":"shutdown"}', {"admins_path": str(path)})
        assert code == 403 and out["code"] == "admin_pin" and later == []

        code, out, ran = _mode(
            b'{"mode":"off"}', {"admins_path": str(path)})
        assert code == 403 and out["code"] == "admin_pin" and ran == []

    empty_rows = tmp_path / "empty.json"
    empty_rows.write_text('{"admins": []}')
    assert switch._check_pin_offline(str(empty_rows), "2580") == ("down", 0)

    bad_alg = tmp_path / "bad_alg.json"
    bad_alg.write_text('{"admins": [{"npub": "npub1x", "pin": {"alg": "unknown"}}]}')
    assert switch._check_pin_offline(str(bad_alg), "2580") == ("down", 0)
