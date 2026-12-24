"""An owner stays while a live guest pass still names them."""
from types import SimpleNamespace

from trainer.admins import still_here


class _Guests:
    def __init__(self, members=(), guests=()):
        self._members = list(members)
        self._guests = list(guests)

    def members(self, now):
        return list(self._members)

    def live_guests(self, now):
        return list(self._guests)


def test_a_live_guest_pass_keeps_the_owner_here():
    npub = "npub1owner"
    ctx = SimpleNamespace(identity=None, guests=_Guests(guests=[SimpleNamespace(parent_npub=npub)]),
                          out_dir=".")
    assert still_here(ctx, npub) is True
    gone = SimpleNamespace(identity=None, guests=_Guests(), out_dir=".")
    assert still_here(gone, npub) is False
