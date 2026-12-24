"""The board announces itself on the LAN while the trainer runs."""
from trainer.control.announce import Announcer


class FakeProc:
    def __init__(self, argv):
        self.argv, self.terminated = argv, False

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def test_with_avahi_it_publishes_opendarts_and_stops_on_shutdown():
    started = []

    def run(argv, **kw):
        p = FakeProc(argv)
        started.append(p)
        return p
    a = Announcer(8788, "ann board", run=run, which=lambda n: "/usr/bin/" + n)
    a.start()
    assert started[0].argv == ["avahi-publish-service", "ann board", "_opendarts._tcp", "8788", "api=1"]
    a.stop()
    assert started[0].terminated


def test_without_avahi_it_does_nothing():
    started = []
    a = Announcer(8788, "board", run=lambda argv, **kw: started.append(argv), which=lambda n: None)
    a.start()
    a.stop()
    assert started == []
