"""Turn one game moment into pack stems (Soundpack v2).

Variants are chosen here, once, with the caller's rng. Stems are the ACTIVE voice's: a v2 pack
lists its own in pack.json; a v1 pack (no pack.json) speaks pack_ljspeech.txt. A moment whose stem
the voice does not have says nothing — never a broken call, and on a v1 pack no new rng draw.
"""
import json
import os
import random

from trainer.caller import voices
from trainer.games.finish import BOGEY
from trainer.identity import normalize_player

_PACK_PATH = os.path.join(os.path.dirname(__file__), "pack_ljspeech.txt")
PLAYERS_PREFIX = "players/"


def _load_stems(path: str) -> frozenset[str]:
    with open(path, encoding="utf-8") as f:
        return frozenset(line.strip() for line in f if line.strip())


# The v1 manifest (LJSpeech, Thorsten): every v1 voice uses these names.
STEMS: frozenset[str] = _load_stems(_PACK_PATH)

_scan_cache: dict[str, tuple[int, frozenset[str]]] = {}


def stems(voice: str | None = None) -> frozenset[str]:
    """The voice's stems: pack.json's list; a pack.json without one, the folder's clips; a v1
    pack (or no voice), the v1 manifest."""
    meta = voices.pack_meta(voice) if voice else {}
    if not meta:
        return STEMS
    if meta.get("stems"):
        return meta["stems"]
    folder = voices.voice_dir(voice)
    try:
        stamp = os.stat(folder).st_mtime_ns
    except OSError:
        return frozenset()
    hit = _scan_cache.get(folder)
    if hit and hit[0] == stamp:
        return hit[1]
    found = set()
    for name in os.listdir(folder):
        stem, _, ext = name.rpartition(".")
        if ext in voices.EXTS and voices.STEM_RE.fullmatch(stem):
            found.add(stem)
    _scan_cache[folder] = (stamp, frozenset(found))
    return _scan_cache[folder][1]


def has(stem: str, voice: str | None = None) -> bool:
    """The voice has this stem, or one of its `{stem}+{n}` variants."""
    have = stems(voice)
    return stem in have or bool(_siblings(stem, have))


# Ring letter → stem prefix. The number is the sector, not an allowlist of the twenties.
_RING_PREFIX = {"S": "", "D": "d", "T": "t"}
_SPECIAL_STEMS = {"BULL": "bullseye", "25": "bull", "MISS": "0"}


def _siblings(key: str, have: frozenset[str] = STEMS) -> list[str]:
    """Pack stems of the form `{key}+{integer}`. `gameshot_l2_n` is not a sibling of `gameshot`."""
    prefix = key + "+"
    n = len(prefix)
    found = [stem for stem in have if stem.startswith(prefix) and stem[n:].isdigit()]
    found.sort()
    return found


def variant(key: str, rng: random.Random, voice: str | None = None) -> str:
    """`key`, or one of its existing `{key}+{integer}` siblings."""
    have = stems(voice)
    choices = _siblings(key, have)
    if key in have:
        choices.insert(0, key)
    if not choices:
        return key
    return rng.choice(choices)


def moment(key: str, rng: random.Random, voice: str | None = None) -> list[str]:
    """One v2 callout ("closed", "life_lost", …): its variant when the voice has it, else []
    — with no rng draw, so a v1 pack's calls stay exactly what they were."""
    return [variant(key, rng, voice)] if has(key, voice) else []


def voice_dir(voice: str | None = None) -> str:
    return voices.voice_dir(voice)


# path -> ((mtime_ns), parsed map); one stat per name call, a re-read only when the pack changes.
_players_cache: dict[str, tuple[int, dict[str, str]]] = {}


def _read_players(path: str) -> dict[str, str] | None:
    """A players.json: player name -> clip STEM (any of the three extensions stripped). None
    when the file is not there."""
    try:
        stamp = os.stat(path).st_mtime_ns
    except OSError:
        return None
    hit = _players_cache.get(path)
    if hit and hit[0] == stamp:
        return hit[1]
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
    except (OSError, ValueError):
        print("[caller] unreadable %s" % path, flush=True)
        raw = {}
    parsed: dict[str, str] = {}
    if isinstance(raw, dict):
        for k, v in raw.items():
            if isinstance(k, str) and isinstance(v, str):
                stem, dot, ext = v.rpartition(".")
                clip = stem if dot and ext in voices.EXTS else v
                if voices.STEM_RE.fullmatch(clip):
                    parsed[normalize_player(k)] = clip
    _players_cache[path] = (stamp, parsed)
    return parsed


def players_map(voice: str | None = None) -> dict[str, str]:
    """The pack's names: player name -> clip stem ("Ann" -> "ada"). v2 keeps them in
    `players/players.json`, v1 in `players.json` at the root; neither gives {}."""
    v2 = _read_players(os.path.join(voice_dir(voice), "players", "players.json"))
    if v2 is not None:
        return v2
    v1 = _read_players(os.path.join(voice_dir(voice), "players.json"))
    return v1 or {}


