"""ocd-dartswitch and camera standby: a sleeping or waking trainer is healthy, the page says so calmly, and
POST /api/cameras turns the trainer's cameras off or on."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from ocd_dartswitch import switch


def _trainer(cams=None, fps=None):
    s = {"fps": fps if fps is not None else {"0": 30.0, "1": 30.0, "2": 30.0},
         "model_version": "v", "central_rejected": ""}
    if cams is not None:
        s["camera_state"] = cams
    return s


def _status(trainer_status):
    return switch.build_status(lambda u: u == "ocd-core", lambda url: trainer_status)


@pytest.mark.parametrize("cams, fps", [("asleep", {"0": 0.0, "1": 0.0, "2": 0.0}), ("asleep", {}),
                                       ("waking", {"0": 12.0, "1": 0.0, "2": 0.0})])
def test_a_sleeping_or_waking_trainer_is_healthy_not_a_problem(cams, fps):
    st = _status(_trainer(cams, fps))
    assert st["mode"] == "trainer" and st["healthy"] is True and st["starting"] is False
    assert st["detail"]["camera_state"] == cams


def test_a_failed_wake_is_a_problem_that_says_what_to_do():
    st = _status(_trainer("failed", {"0": 30.0, "1": 0.0, "2": 30.0}))
    assert st["healthy"] is False and "try again" in st["detail"]["reason"]


def test_an_older_trainer_without_camera_state_is_judged_as_before():
    st = _status(_trainer(None, {"0": 30.0, "1": 12.0, "2": 30.0}))
    assert st["healthy"] is False and "camera_state" not in st["detail"]
    assert _status(_trainer(None))["healthy"] is True


def _deps(trainer_status, mode_unit="ocd-core", posted=None, answer=(200, {"camera_state": "asleep"})):
    posted = posted if posted is not None else []

    def post(url, payload):
        posted.append(url)
        return answer
    return {"is_active": lambda u: u == mode_unit, "fetch": lambda url: trainer_status,
            "post": post, "run": lambda cmd: None, "page": b"", "set_switching": lambda v: None}


def _cams(body, deps, ctype="application/json"):
    return switch.route("POST", "/api/cameras", json.dumps(body).encode(), deps, content_type=ctype)


def test_api_cameras_forwards_off_and_on_to_the_trainer():
    posted = []
    deps = _deps(_trainer("on"), posted=posted)
    code, _, out = _cams({"state": "asleep"}, deps)
    assert code == 200 and posted[-1].endswith("/cameras/sleep")
    assert json.loads(out)["camera_state"] == "asleep"
    _cams({"state": "on"}, deps)
    assert posted[-1].endswith("/cameras/wake")
    assert posted[-1].startswith("http://127.0.0.1:")


def test_api_cameras_needs_a_json_post():
    code, _, _ = _cams({"state": "asleep"}, _deps(_trainer("on")), ctype="text/plain")
    assert code == 415


def test_api_cameras_passes_the_trainers_refusal_through():
    refused = (409, {"detail": "a game is on", "reason": "game"})
    code, _, out = _cams({"state": "asleep"}, _deps(_trainer("on"), answer=refused))
    assert code == 409 and json.loads(out)["detail"] == "a game is on"


def test_api_cameras_against_an_older_trainer_asks_for_an_update():
    posted = []
    code, _, out = _cams({"state": "asleep"}, _deps(_trainer(None), posted=posted))
    assert code == 404 and "update the trainer" in json.loads(out)["error"] and posted == []


def test_api_cameras_outside_trainer_mode_and_bad_bodies():
    assert _cams({"state": "asleep"}, _deps(_trainer("on"), mode_unit="autodarts"))[0] == 409
    assert _cams({"state": "sideways"}, _deps(_trainer("on")))[0] == 400
    assert switch.route("POST", "/api/cameras", b"[1]", _deps(_trainer("on")),
                        content_type="application/json")[0] == 400
    assert _cams({"state": "on"}, _deps(None))[0] == 503


# ---- the page, run for real in node (render() with a stub DOM) ---------------------------------

PAGE = Path(__file__).resolve().parents[1] / "switch_ui.html"

_HARNESS = r"""
const els = {};
function el(id) {
  if (!els[id]) els[id] = {id, innerHTML: '', textContent: '', disabled: false, href: '',
    _cls: new Set(), classList: {toggle(c, on) { on ? els[id]._cls.add(c) : els[id]._cls.delete(c); }}};
  return els[id];
}
global.document = {getElementById: el, querySelectorAll: () => []};
global.location = {protocol: 'http:', hostname: 'board'};
global.fetch = async () => ({json: async () => ({})});
global.setInterval = () => 0;
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const js = src.split('<script>')[1].split('</script>')[0];
eval(js.replace(/\bpoll\(\);\s*setInterval\(poll, 2000\);/, ''));
const out = [];
for (const s of JSON.parse(process.argv[2])) {
  render(s);
  out.push({status: el('status').innerHTML, cams: el('btn-cams').textContent,
            shown: el('btn-cams')._cls.has('shown'), disabled: el('btn-cams').disabled});
}
console.log(JSON.stringify(out));
"""


def _render(states):
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed here")
    r = subprocess.run([node, "-e", _HARNESS, str(PAGE), json.dumps(states)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _mode(cams, fps):
    return switch.build_status(lambda u: u == "ocd-core", lambda url: _trainer(cams, fps))


def test_the_page_says_cameras_off_and_never_infinity():
    asleep, waking, on, old = _render([_mode("asleep", {}), _mode("waking", {"0": 3.0}),
                                       _mode("on", None), _mode(None, None)])
    assert "cameras off" in asleep["status"] and "Infinity" not in asleep["status"]
    assert "Problem" not in asleep["status"] and asleep["shown"] and asleep["cams"] == "Cameras: on"
    assert "Cameras starting" in waking["status"] and waking["disabled"] is True
    assert "30 fps" in on["status"] and on["shown"] and on["cams"] == "Cameras: off"
    assert old["shown"] is False, "an older trainer gets no button"
    autodarts = switch.build_status(lambda u: u == "autodarts", lambda url: None)
    assert _render([autodarts])[0]["shown"] is False
