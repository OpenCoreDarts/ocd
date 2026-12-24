"""`sudo ocd-core admin-reset` — recovery on the Pi.

    python3 -m trainer.admin_reset --out-dir DIR --show | --clear-pins | --owner <name|npub> | --clear

Needs SSH or a keyboard on the Pi: never a screen, the LAN API or the hosted page. The launcher
(packaging/ocd-core/ocd-core.sh) runs it as opendarts on /var/lib/ocd-core; `--show`
also works on a copy of a data folder. It writes through trainer.admins.Admins, so the running
trainer reads the change without a restart, and leaves `admin-reset.marker` for the board's one-time
line "Admins were reset on the Pi." Never prints a hash, a salt or a PIN.

`--show` on a folder with no admins.json (a board before v1, or a copy of one) dry-runs the owner
rule (trainer.admins.pick_owner) and writes nothing.
"""
from __future__ import annotations

import argparse
import os
import sys
import types
from typing import cast

from trainer import admins as adm


def _ctx(out_dir: str, rig_id: str):
    """Just enough of a TrainerContext for residents() and the owner rule, reading the folder only."""
    from trainer import identity
    from trainer.bindings import Bindings
    from trainer.context import TrainerContext
    from trainer.guest import GuestStore
    from trainer.roster import Roster
    ns = types.SimpleNamespace(out_dir=out_dir, identity=identity if identity.AVAILABLE else None,
                               roster=Roster(out_dir), admins=adm.Admins(out_dir),
                               elog=lambda *a, **k: None)
    ns.bindings = Bindings(out_dir)
    ns.guests = GuestStore(out_dir, rig_id)
    ns.residents = lambda now=None: TrainerContext.residents(cast(TrainerContext, ns), now)
    return ns


def _rig_id(out_dir: str, given: str | None) -> str:
    """The board id the trainer would use: placeholders resolve, a stored id is kept."""
    from trainer.__main__ import _resolve_rig_id
    val = given.strip() if given else os.environ.get("DT_RIG_ID", "").strip()
    return _resolve_rig_id(val, out_dir)


def _name(ctx, row) -> str:
    return adm.shown_name(ctx, row)


def _show(ctx) -> int:
    a: adm.Admins = ctx.admins
    if a.damaged():
        print("The admins file is damaged. Nothing was read from it.")
        print("Run with --clear to write a fresh open store.")
        return 0
    if not a.exists():
        pick = adm.pick_owner(ctx)
        print("No admins.json yet: this board has not started v1.")
        if pick is None:
            print("The owner rule would pick no owner (nobody lives here).")
        else:
            print("The owner rule would pick %s (%s)." % (pick[1], pick[0]))
        print("Nothing was written.")
        return 0
    own = a.owner()
    if own is None:
        print("Owner: no owner")
    else:
        print("Owner: %s (%s, how: %s)" % (_name(ctx, {"npub": own["npub"], "name": (a.admin(own["npub"]) or {}).get("name")}),
                                          own["npub"], own["how"]))
    rows = a.admins()
    if not rows:
        print("Admins: none")
    for r in rows:
        print("Admin: %s (%s) — %s" % (_name(ctx, r), r["npub"], "PIN set" if r["has_pin"] else "No PIN"))
    print("PIN protection: %s" % ("on" if a.protected() else "off (the board is open)"))
    print("Lock the board's screens on Play: %s" % ("on" if a.lock_on_play() else "off"))
    return 0


def _mark(out_dir: str) -> None:
    path = os.path.join(out_dir, adm.RESET_MARKER)
    with open(path, "w") as f:
        f.write("reset\n")


def _find(ctx, who: str) -> tuple[str, str] | None:
    """A player with a Player ID on this board, or an admin, by name or npub."""
    from trainer.routes.admin import players
    want = who.strip()
    cands = [(p["npub"], p["name"]) for p in players(ctx)] + \
            [(r["npub"], _name(ctx, r)) for r in ctx.admins.admins()]
    for npub, name in cands:
        if npub == want or name.lower() == want.lower():
            return npub, name
    b = ctx.bindings.npub_of(want)
    if b and adm.still_here(ctx, b):
        return b, ctx.bindings.display_of(b) or want
    return None


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="ocd-core admin-reset",
                                 description="Show or reset this board's owner and admins.")
    ap.add_argument("--out-dir", default="/var/lib/ocd-core")
    ap.add_argument("--rig-id", default=None, help="the board id (default: as the trainer resolves it)")
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--show", action="store_true", help="the owner, the admins and who has a PIN")
    g.add_argument("--clear-pins", action="store_true", help="clear every PIN: the board is open again")
    g.add_argument("--owner", metavar="NAME_OR_NPUB", help="make this player the owner")
    g.add_argument("--clear", action="store_true", help="remove the owner and every admin")
    args = ap.parse_args(argv)
    out_dir = args.out_dir
    if not os.path.isdir(out_dir):
        print("No data folder at %s." % out_dir)
        return 2
    ctx = _ctx(out_dir, _rig_id(out_dir, args.rig_id))
    if args.show:
        return _show(ctx)
    a: adm.Admins = ctx.admins
    if a.damaged() and not args.clear:
        print("The admins file is damaged. Run with --clear to write a fresh open store.")
        return 2
    if not a.exists():
        a.write_initial(None, None, None)
    if args.clear_pins:
        a.clear_pins()
        print("Every PIN is cleared. The board is open; the owner and the admins stay.")
    elif args.clear:
        a.clear()
        print("Owner and admins removed. The next Player ID added is the owner.")
    else:
        found = _find(ctx, args.owner)
        if found is None:
            print("No player %r with a Player ID on this board." % args.owner)
            return 2
        a.set_owner(found[0], found[1], "admin_reset")
        print("%s owns this board now." % found[1])
    _mark(out_dir)
    return _show(ctx)


if __name__ == "__main__":
    sys.exit(main())
