"""A rig installs no Python library with pip: they arrive unpacked in the ocd-core-deps
package, built from packaging/pydeps/trainer.in. trainer/requirements.txt
is what a developer machine and CI pip-install. The two must not drift: every floor in the
requirements file has to be met by the version the rigs are actually given."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYDEPS = ROOT / "packaging" / "pydeps"


def _requirements() -> dict[str, str]:
    out = {}
    for line in (ROOT / "trainer" / "requirements.txt").read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            name = re.split(r"[<>=!\[]", line, 1)[0]
            out[name] = line
    return out


def _pins(name: str) -> dict[str, str]:
    out = {}
    for line in (PYDEPS / (name + ".in")).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if "==" in line:
            n, v = line.split("==", 1)
            out[n.strip().lower().replace("_", "-")] = v.strip()
    return out


def _v(s: str) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", s)[:3])


def test_the_trainer_postinst_does_not_call_pip():
    rel = "packaging/ocd-core/postinst.sh"
    code = "\n".join(
        line for line in (ROOT / rel).read_text().splitlines()
        if not line.lstrip().startswith("#"))
    assert "pip install" not in code and "$PIP" not in code
    assert "python3-pip" not in (ROOT / rel).parent.joinpath("nfpm.yaml").read_text()


def test_every_floor_in_the_dev_requirements_is_met_by_what_rigs_are_given():
    pins = _pins("trainer")
    for name, spec in _requirements().items():
        assert name in pins, "%s is a trainer requirement but not in packaging/pydeps/trainer.in" % name
        m = re.search(r">=\s*([\d.]+)", spec)
        if m:
            assert _v(pins[name]) >= _v(m.group(1)), "%s: rigs get %s, the floor is %s" % (name, pins[name], m.group(1))


def test_every_runtime_requirement_but_httpx_has_a_floor_or_pin():
    """httpx's API surface we use is stable across its whole 0.2x history; everything else broke
    a rig at least once without one (uvicorn on bookworm, coincurve before sign_schnorr)."""
    loose = [n for n, spec in _requirements().items() if spec == n and n != "httpx"]
    assert loose == []


def test_onnxruntime_never_comes_from_pypi():
    """The packaged board uses an onnxruntime build with telemetry compiled out.
    The PyPI wheel works for development, so no requirements file names the package."""
    for f in ("requirements.txt", "trainer/requirements.txt"):
        specs = [line.split("#", 1)[0].strip() for line in (ROOT / f).read_text().splitlines()]
        names = {re.split(r"[<>=!\[ ]", spec, maxsplit=1)[0].lower() for spec in specs if spec}
        assert "onnxruntime" not in names, f
