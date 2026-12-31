"""One spoken phrase per moment, published as a single `call` event.

The trainer decides the phrase. Tablet and Pi only play the event. Phrase text
comes from trainer.caller.phrases; which sinks are live comes from CallerSettings.
A hook that fails logs one line and returns — a caller must never break a throw.
"""
import random

from trainer.caller import voices
from trainer.caller.phrases import (dart_stem, deciding_leg_phrase, game_over_extras,
                                    game_start_phrase, need_phrase, state_moment_phrase,
                                    visit_pattern_phrase, visit_phrase)
from trainer.games.base import points

# Games of 501: a visit has a total to call, a bust, and a score the next player needs.
_SCORING = frozenset({"x01", "match501", "party501"})
# Games whose end gets a friendly "well played" (v2 packs): the party shelf.
_PARTY = frozenset({"gotcha", "killer", "tictactoe", "golf", "pin_sniper", "beat_score", "scram"})
# Games in which a player's own recording is played: that shelf, and Party 501 on it.
_CALLOUTS = _PARTY | {"party501"}


def _canon(clips) -> tuple:
    """`busted+3` and `busted` are one phrase. A re-preview must not re-roll it."""
    out = []
    for clip in clips:
        base, sep, suf = str(clip).rpartition("+")
        out.append(base if sep and suf.isdigit() else str(clip))
    return tuple(out)