def name_stem(player: str | None, voice: str | None = None) -> str | None:
    """The clip for a player's name: `players/<stem>` from a v2 pack's players/ folder, or a v1
    pack's mapped / same-named base stem. A v2 pack never falls back to a base clip, so a player
    called "Bull" is never announced as the outer bull. An unknown name gives None."""
    if not isinstance(player, str) or player == "":
        return None
    norm = normalize_player(player)
    folder = os.path.join(voice_dir(voice), "players")
    v2 = _read_players(os.path.join(folder, "players.json"))
    if v2 is not None or voices.pack_meta(voice).get("format") == 2:
        clip = (v2 or {}).get(norm) or norm
        if voices.clip_file(voice, clip, players=True) is not None:
            return PLAYERS_PREFIX + clip
        return None
    have = stems(voice)
    clip = (_read_players(os.path.join(voice_dir(voice), "players.json")) or {}).get(norm)
    if clip is not None and clip in have:
        return clip
    return norm if norm in have else None


def dart_stem(score: str, voice: str | None = None) -> str | None:
    """Per-dart clip: `S20`→`20`, `D20`→`d20`, `T20`→`t20`, and the same for every sector 1–20."""
    stem = _SPECIAL_STEMS.get(score)
    if stem is None and len(score) >= 2 and score[0] in _RING_PREFIX:
        sector = score[1:]
        if sector.isdigit() and sector == str(int(sector)) and 1 <= int(sector) <= 20:
            stem = _RING_PREFIX[score[0]] + sector
    if stem is not None and stem in stems(voice):
        return stem
    return None


def game_start_phrase(mode: str, extra: dict, opener: str | None,
                      rng: random.Random, voice: str | None = None,
                      pressure: bool = False, own: str | None = None) -> list[str]:
    # `own` is the player's own recording: it stands in for the name.
    # Order: bull-off, then the handover, then a resumed game, then a plain start.
    if mode == "bulloff":
        return [variant("bulling_start", rng, voice)]
    if extra.get("after_bulloff"):
        phrase: list[str] = []
        name = own or name_stem(opener, voice)
        if name is not None:
            phrase.append(name)
        phrase.append(variant("bulling_end", rng, voice))
        phrase.append(variant("gameon", rng, voice))
        return phrase
    if extra.get("resumed"):
        return []
    phrase = [variant("gameon", rng, voice)]
    name = own or name_stem(opener, voice)
    if name is not None:
        phrase.append(name)
    if pressure:
        phrase += moment("pressure", rng, voice)
    return phrase


def visit_phrase(*, busted: bool, over: bool, match: bool, legs_won: int, solo: bool,
                 total: int | None, rng: random.Random, voice: str | None = None) -> list[str]:
    if busted:
        return [variant("busted", rng, voice)]
    if over and match:
        return [variant("matchshot", rng, voice)]
    if over and solo:
        return [variant("gameshot", rng, voice)]
    if over:
        numbered = f"gameshot_l{legs_won}_n"
        if numbered in stems(voice):
            return [numbered]
        return [variant("gameshot", rng, voice)]
    if total is not None:
        key = str(total)
        # v2's flair ("Maximum, one eighty!"): drawn only where the pack has a sibling, so a v1
        # pack's totals stay a plain stem and take nothing from the rng.
        return [variant(key, rng, voice) if _siblings(key, stems(voice)) else key]
    return []


def need_phrase(player: str | None, remaining: int, double_out: bool, rng: random.Random,
                voice: str | None = None, own: str | None = None) -> list[str]:
    # Double-out: 2..170 except bogeys. Straight-out: 2..170. 1 and >170 are not finishes.
    if remaining < 2 or remaining > 170:
        return []
    if double_out and remaining in BOGEY:
        return []
    # a voice without the number (Soundpack v2 has no straight-out bogeys, c_159…c_169) says
    # nothing, rather than "you require" and then silence
    if f"c_{remaining}" not in stems(voice):
        return []
    phrase: list[str] = []
    name = own or name_stem(player, voice)
    if name is not None:
        phrase.append(name)
    phrase.append(variant("you_require", rng, voice))
    phrase.append(f"c_{remaining}")
    return phrase


# ── the v2 OCD moments: each [] on a voice without the stem ─────────────────────────────────

def deciding_leg_phrase(rng, voice=None):
    return moment("deciding_leg", rng, voice)


def bounce_out_phrase(rng, voice=None):
    return moment("bounce_out", rng, voice)


