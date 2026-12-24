"""MonitorPort is the declared camera-monitor interface the core calls directly (no hasattr
probing). Every implementation must carry ALL of it — a method the real monitor lost would
otherwise switch a production behaviour off silently, which is what the probes allowed."""
import inspect

import pytest

from trainer.monitor import CameraMonitor
from trainer.monitor_port import MonitorBase, MonitorPort
from trainer.tests.conftest import StubMonitor


def _members():
    return sorted(n for n in dir(MonitorPort)
                  if not n.startswith("_") and n not in dir(object)) + ["last_peak"]


@pytest.mark.parametrize("impl", [CameraMonitor, MonitorBase, StubMonitor])
def test_every_monitor_carries_the_whole_port(impl):
    obj = CameraMonitor({}) if impl is CameraMonitor else impl()
    missing = [n for n in _members() if not hasattr(obj, n)]
    assert missing == [], "%s lacks %s" % (impl.__name__, missing)
    assert isinstance(obj, MonitorPort)


def test_the_port_methods_have_the_real_monitors_signatures():
    """MonitorBase's defaults must be callable exactly the way core calls CameraMonitor."""
    for name in _members():
        real = getattr(CameraMonitor, name, None)       # last_peak is an instance attribute
        if real is None or not callable(real) or isinstance(real, property):
            continue
        rp = list(inspect.signature(real).parameters)
        bp = list(inspect.signature(getattr(MonitorBase, name)).parameters)
        assert rp == bp, (name, rp, bp)


def test_the_design_harness_monitor_is_the_same_stub():
    from design.stub_rig import StubMonitor as DesignStub
    assert DesignStub is StubMonitor and issubclass(DesignStub, MonitorBase)


def test_the_inert_base_reads_as_a_quiet_board():
    m = MonitorBase()
    assert (m.motion, m.last_peak, m.peak_since_ref) == (0, 0, None)
    assert m.poll_event_bundle() is None and m.pop_near_misses() == [] and m.states() == []
    assert m.release_cooldown(1.0) == "no_fsm"
