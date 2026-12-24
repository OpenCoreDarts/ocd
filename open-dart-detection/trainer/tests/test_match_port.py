"""MatchPort protocol + ctx.match_port alias + touch() hook."""
from trainer.online_match_port import MatchPort


class _Port:
    def __init__(self):
        self.calls = []
        self._live = True

    def live(self):
        return self._live

    def allows_scoring(self):
        return True

    def is_my_turn(self):
        return True

    def public_status(self):
        return {"bound": True}

    def join(self, match_id, token, name=None):
        return {}

    def leave(self):
        return {}

    def void(self):
        return {}

    def on_hold_dart(self, label, confirmed, idx=None):
        self.calls.append(("hold", label))

    def on_throw(self, label, confirmed, events):
        self.calls.append(("throw", label))

    def on_visit_pull(self):
        self.calls.append(("pull",))

    def rewind_pull(self):
        return {"ok": True}

    def on_visit_resumed(self):
        pass

    def on_correct(self, label, confirmed, idx=None):
        self.calls.append(("correct", label, idx))

    def on_remove(self, idx):
        self.calls.append(("remove", idx))

    def on_turn_signal(self, kind):
        self.calls.append(("turn", kind))

    def on_state_changed(self):
        self.calls.append(("state",))


def test_protocol_runtime_check():
    assert isinstance(_Port(), MatchPort)


def test_online_match_alias_forwards_to_match_port(mk_app, monkeypatch):
    monkeypatch.setenv("DT_DART_ROOM", "0")
    ctx = mk_app().state.ctx
    assert ctx.match_port is None and ctx.online_match is None
    p = _Port()
    ctx.online_match = p            # deprecated setter
    assert ctx.match_port is p
    ctx.match_port = None
    assert ctx.online_match is None


def test_touch_notifies_live_port_only(mk_app, monkeypatch):
    monkeypatch.setenv("DT_DART_ROOM", "0")
    ctx = mk_app().state.ctx
    p = _Port()
    ctx.match_port = p
    rev0 = ctx.st.rev
    ctx.touch()
    assert ctx.st.rev == rev0 + 1 and p.calls == [("state",)]
    p._live = False
    p.calls.clear()
    ctx.touch()
    assert p.calls == []


def test_touch_survives_port_exception(mk_app, monkeypatch):
    monkeypatch.setenv("DT_DART_ROOM", "0")
    ctx = mk_app().state.ctx

    class Boom(_Port):
        def on_state_changed(self):
            raise RuntimeError("x")

    ctx.match_port = Boom()
    ctx.touch()                       # must not raise — a plugin cannot break the FSM
