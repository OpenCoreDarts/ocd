"""On a board with only OCD installed, ocd-dartswitch starts the trainer when it comes up."""
import json
import threading
import urllib.request

from ocd_dartswitch import switch

TRAINER_START = [
    ["sudo", switch.AUTODARTS_CTL, "stop"],
    ["sudo", "systemctl", "start", "ocd-core"],
]


def _boot(is_active, which, run, unit_exists=lambda: False, enabled=True):
    switch.start_trainer_if_alone(
        is_active=is_active, which=which, run=run,
        unit_exists=unit_exists, enabled=enabled)


def test_ocd_only_and_nothing_active_starts_the_trainer_once():
    calls = []
    _boot(lambda u: False, lambda: ["none"], calls.append)
    assert calls == TRAINER_START


def test_autodarts_installed_starts_nothing():
    calls = []
    _boot(lambda u: False, lambda: ["v1"], calls.append)
    assert calls == []
    _boot(lambda u: False, lambda: ["v2", "board"], calls.append)
    assert calls == []


def test_something_already_active_starts_nothing():
    calls = []
    _boot(lambda u: u == "ocd-core", lambda: ["none"], calls.append)
    assert calls == []
    _boot(lambda u: u == "autodarts", lambda: ["none"], calls.append)
    assert calls == []


def test_a_start_failure_still_lets_the_switch_serve():
    def boom(_cmd):
        raise OSError("start failed")

    switch.start_trainer_if_alone(
        is_active=lambda u: False, which=lambda: ["none"], run=boom,
        unit_exists=lambda: False, enabled=True)
    srv = switch.make_server(
        0, host="127.0.0.1", page=b"ok",
        is_active=lambda u: False, which=lambda: ["none"],
        fetch=lambda _u: None, run=lambda _c: None)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        req = urllib.request.Request(
            "http://127.0.0.1:%d/api/mode" % port,
            headers={"Host": "127.0.0.1"})
        with urllib.request.urlopen(req, timeout=5) as r:
            assert r.status == 200
            assert json.loads(r.read())["mode"] == "off"
    finally:
        srv.shutdown()


def test_the_boot_start_can_be_switched_off():
    calls = []
    _boot(lambda u: False, lambda: ["none"], calls.append, enabled=False)
    assert calls == []


def test_when_which_cannot_be_asked_a_unit_file_counts_as_installed():
    calls = []
    _boot(lambda u: False, lambda: None, calls.append, unit_exists=lambda: True)
    assert calls == []
