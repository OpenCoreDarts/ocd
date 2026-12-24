"""The result of a Pressure game: was the stake met, and if not, the
forfeit — the player's weakest double, as the practice the board already offers for it.

Checkout 121: met with no reset and at least one checkout. Around the Clock: met with no step
back. Bob's 27: met when the run played out at or above its score to beat. A miss carries the
forfeit: diagnosis.double_drill on the lowest double of the player's recent doubles games
(practice._lowest_double), D16 when there is none, with the button's words saying it is the
forfeit. Board side only (the hub image does not carry stats history)."""
from __future__ import annotations

FALLBACK_DOUBLE = "D16"


def _plural(n: int, word: str) -> str:
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def stake(game: dict) -> dict | None:
    """{"passed", "text"} of a finished Pressure game, from its stored summary; None otherwise."""
    cfg = game.get("config") or {}
    if not cfg.get("pressure") or game.get("status") != "finished":
        return None
    sm = game.get("summary") or {}
    mode = game.get("mode")
    if mode == "checkout":
        resets, made = int(sm.get("restarts") or 0), int(sm.get("checkouts") or 0)
        passed = resets == 0 and made > 0
        text = ("Pressure: no resets · %s" % _plural(made, "checkout") if passed
                else "Pressure: best streak %d · %s" % (int(sm.get("best_streak") or 0),
                                                        _plural(resets, "reset")))
    elif mode == "around_the_clock":
        back = int(sm.get("step_backs") or 0)
        passed = back == 0
        text = "Pressure: no step-backs" if passed else "Pressure: %s" % _plural(back, "step-back")
    elif mode == "bobs_27":
        target, score = sm.get("pressure_target"), sm.get("score")
        if target is None or score is None:
            return None
        passed = bool(sm.get("pressure_met"))
        text = ("Pressure target met (%d vs %d)" % (score, target) if passed
                else "Bust — the target was %d" % target if sm.get("busted")
                else "Short of the target (%d vs %d)" % (score, target))
    else:
        return None
    return {"passed": passed, "text": text}


def forfeit(store, player: str) -> dict:
    """The forfeit drill: Checkout Routes on the player's lowest double (diagnosis.double_drill)."""
    from trainer.stats.diagnosis import double_drill
    from trainer.stats.practice import _lowest_double

    lab = None
    try:
        lo = _lowest_double(store, store.games(), player)
        lab = lo.get("double") if lo else None
    except Exception:  # noqa: BLE001 — a history that cannot be read still gets a forfeit
        lab = None
    lab = lab or FALLBACK_DOUBLE
    drill = double_drill(lab) or double_drill(FALLBACK_DOUBLE) or {}
    text = "Forfeit: 30 darts at %s" % lab
    return {"text": text, "double": lab, "drill": {**drill, "label": text}}


def pressure_for(store, player: str, game: dict) -> dict | None:
    out = stake(game)
    if out is not None and not out["passed"]:
        out["forfeit"] = forfeit(store, player)
    return out
