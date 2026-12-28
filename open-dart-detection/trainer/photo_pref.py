"""Whether this board sends dart photos.

The choice lives in settings.json on the data dir so it survives a restart.
No file, or a file with no choice, keeps sending: an upgraded board does not
stop. A file that cannot be read stops sending, because the owner's choice is
unknown and a photo cannot be taken back. DT_SEND_PHOTOS wins over the file
when it is set, using the same spellings as every other DT_* flag. A set value
that cannot be read stops sending.

A round that must not send pictures holds a `no-photos` marker in its folder.
The marker is the only record of that decision, and it stays for the life of
the session.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from trainer import frames_io
from trainer.params import _FLAG_OFF, _FLAG_ON

KEY = "send_dart_photos"
MARKER = "no-photos"
NO_PHOTOS = "No dart photos are sent."
GLOBAL_MAY_MISS = "Scores may not appear on Global."
_ENV_UNREADABLE_LOGGED = False
# Held from the decision "these pictures leave" to the last queued job, and while the switch marks
# the round in play. Marking in between would delete pictures of a visit that is just leaving.
QUEUE_LOCK = threading.RLock()


def env_raw() -> str | None:
    raw = os.environ.get("DT_SEND_PHOTOS")
    if raw is None:
        return None
    text = str(raw).strip()
    return text if text else None


def env_unreadable() -> bool:
    raw = env_raw()
    if raw is None:
        return False
    v = raw.lower()
    return v not in _FLAG_ON and v not in _FLAG_OFF


def env_choice() -> bool | None:
    raw = env_raw()
    if raw is None:
        return None
    v = raw.lower()
    if v in _FLAG_OFF:
        return False
    if v in _FLAG_ON:
        return True
    return False


def log_unreadable_env(elog) -> None:
    """A set flag that cannot be read stops sending. Log that once."""
    global _ENV_UNREADABLE_LOGGED
    if _ENV_UNREADABLE_LOGGED or not env_unreadable() or elog is None:
        return
    _ENV_UNREADABLE_LOGGED = True
    elog("send_dart_photos", DT_SEND_PHOTOS=env_raw(), send_dart_photos=False, unreadable=True)


class PhotoPref:
    def __init__(self, out_dir: str):
        self.path = Path(out_dir) / "settings.json"
        self.stored = True
        self.damaged = False
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text())
        except FileNotFoundError:
            return
        except (OSError, ValueError):
            self.stored = False
            self.damaged = True
            return
        if not isinstance(raw, dict):
            self.stored = False
            self.damaged = True
            return
        if KEY not in raw:
            return
        if not isinstance(raw[KEY], bool):
            self.stored = False
            self.damaged = True
            return
        self.stored = raw[KEY]

    def reload(self) -> None:
        self.stored = True
        self.damaged = False
        self._load()

    def sending(self) -> bool:
        forced = env_choice()
        if forced is not None:
            return forced
        return self.stored

    def fixed(self) -> bool:
        return env_choice() is not None

    def set(self, value: bool) -> None:
        if not isinstance(value, bool):
            raise ValueError("send_dart_photos must be a bool")
        data = {}
        try:
            raw = json.loads(self.path.read_text())
            if isinstance(raw, dict):
                data = raw
        except (OSError, ValueError):
            data = {}
        data[KEY] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps(data, indent=2))
        os.replace(tmp, self.path)
        self.stored = value
        self.damaged = False


def photos_leave(ctx) -> bool:
    """True when a training photo may be queued. Every upload caller asks this."""
    pref = getattr(ctx, "photo_pref", None)
    if pref is None:
        return True
    return pref.sending()


def capability(submitter, name: str = "plane_a_v2") -> bool | None:
    """True, False, or None when the stats server has not answered yet."""
    if not getattr(submitter, "configured", False):
        return False
    ask = getattr(submitter, "known_capability", None)
    if not callable(ask):
        return None
    try:
        ans = ask(name)
    except Exception:  # noqa: BLE001 — an unanswered question is not a no
        return None
    if ans is True:
        return True
    if ans is False:
        return False
    return None


def view(ctx) -> dict:
    pref = ctx.photo_pref
    sending = pref.sending()
    stats_server = bool(getattr(ctx.submitter, "configured", False))
    # The server's answer for this very board. No answer yet promises nothing.
    counts = capability(ctx.submitter, "photo_free_global") is True
    note = ""
    if not stats_server:
        note = NO_PHOTOS
    elif not sending and not counts:
        note = GLOBAL_MAY_MISS
    # The owner's choice stays visible while it is off, even before the
    # server has said whether a score can be listed without pictures.
    offered = stats_server and (capability(ctx.submitter) is True or not sending)
    return {
        "send_dart_photos": sending,
        "fixed": pref.fixed(),
        "offered": offered,
        "stats_server": stats_server,
        "global_without_photos": counts,
        "note": note,
    }


def board_outbox(ctx):
    sub = getattr(ctx, "submitter", None) if ctx is not None else None
    return getattr(sub, "outbox", None)


def round_of(folder):
    p = Path(folder)
    if p.name.startswith("round-"):
        return p
    for parent in p.parents:
        if parent.name.startswith("round-"):
            return parent
    return None


def keep_here(round_dir) -> None:
    """Write the marker. Atomic and safe to call twice."""
    rd = Path(round_dir)
    rd.mkdir(parents=True, exist_ok=True)
    dest = rd / MARKER
    if dest.is_file():
        return
    tmp = rd / (".%s.tmp" % MARKER)
    tmp.write_text("")
    os.replace(tmp, dest)


def kept_here(folder) -> bool:
    """True when this round folder, or a folder inside it, is marked."""
    rd = round_of(folder)
    return rd is not None and (rd / MARKER).is_file()


def held_folders(outbox) -> set:
    if outbox is None:
        return set()
    ask = getattr(outbox, "held_folders", None)
    if callable(ask):
        try:
            return set(ask())
        except Exception:  # noqa: BLE001 — a failed ask must not delete a queued picture
            return {"*"}
    return set()


def _held(folder, held) -> bool:
    if not held:
        return False
    if "*" in held:
        return True
    try:
        want = str(Path(folder).resolve())
    except OSError:
        want = str(folder)
    return want in held or str(folder) in held


def pictures_left(folder) -> bool:
    d = Path(folder)
    if not d.is_dir():
        return False
    for path in frames_io.picture_paths(d):
        if path.is_file():
            return True
    return False


def release_pictures(folder, held=None) -> None:
    """Drop camera pictures once nothing local needs them. The label stays.

    A folder an outbox job still names keeps its pictures: the uploader removes
    them after the send.
    """
    if _held(folder, held or set()):
        return
    d = Path(folder)
    if not d.is_dir():
        return
    for path in frames_io.picture_paths(d):
        try:
            if path.is_file():
                path.unlink()
        except OSError:
            pass


def mark_round(round_dir, outbox=None) -> None:
    """Mark the round and drop pictures already there, except folders a queued job names.

    A save skips pictures when the marker is already there, and deletes any it
    wrote if the marker appears before the save ends. Marking deletes pictures
    already on disk except folders a queued job still names, so either order
    leaves no picture that no job owns.
    """
    if round_dir is None:
        return
    rd = Path(round_dir)
    keep_here(rd)
    held = held_folders(outbox)
    if not rd.is_dir():
        return
    for folder in rd.iterdir():
        if folder.is_dir():
            release_pictures(folder, held)


def mark_if_off(st, ctx) -> None:
    """A round opened, resumed or saved while sending is off is marked."""
    if ctx is None or photos_leave(ctx):
        return
    rd = getattr(st, "round_dir", None)
    if rd is not None:
        mark_round(rd, board_outbox(ctx))


def round_reopened(st, ctx) -> None:
    """Undo, a correction or Revert pull put this round back in play: more darts may land in it."""
    with QUEUE_LOCK:
        st.sent_round = None
        mark_if_off(st, ctx)


def sending_turned_off(ctx) -> None:
    """POST, copy and restore all come here. A flushed round that is no longer in play stays unmarked."""
    st = getattr(ctx, "st", None)
    if st is None or getattr(st, "round_dir", None) is None:
        return
    with QUEUE_LOCK:
        if getattr(st, "game", None) is None or st.sent_round == str(st.round_dir):
            return
        mark_round(st.round_dir, board_outbox(ctx))


def pictures_may_leave(ctx, folder) -> bool:
    return photos_leave(ctx) and not kept_here(folder)


def central_has(meta) -> bool:
    return isinstance(meta, dict) and bool(meta.get("central_queued")) and not meta.get("central_skipped")


def label_changed(new, old) -> bool:
    if not isinstance(new, dict) or not isinstance(old, dict):
        return False
    return (new.get("confirmed_mm") != old.get("confirmed_mm")
            or new.get("score") != old.get("score")
            or new.get("ring") != old.get("ring")
            or new.get("sector") != old.get("sector"))


def write_label(td, label: dict) -> None:
    d = Path(td)
    d.mkdir(parents=True, exist_ok=True)
    tmp = d / "label.json.tmp"
    tmp.write_text(json.dumps(label, indent=2))
    os.replace(tmp, d / "label.json")


def clean_stage_pictures(stage, outbox=None, sending=False) -> None:
    """At start, drop staged pictures no queued job still names.

    Walks round folders only when sending is off or a marker exists. The outbox
    is read once.
    """
    root = Path(stage)
    if not root.is_dir():
        return
    markers = list(root.glob("session-*/round-*/%s" % MARKER))
    if sending and not markers:
        return
    held = held_folders(outbox)
    if sending:
        rounds = [p.parent for p in markers]
    else:
        rounds = [rnd for sess in root.glob("session-*") if sess.is_dir()
                  for rnd in sess.glob("round-*") if rnd.is_dir()]
    for rnd in rounds:
        for folder in rnd.iterdir():
            if folder.is_dir():
                release_pictures(folder, held)


def keep_off_settings(path) -> None:
    """A restore may turn sending off. It never turns sending on."""
    p = Path(path)
    data = {}
    try:
        raw = json.loads(p.read_text())
        if isinstance(raw, dict):
            data = raw
    except (OSError, ValueError):
        data = {}
    data[KEY] = False
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2))
    os.replace(tmp, p)


def stored_is_off(path) -> bool:
    try:
        raw = json.loads(Path(path).read_text())
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    if not isinstance(raw, dict):
        return True
    if KEY not in raw:
        return False
    return raw[KEY] is not True