class Caller:
    def __init__(self, settings, publish, voice_ok, rng=random.Random(),
                 online=lambda: False, game=lambda: None, run_id=lambda: None,
                 callout=lambda player: None):
        self.settings = settings
        self.publish = publish
        self.voice_ok = voice_ok
        self.rng = rng
        self.online = online
        self.game = game
        self.run_id = run_id
        self.callout = callout    # player -> the clip they recorded themselves, or None
        self._cid = 0
        self._mode = None
        self._visit = None
        self._legs_sum = 0
        self._visit_canon = None
        self._visit_cid = None
        self._visit_reason = None
        self._checkout_at = None  # leg sum already spoken as game shot or match shot this visit
        self._darts = []          # spoken darts still in hand: (stem, cid), in order
        self._opened_for = None   # player whose next visit is open and has no dart yet
        self._last_state = None   # the game state the last preview showed: a v2 moment is its change
        self._win_known = False   # the win was decided before this visit, and said then
        self._moment_said = None  # (moment, darts) last spoken, so a re-preview does not repeat it
        self._pattern_said = None # the three darts whose shape was last spoken
        self._decider_at = None   # legs total whose deciding leg was announced (or must not be)

    def on_game_start(self, mode, extra, opener) -> None:
        try:
            self._on_game_start(mode, extra, opener)
        except Exception as e:
            print("[caller] on_game_start failed: %s" % e, flush=True)

    def on_visit(self, preview: dict, held_scores: list[str]) -> None:
        try:
            self._on_visit(preview, held_scores)
        except Exception as e:
            print("[caller] on_visit failed: %s" % e, flush=True)

    def on_turn(self, player: str | None, remote: bool) -> None:
        try:
            self._on_turn(player, remote)
        except Exception as e:
            print("[caller] on_turn failed: %s" % e, flush=True)

    def open_visit(self, player, remote: bool) -> None:
        """The pull. Solo x01 publishes no `turn` when the thrower does not change."""
        try:
            self._open_visit(player, bool(remote))
        except Exception as e:
            print("[caller] open_visit failed: %s" % e, flush=True)

    def win_without_a_dart(self) -> None:
        """A pull or a skipped turn decided the win, so no dart's call said who won."""
        try:
            clips = [] if self._win_known else self._winners_own(self._state_now() or {})
            self._win_known = True
            if clips:
                self._emit(clips=clips, reason="game_over", player=None, visit=self._visit,
                           replaces=None, preview=None)
        except Exception as e:
            print("[caller] win_without_a_dart failed: %s" % e, flush=True)

    def _audible(self) -> bool:
        # Off, a missing voice, and a quiet online match publish nothing.
        if not self.voice_ok():
            return False
        return bool(self.settings.sinks(bool(self.online())))

    def _clear_visit(self) -> None:
        # Forget the phrase without publishing. The pull must not drop a queued game shot.
        self._visit_canon = None
        self._visit_cid = None
        self._visit_reason = None
        self._checkout_at = None
        self._darts = []

    def _legs_already_played(self) -> int:
        # A resumed match or a bull-off handover can already have legs. A fresh match is [0, 0].
        try:
            legs = getattr(self.game(), "legs", None)
        except Exception:
            return 0
        if not isinstance(legs, list):
            return 0
        try:
            return sum(legs)
        except TypeError:
            return 0

    def _on_game_start(self, mode, extra, opener) -> None:
        # Remember the mode even while muted: the board boots Off and is switched on later.
        self._mode = mode
        self._visit = 1
        self._opened_for = None
        self._clear_visit()
        self._legs_sum = self._legs_already_played()
        self._last_state = self._state_now()
        self._win_known = self._already_won()
        self._moment_said = None
        self._pattern_said = None
        # a resumed decider was announced before the restart: not again
        self._decider_at = self._legs_sum if (extra or {}).get("resumed") else None
        if not self._audible():
            return
        clips = game_start_phrase(mode, extra or {}, opener, self.rng, self._voice(),
                                  pressure=bool(getattr(self.game(), "pressure", False)),
                                  own=self._own(opener))
        if not clips:
            return
        self._emit(clips=clips, reason="game_start", player=opener,
                   visit=self._visit, replaces=None, preview=None)

    def _game_over(self) -> bool:
        # A finished game opens no visit: "you require 4" to the loser of a final, said over the
        # winner's screen, and it must not forget the queued game shot.
        try:
            return bool(getattr(self.game(), "is_over", False))
        except Exception:
            return False

    def _already_won(self) -> bool:
        """Somebody has won and the others play on for the places behind."""
        return bool((self._state_now() or {}).get("winner"))

    def _own(self, player) -> str | None:
        """The player's own recording, in a party game."""
        return self.callout(player) if self._mode in _CALLOUTS else None

    def _winners_own(self, state) -> list[str]:
        """The recordings of whoever won: the game's winner, both of the winning team, or
        everybody who shares the win."""
        team, teams = state.get("winner_team"), getattr(self.game(), "teams", None)
        names = (teams[team] if isinstance(team, int) and teams
                 else state.get("winners") or [state.get("winner")])
        return [own for own in map(self._own, names) if own]

    def _on_turn(self, player, remote) -> None:
        if self._mode not in _SCORING | _CALLOUTS:
            return
        if self._game_over():
            return
        if remote:
            return
        # The pull already opened this visit. A turn for that player, before a dart, is not another.
        if self._opened_for is not None and player == self._opened_for:
            return
        self._begin_visit(player)

    def _open_visit(self, player, remote: bool) -> None:
        if self._mode not in _SCORING | _CALLOUTS:
            return
        if self._game_over():
            return
        if remote:
            # The opponent's visit. Forget our phrase so the next own visit cannot replace it.
            self._clear_visit()
            self._opened_for = player
            return
        if self._opened_for is not None and player == self._opened_for:
            return
        self._begin_visit(player)

    def _begin_visit(self, player) -> None:
        self._visit = (self._visit or 0) + 1
        self._clear_visit()
        self._opened_for = player
        self._win_known = self._already_won()
        if not self._audible():
            return
        # One player: the name is said once, at game on. "You require 40" needs no name when
        # nobody else can be meant ("in single player calling the name
        # makes no sense, after initial start").
        named = None if self._alone() else player
        own = self._own(named)
        clips = [own] if own else []
        if self._mode in _SCORING:
            self._maybe_deciding_leg(player)
            seat = self._seat(player)
            if seat is not None:
                remaining, double_out = seat
                clips = need_phrase(named, int(remaining), bool(double_out), self.rng, self._voice(),
                                    own=own) or clips
        if not clips:
            return
        self._emit(clips=clips, reason="turn", player=player, visit=self._visit,
                   replaces=None, preview=None)

    def _state_now(self):
        try:
            game = self.game()
            st = game.state() if game is not None else None
        except Exception:
            return None
        return st if isinstance(st, dict) else None

    def _maybe_deciding_leg(self, player) -> None:
        """"Deciding leg!" once, at the first visit of a match's last possible leg."""
        game = self.game()
        legs = getattr(game, "legs", None)
        to_win = getattr(game, "legs_to_win", None)
        if not isinstance(legs, list) or not isinstance(to_win, int) or to_win < 2 or not legs:
            return
        if any(n != to_win - 1 for n in legs):
            return
        total = sum(legs)
        if self._decider_at == total:
            return
        self._decider_at = total
        clips = deciding_leg_phrase(self.rng, self._voice())
        if clips:
            self._emit(clips=clips, reason="deciding_leg", player=player, visit=self._visit,
                       replaces=None, preview=None)

    def _moments(self, preview, scores) -> None:
        """v2 callouts: what the state's change says happened, and the visit's shape. Silent on a
        voice without the stem; a re-preview of the same darts does not say it again."""
        state = preview.get("preview_state")
        state = state if isinstance(state, dict) else None
        voice = self._voice()
        darts = tuple(scores)
        if state is not None:
            clips = state_moment_phrase(self._mode, self._last_state, state, None, self.rng, voice)
            self._last_state = state
            if clips and self._moment_said != (tuple(_canon(clips)), darts):
                self._moment_said = (tuple(_canon(clips)), darts)
                self._emit(clips=clips, reason="moment", player=preview.get("player"),
                           visit=self._visit, replaces=None, preview=preview)
        if len(darts) < 3:
            self._pattern_said = None
            return
        if self._pattern_said == darts:
            return
        clips = visit_pattern_phrase(list(darts), self._mode, self.rng, voice)
        if clips:
            self._pattern_said = darts
            self._emit(clips=clips, reason="moment", player=preview.get("player"),
                       visit=self._visit, replaces=None, preview=preview)

    def _voice(self) -> str | None:
        """The voice that speaks now: the chosen one, or the one that is installed."""
        return voices.effective(self.settings.get().get("voice"))

    def _alone(self) -> bool:
        """One player at this game. A game with seats says so with its player list."""
        game = self.game()
        players = getattr(game, "players", None)
        return not players or len(players) < 2

    def _seat(self, player):
        game = self.game()
        if game is None:
            return None
        games = getattr(game, "games", None)
        players = getattr(game, "players", None)
        if games and players:
            try:
                # the seats of a pair game go round the pairs: partners play on the same score
                sub = games[list(players).index(player) % len(games)]
            except ValueError:
                return None
            return getattr(sub, "score", None), getattr(sub, "double_out", True)
        if not hasattr(game, "score"):
            return None
        return game.score, getattr(game, "double_out", True)

    def _on_visit(self, preview, held_scores) -> None:
        # A dart landed, so the next turn or pull is a new visit again.
        self._opened_for = None
        if not self._audible():
            return
        if not isinstance(preview, dict):
            preview = {}
        scores = list(held_scores or [])
        if self._mode in _SCORING:
            if self.settings.get()["each_dart"]:
                self._sync_darts(scores, preview)
            self._x01_visit(preview, scores)
        else:
            self._other_visit(preview)
        self._moments(preview, [s for s in scores if isinstance(s, str)])

    def _dart_call(self, preview, clips, replaces):
        return self._emit(clips=clips, reason="dart", player=preview.get("player"),
                          visit=self._visit, replaces=replaces, preview=preview)

    def _sync_darts(self, scores, preview) -> None:
        voice = self._voice()
        stems = [dart_stem(s, voice) if isinstance(s, str) else None for s in scores]
        old = list(self._darts)
        # A shorter hand lost darts. Match survivors in order so the tail does not
        # slide down and get spoken again. Same length is an in-place edit; a longer
        # hand edits that prefix and appends.
        if len(stems) < len(old):
            self._darts = self._sync_removed(stems, old, preview)
        else:
            self._darts = self._sync_inplace(stems, old, preview)

    def _sync_inplace(self, stems, old, preview) -> list:
        out = []
        for i, stem in enumerate(stems):
            prev = old[i] if i < len(old) else None
            if stem is None or (prev is not None and prev[0] == stem):
                out.append(prev)
                continue
            replaces = None if prev is None else prev[1]
            cid = self._dart_call(preview, [stem], replaces)
            out.append((stem, cid) if cid is not None else prev)
        return out

    def _sync_removed(self, stems, old, preview) -> list:
        matched = [False] * len(old)
        cursor = 0
        out = []
        for stem in stems:
            if stem is None:
                out.append(None)
                continue
            hit = None
            for j in range(cursor, len(old)):
                slot = old[j]
                if slot is not None and slot[0] == stem:
                    hit = j
                    break
            if hit is None:
                cid = self._dart_call(preview, [stem], None)
                out.append((stem, cid) if cid is not None else None)
                continue
            matched[hit] = True
            cursor = hit + 1
            out.append(old[hit])
        for j, slot in enumerate(old):
            if matched[j] or slot is None:
                continue
            self._dart_call(preview, [], slot[1])
        return out

    def _x01_visit(self, preview, scores) -> None:
        state = preview.get("preview_state")
        state = state if isinstance(state, dict) else {}
        legs = state.get("legs")
        has_legs = isinstance(legs, list)
        legs_sum = sum(legs) if has_legs else 0
        busted = bool(preview.get("preview_busted"))
        over = bool(preview.get("preview_over"))
        success = bool(preview.get("preview_success"))
        # One game without legs is won: the dart may be the winner's, or the last miss of the
        # player who had the rest of the finisher's round. Said once, also when the others play on.
        ending = self._winners_own(state) if state.get("winner") and not has_legs and not self._win_known else []
        each = bool(self.settings.get()["each_dart"])
        cap = preview.get("visit_cap") or 3

        # Darts after the winning dart are applied to the next leg, so the sum stays
        # put. Keep the game shot or match shot; do not replace it with a total or a bust.
        if (self._checkout_at is not None and has_legs
                and legs_sum == self._checkout_at):
            return
        if busted:
            self._speak(preview, visit_phrase(
                busted=True, over=False, match=False, legs_won=0, solo=False,
                total=None, rng=self.rng, voice=self._voice()) + ending, "bust")
            self._abandon_checkout(legs_sum, has_legs)
            return
        if over and has_legs:
            self._speak(preview, visit_phrase(
                busted=False, over=True, match=True, legs_won=legs_sum, solo=False,
                total=None, rng=self.rng, voice=self._voice()) + self._winners_own(state), "checkout")
            self._legs_sum = legs_sum
            self._checkout_at = legs_sum
            return
        # A non-winning leg resets the sub-games, so preview_over stays false.
        # The legs total growing is the checkout.
        if has_legs and legs_sum > self._legs_sum:
            self._speak(preview, visit_phrase(
                busted=False, over=True, match=False, solo=False, legs_won=legs_sum,
                total=None, rng=self.rng, voice=self._voice()), "checkout")
            self._legs_sum = legs_sum
            self._checkout_at = legs_sum
            return
        if success and not has_legs:
            # also while the others still have their turn of this round: the finish is a finish
            self._speak(preview, visit_phrase(
                busted=False, over=True, match=False, legs_won=0, solo=True,
                total=None, rng=self.rng, voice=self._voice()) + ending, "checkout")
            self._abandon_checkout(legs_sum, has_legs)
            return
        if not each and len(scores) == cap:
            # the darts before the double that opens the player scored nothing
            total = sum(points(s) for s in scores[preview.get("preview_unopened") or 0:])
            self._speak(preview, visit_phrase(
                busted=False, over=False, match=False, legs_won=0, solo=False,
                total=total, rng=self.rng, voice=self._voice()) + ending, "total")
            self._abandon_checkout(legs_sum, has_legs)
            return
        if ending:
            self._speak(preview, ending, "game_over")
            return
        self._clear_spoken(preview, legs_sum, has_legs)

    def _abandon_checkout(self, legs_sum, has_legs) -> None:
        # The leg call is no longer this visit's phrase. Hear the next real leg.
        if self._checkout_at is not None and has_legs:
            self._legs_sum = legs_sum
        self._checkout_at = None

    def _clear_spoken(self, preview, legs_sum, has_legs) -> None:
        # An empty phrase still publishes once, so a queued call is dropped.
        if self._visit_cid is None:
            return
        was_leg = self._checkout_at is not None
        cid = self._emit(clips=[], reason=self._visit_reason or "total",
                         player=preview.get("player"), visit=self._visit,
                         replaces=self._visit_cid, preview=preview)
        if cid is None:
            return
        self._visit_canon = None
        self._visit_cid = None
        self._visit_reason = None
        self._checkout_at = None
        if was_leg and has_legs:
            self._legs_sum = legs_sum

    def _other_visit(self, preview) -> None:
        if not preview.get("preview_over"):
            self._clear_spoken(preview, None, False)
            return
        state = preview.get("preview_state")
        state = state if isinstance(state, dict) else {}
        legs = state.get("legs")
        if isinstance(legs, list):
            clips = visit_phrase(
                busted=False, over=True, match=True, legs_won=sum(legs), solo=False,
                total=None, rng=self.rng, voice=self._voice())
        else:
            clips = visit_phrase(
                busted=False, over=True, match=False, legs_won=0, solo=True,
                total=None, rng=self.rng, voice=self._voice())
        clips = (clips + self._winners_own(state)
                 + game_over_extras(self._mode, state, self._mode in _PARTY, self.rng, self._voice()))
        self._speak(preview, clips, "checkout")

    def _speak(self, preview, clips, reason) -> None:
        if not clips:
            return
        canon = _canon(clips)
        if canon == self._visit_canon:
            return
        cid = self._emit(clips=clips, reason=reason, player=preview.get("player"),
                         visit=self._visit, replaces=self._visit_cid, preview=preview)
        if cid is None:
            return
        self._visit_canon = canon
        self._visit_cid = cid
        self._visit_reason = reason

    def _emit(self, *, clips, reason, player, visit, replaces, preview) -> int | None:
        if not self._audible():
            return None
        self._cid += 1
        if isinstance(preview, dict) and "run_id" in preview:
            run_id = preview["run_id"]
        else:
            run_id = self.run_id()
        self.publish({
            "cid": self._cid,
            "clips": list(clips),
            "sinks": list(self.settings.sinks(bool(self.online()))),
            "volume": float(self.settings.get()["volume"]),
            # which voice: the tablet and the Pi speaker each load the clips themselves
            "voice": self._voice(),
            "reason": reason,
            "player": player,
            "visit": visit,
            "replaces": replaces,
            "run_id": run_id,
        })
        return self._cid
