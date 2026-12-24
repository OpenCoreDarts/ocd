"""The LedController test double shared by the state-machine tests.

A plain module, not conftest: conftest is pytest's to load, and importing it as a module
loads it twice."""


class SpyCtl:
    """Records every controller call. calls[i] is (kind, state) with kind "steady" or
    "flash"; with_revert=True also records the flash's revert seconds (None for steady)."""

    def __init__(self, with_revert: bool = False):
        self.calls = []
        self._with_revert = with_revert

    def set_steady(self, state, *, preempt: bool = False) -> None:
        self.calls.append(("steady", state, None) if self._with_revert else ("steady", state))

    def flash(self, state, revert_s, *, hold: bool = False) -> None:
        self.calls.append(("flash", state, revert_s) if self._with_revert else ("flash", state))