def visit_pattern_phrase(scores: list[str], mode: str | None, rng, voice=None) -> list[str]:
    """A whole visit's shape: three bulls (hat trick), three darts in one double or treble bed
    (three in a bed), or — in Cricket — three different trebles of 15–20 (white horse)."""
    if len(scores) != 3:
        return []
    if all(s in ("BULL", "25") for s in scores):
        return moment("hat_trick", rng, voice)
    if len(set(scores)) == 1 and scores[0][:1] in ("D", "T"):
        return moment("three_in_a_bed", rng, voice)
    if mode == "cricket":
        trebles = {s for s in scores if s[:1] == "T" and s[1:].isdigit() and 15 <= int(s[1:]) <= 20}
        if len(trebles) == 3:
            return moment("white_horse", rng, voice)
    return []


def state_moment_phrase(mode: str | None, before: dict | None, after: dict | None,
                        thrower: int | None, rng, voice=None) -> list[str]:
    """What the game's state says just happened (structured fields, never display text):
    Cricket / Scram closed a number or swapped halves, Beat the Score set a new bar or took a
    life, Killer armed a killer / took a life / knocked a seat out, Gotcha reset someone, Golf
    banked a hole in one or a birdie, Closest to the Pin decided a round."""
    if not isinstance(before, dict) or not isinstance(after, dict) or before.get("game") != after.get("game"):
        return []
    g = after.get("game")
    if g == "scram":
        if after.get("half", 1) > before.get("half", 1):
            return moment("half_time", rng, voice)
        if len(after.get("closed") or []) > len(before.get("closed") or []):
            return moment("closed", rng, voice)
    if g == "cricket":
        # "Closed" is a DEAD number: every player has its three marks. The game's per-player
        # `closed` only says one player has them — the first to get there has OPENED it (the first player to hit a number has opened it, so the caller must not say closed). Alone,
        # your own three marks close it. "Open!" (soundpack 2.1.0) is a number NOBODY had
        # becoming someone's; a second of three players getting there is no news. A pack without
        # the `opened` clip stays silent there, as before.
        def count(st, pick):
            rows = [p.get("closed") or [] for p in (st.get("per_player") or []) if isinstance(p, dict)]
            if not rows:
                return 0
            return sum(1 for i in range(min(len(r) for r in rows)) if pick(r[i] for r in rows))
        if count(after, all) > count(before, all):
            return moment("closed", rng, voice)
        if count(after, any) > count(before, any):
            return moment("opened", rng, voice)
    if g in ("beat_score", "killer"):
        out = [not a for a in (after.get("alive") or [])]
        was = [not a for a in (before.get("alive") or [])]
        if sum(out) > sum(was):
            return moment("eliminated", rng, voice)
        if sum(after.get("lives") or []) < sum(before.get("lives") or []):
            return moment("life_lost", rng, voice)
        if g == "killer" and sum(1 for k in (after.get("is_killer") or []) if k) > \
                sum(1 for k in (before.get("is_killer") or []) if k):
            return moment("killer", rng, voice)
        if g == "beat_score" and (before.get("bar") or 0) > 0 and (after.get("bar") or 0) > (before.get("bar") or 0):
            return moment("new_bar", rng, voice)
    if g == "gotcha" and after.get("gotcha") and after.get("gotcha") != before.get("gotcha"):
        return moment("gotcha", rng, voice)
    if g == "golf":
        a, b = after.get("hole_scores") or [], before.get("hole_scores") or []
        if len(a) > len(b) and a:
            # par is 3 a hole (games/golf.py: double = 1 stroke, treble = 2)
            if a[-1] == 1:
                return moment("hole_in_one", rng, voice)
            if a[-1] == 2:
                return moment("birdie", rng, voice)
    if g == "pin_sniper":
        a, b = after.get("last_round") or [], before.get("last_round") or []
        if a and a != b and any(isinstance(r, dict) and r.get("won") for r in a):
            return moment("closest", rng, voice)
    return []


def game_over_extras(mode: str | None, state: dict | None, party: bool, rng, voice=None) -> list[str]:
    """After the game's own end call: a Pressure drill's stake (met / forfeit), and a friendly
    "well played" after a party game."""
    out: list[str] = []
    if isinstance(state, dict) and state.get("pressure"):
        from trainer.stats.pressure import stake
        s = stake({"config": {"pressure": True}, "status": "finished", "mode": mode, "summary": state})
        if s is not None:
            out += moment("target_met" if s["passed"] else "forfeit", rng, voice)
    if party:
        out += moment("well_played", rng, voice)
    return out


# Builders for moments the board has no trigger for: the 3-block session lives on the tablet,
# a personal best is found on the result screen, and no game here plays sets. Ready for the
# hook that comes with them; nothing calls them yet.
def next_block_phrase(rng, voice=None):
    return moment("next_block", rng, voice)


def session_complete_phrase(rng, voice=None):
    return moment("session_complete", rng, voice)


def new_best_phrase(rng, voice=None):
    return moment("new_best", rng, voice)
