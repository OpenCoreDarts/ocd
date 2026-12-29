"""TrainerContext: the wiring one trainer app instance shares across its pipeline and route
modules — injected deps (capture/ts/submitter/monitor/stats/...), scope config (rig_id, out_dir,
stage, flags) and the small infra helpers that need only this wiring. ALL mutable game state
lives on ctx.st (SessionState).

The attributes set to None in __init__ are filled in ONCE while the app is assembled
(create_app, the route mounts, __main__) and then only read. Several are the PLUGIN-FACING
surface (status_view, stamp_dirty, match_port, board_pair, plugins, events): declared here so a
plugin can rely on them existing. A plugin may also attach its own ctx.<name> objects
(trainer/plugins.py); those are the plugin's, not this class's.

Method bodies are the pre-decomposition server.py closures, verbatim."""
import contextlib
import json
import os
import threading
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from trainer import boards
from trainer.monitor_port import MonitorPort

if TYPE_CHECKING:
    from trainer.admins import Admins
    from trainer.bindings import Bindings
    from trainer.board_model import BoardModel
    from trainer.guest import GuestStore
    from trainer.photo_pref import PhotoPref


class TrainerContext:
    def __init__(self, *, st, out_dir, stage, rig_id, default_player, batch_review,
                 async_save, has_auto, capture_fn, ts_fn, submitter, monitor,
                 stats, local_lb, groups, roster, cams, calibrate_out_root,
                 calibrate_capture, elog_path, identity):
        self.st = st
        self.out_dir, self.stage, self.rig_id = out_dir, stage, rig_id
        self.default_player, self.batch_review = default_player, batch_review
        self.async_save, self.has_auto = async_save, has_auto
        self.capture_fn, self.ts_fn = capture_fn, ts_fn
        self.submitter, self.stats = submitter, stats
        self.monitor: MonitorPort | None = monitor      # None = no cameras (manual rig)
        self.local_lb, self.groups, self.roster = local_lb, groups, roster
        self.cams: tuple[int, ...] = tuple(cams)    # this board's cameras, from its device setting
        self.calibrate_out_root = calibrate_out_root
        self.calibrate_capture = calibrate_capture
        # one plain picture per camera ({cam: BGR}) beside the averaged one above; None: no running cameras to ask
        self.calibrate_single: Callable[[], dict] | None = None
        self.elog_path = elog_path
        self.control_link = None        # trainer.control.link.LinkStore, set by create_app
        # the board's own name (trainer.board_name): DT_BOARD_NAME, else the rig id, never the
        # hostname. create_app sets it; every route that names the board reads it here.
        self.board_name = rig_id
        # trainer.identity (the player crypto-identity module), or None when its crypto deps
        # are missing — every /identity route then answers 501.
        self.identity = identity
        # every upload names an ID holder by public key ("" for everyone else): stats keyed by ID
        from trainer.central_client import Submitter
        if isinstance(submitter, Submitter):
            submitter.identity_of = self.central_identity
            from trainer import send_consent
            send_consent.attach(self)      # ...and asks who said yes before it queues anything
        self.telemetry = None        # set by create_app after the pipeline exists
        self.events = None           # trainer event bus (EventBus) — set by create_app;
                                     # pipeline publishes, routes/events.py serves it
        self.caller = None           # trainer.caller.Caller — set by create_app; None in tests
        self.callouts = None         # the players' own recordings (trainer.caller.callouts), create_app
        self.recorder = None         # the window that records them (trainer.recorder), create_app
        # Which model this board should run, and the poller that fetches it. Both are set by
        # create_app / __main__ and stay None on a rig with no central: browsing a registry you
        # cannot reach is not a feature, and /models says so rather than pretending.
        self.model_pref = None
        self.model_sync = None
        # Whether dart photos leave this board. create_app sets it from the stored choice.
        self.photo_pref: PhotoPref | None = None
        self.board_model: BoardModel | None = None   # which model file, on which calibration (set by __main__)
        self.fieldab = None          # FieldabClient (set by __main__; None = not participating)
        self.fieldab_active = False  # an arm overlay is serving (maybe_swap_model defers on it)
        self._fieldab_prev = None    # (source, version) to restore when the overlay drops
        self.app_version = ""        # set by create_app (deb_version)
        self.calib_cache = {}        # orientation-confirm session frame cache
        self.tournaments = None      # TournamentRunner (set by create_app after Pipeline)
        self.match_port = None       # MatchPort plugin (off = None; set by plugin loader)
        self.sampling_ab = None      # SamplingAB (set by create_app; elog dual-writes to it)
        self.board_pair = None       # board-pairing store a plugin installs (the hosted plugin)
        self.plugins: dict = {}      # what trainer.plugins.load mounted, by name (create_app)
        # A plugin appends {id, label, script, default_enabled}. GET /plugins/ui serves the list.
        # create_app resets it to [] just before load_plugins.
        self.ui_extensions: list = []
        self.guests: GuestStore | None = None   # guest passes, set by create_app
        self.bindings: Bindings | None = None   # name <-> npub, one ID = one name (set by create_app)
        self.admins: Admins | None = None       # the board's owner and admins (set by create_app)
        self.admin_gate = None       # (request, action) -> JSONResponse | None for plugins (create_app)
        self.rig_id_auto = True        # False when DT_RIG_ID names the id (set by __main__)
        # Scoring-camera paths from --devices. Present while the cameras sleep (no fds).
        # create_app sets the configured list; this default is the shipped one.
        self.scoring_devices: list[str] = ["/dev/video0", "/dev/video2", "/dev/video4"]
        # Last loopback push from dart-room-ui. /status says "on" only while this is fresh.
        self.board_camera_on = False
        self.board_camera_at = 0.0
        self.status_view = None      #  -> /status dict, set by routes/status.mount (plugin-facing)
        self.stamp_dirty = None      # (dirty) -> None, /poll's side effects (routes/status.mount)
        self.decision_worker = None  # the rig's DecisionWorker (__main__), None in tests
        self._evidence_warned = False
        # the OTA poller runs on a background thread and writes pending_* there, while the
        # request path reads/clears them in maybe_swap_model — this lock makes that hand-off
        # race-free.
        self._pending_lock = threading.Lock()
        # Held by whatever writes the calibration files (two at once would mix their cameras) and while a
        # model that comes in reads them.
        self.calibration_lock = threading.Lock()
        self._swap_refused = None     # the waiting model that could not read the calibration (said once)

    @property
    def cal_root(self) -> str:
        """The rig's WRITABLE calibration dir: the explicit --calibrate-out-root, else
        <out_dir>/calibration. The one owner of that rule (pipeline.calib.cal_root)."""
        from trainer.pipeline.calib import cal_root
        return cal_root(self.calibrate_out_root, self.out_dir)

    @property
    def pending_version(self) -> str:
        """A downloaded model waiting for the game to go idle before it swaps in. The pane shows
        it so a model that was chosen and has not swapped in yet has an answer on screen."""
        return self.st.pending_version or ""

    def central_identity(self, name) -> "str | None":
        """The npub of `name`'s key file on this board, "" when there is none (a guest, household
        or local player — central then files them under no ID), None when this board has no
        identity support (central falls back to its name binding)."""
        if self.identity is None or not getattr(self.identity, "AVAILABLE", False):
            return None
        try:
            return self.identity.npub_of(self.out_dir, name or "")
        except Exception:
            return None

    # ── who is signed in: the ONE place that knows about guests ─────────────
    # ...and about household members: a member is on the board by a permanent pass. On the
    # board they are fully themselves (signed in, their npub on the board's own records); toward
    # central a pass player's RESULTS carry their npub and signed pass (upload_identity:
    # a pass is a delegation); reads by name (central_identity) still say "no key here", ranked kept local.
    def _live_guest(self, name, now=None, started_ts=None):
        guests = getattr(self, "guests", None)
        return guests.active(name or "", now, started_ts) if guests is not None else None

    def _live_member(self, name, now=None, started_ts=None):
        guests = getattr(self, "guests", None)
        return guests.member_active(name or "", now, started_ts) if guests is not None else None

    def _key_of(self, name):
        if self.identity is None:
            return None
        try:
            return self.identity.load(self.out_dir, name or "")
        except ValueError:                       # a damaged key file proves nothing
            return None

    def bound_npub(self, name) -> "str | None":
        """The npub this name is bound to on this board (trainer.bindings), live proof or not."""
        b = getattr(self, "bindings", None)
        return b.npub_of(name) if b is not None else None

    def old_name_of(self, name) -> "str | None":
        """For an old name of a Player ID (a rename's alias, trainer.bindings): that ID's current
        name as shown, else None. An old name is a history label only, never a player of its own
        (one npub, one row)."""
        b = getattr(self, "bindings", None)
        if b is None or not b.is_alias(name):
            return None
        return b.display_of(b.npub_of(name))

    def player_state(self, name, now=None, started_ts=None) -> str:
        """THE one answer to "who is this name on this board" (one closed
        state): "key" (a key file here), "household" or "guest" (a live pass — or, given the running
        game's start, one live when it started), "closed" (a name bound to a Player ID with no live
        proof here: a removed key, an ended guest, an ended or set-aside household pass, a name its
        player renamed away from — it cannot be played without the phone and is not a resident; an
        old name is closed but never a row of its own, old_name_of), or
        "plain" (a local player without an ID). Every "may this name play / is it a resident / is it
        signed in" question asks this."""
        if self._key_of(name) is not None:
            return "key"
        if self._live_member(name, now, started_ts) is not None:
            return "household"
        if self._live_guest(name, now, started_ts) is not None:
            return "guest"
        guests = getattr(self, "guests", None)
        if (self.bound_npub(name) is not None or self.player_is_guest(name)
                or (guests is not None and guests.member(name or "") is not None)):
            return "closed"
        return "plain"

    def player_closed(self, name, now=None) -> bool:
        """A bound name with no live proof: may not start a game (player_state)."""
        return self.player_state(name, now) == "closed"

    def player_signed_in(self, name, now=None) -> bool:
        """A key file on this board, or a live guest or household pass under that board name."""
        return self.player_state(name, now) in ("key", "guest", "household")

    def player_npub(self, name, now=None, started_ts=None) -> "str | None":
        """The key file's npub, or a live guest's or member's own (parent) npub; None for everyone
        else. `started_ts` (the running game's start) keeps a pass that ended mid-game."""
        ident = self._key_of(name)
        if ident is not None:
            return ident.npub
        g = self._live_guest(name, now, started_ts) or self._live_member(name, now, started_ts)
        return g.parent_npub if g is not None else None

    def player_is_household(self, name, now=None, started_ts=None) -> bool:
        """A household member under that board name: a live household pass (or one live when the
        running game started), and no key file of their own on this board."""
        return self.player_state(name, now, started_ts) == "household"

    def residents(self, now=None) -> list:
        """Who lives at this board (any permanent ID): every key file, then every
        live household pass — [{"npub", "name", "kind": "key" | "household"}], one row per npub.
        A key file is named by its roster row (the file name is a lossy, hashed form of the name)."""
        import time as _t
        now = _t.time() if now is None else now
        out, seen = [], set()
        ident_mod = self.identity
        if ident_mod is not None and getattr(ident_mod, "AVAILABLE", False):
            bindings = getattr(self, "bindings", None)
            by_npub = {}
            try:
                for r in self.roster.recent(10_000) if self.roster is not None else []:
                    if r.get("npub") and not r.get("guest"):
                        by_npub.setdefault(r["npub"], r["name"])
            except Exception:
                pass
            for path in ident_mod.key_files(self.out_dir):
                ident = ident_mod.load_file(path)
                if ident is None or ident.npub in seen:
                    continue
                if bindings is not None and bindings.made_here(ident.npub):
                    # a key the board made when the player was added (trainer.board_ids) is not a
                    # resident: it approves nothing, as the plain player it replaced did not
                    continue
                seen.add(ident.npub)
                stem = os.path.basename(path)[:-len(".nsec")]
                bound = bindings.name_of(ident.npub) if bindings is not None else None
                out.append({"npub": ident.npub, "name": bound or by_npub.get(ident.npub, stem), "kind": "key"})
        guests = getattr(self, "guests", None)
        for g in guests.members(now) if guests is not None else []:
            if g.parent_npub not in seen:
                seen.add(g.parent_npub)
                out.append({"npub": g.parent_npub, "name": g.display, "kind": "household"})
        return out

    GUEST_RESUME_S = 6 * 3600

    def guest_pass_ended_long_ago(self, name, now=None) -> bool:
        """A guest whose pass ended more than six hours ago: their old game is not resumed — the
        grace covers the game that was running, not one left open for days."""
        import time as _t
        guests = getattr(self, "guests", None)
        if guests is None or not self.player_is_guest(name):
            return False
        end = guests.ended_at(name)
        now = _t.time() if now is None else now
        return end is not None and now - end > self.GUEST_RESUME_S

    def local_stats_config(self, cfg, players) -> dict:
        """The config the board's OWN stats store for a game: the game's config plus, for every
        player this board knows by key (a key file or a live guest), their npub — the data that
        lets local history follow a person rather than a name later. Never sent to central: the
        uploaded config stays `cfg` (a guest's identity stays on the board)."""
        ids = self.record_play_ids(players)
        npubs = {k: v["npub"] for k, v in ids.items()}
        if not npubs:
            return dict(cfg or {})
        # `player_ids`: who each ID'd player was at the start (name sent, since when, the pass) —
        # what a resumed game's uploads read back (play_ids_from_config). Public data only.
        return {**(cfg or {}), "player_npubs": npubs, "player_ids": ids}

    # ── who played: fixed at PLAY time  ───────────────────────────────────
    def identity_record(self, name, now=None) -> "dict | None":
        """Who `name` is on this board right now, as an upload names them: {"npub", "name" (the name
        sent to central: the board name of a key holder, a pass's own SIGNED name — never a host-typed
        board name), "name_ts" (when that name took effect: the binding's time for a key, the pass's
        created_at for a pass; absent when unknown), "grant_id" (a pass)}; None for no ID."""
        ident = self._key_of(name)
        b = getattr(self, "bindings", None)
        if ident is not None:
            rec = {"npub": ident.npub, "name": (b.display_of(ident.npub) if b is not None else None) or name}
            since = b.since(name) if b is not None else None
            if since is not None:
                rec["name_ts"] = int(since)
            return rec
        g = self._live_guest(name, now) or self._live_member(name, now)
        if g is None:
            return None
        rec = {"npub": g.parent_npub, "name": g.name, "grant_id": g.grant_id}
        evt = self.guests.event(g.grant_id) if self.guests is not None else None
        if isinstance(evt, dict) and isinstance(evt.get("created_at"), int):
            rec["name_ts"] = evt["created_at"]
        return rec

    def record_play_ids(self, players) -> dict:
        """At a game's start: who each player IS (identity_record), kept on the session for every
        upload of this game, and returned for the board's own games row."""
        norm = self.identity.normalize_player if self.identity else (lambda s: str(s).strip().lower())
        ids = {}
        for p in players or []:
            rec = self.identity_record(p)
            if rec:
                ids[norm(p)] = rec
        self.st.play_ids = ids
        return ids

    def play_ids_from_config(self, cfg) -> dict:
        """A resumed game's recorded ids, from its games row (local_stats_config)."""
        cfg = cfg if isinstance(cfg, dict) else {}
        ids = cfg.get("player_ids")
        if isinstance(ids, dict):
            return {k: v for k, v in ids.items() if isinstance(v, dict) and str(v.get("npub", "")).startswith("npub1")}
        npubs = cfg.get("player_npubs")                    # a games row from before player_ids
        return {k: {"npub": v, "name": k} for k, v in (npubs or {}).items()
                if isinstance(v, str) and v.startswith("npub1")} if isinstance(npubs, dict) else {}

    def play_identity(self, name) -> "dict | None":
        """Who `name` was when the running game started; None for no ID then. Without a recorded
        start (no game on this process) it is who they are now — the moment of play."""
        ids = getattr(self.st, "play_ids", None)
        if ids is None:
            return self.identity_record(name)
        norm = self.identity.normalize_player if self.identity else (lambda s: str(s).strip().lower())
        return ids.get(norm(name or ""))

    def play_npub(self, name) -> str:
        """The npub `name` played this game with, "" for none (an explicit "no ID" for central)."""
        rec = self.play_identity(name)
        return rec["npub"] if rec else ""

    def played_on_a_pass(self, name) -> bool:
        """`name` played this game on a guest or household pass (recorded at the start): their games
        stay off Global until delegation, as a name-only player's do."""
        rec = self.play_identity(name)
        return bool(rec and rec.get("grant_id"))

    def upload_identity(self, name) -> dict:
        """The fields an upload of `name`'s game carries: `player_npub` ("" = no ID: central keeps the
        row off Global, see post_board), and for an ID'd player the name only the player sets
        (`player`), `name_ts`, and for a pass game the player's own signed pass (`player_pass`, the
        delegation central checks: this npub let this board play as them)."""
        rec = self.play_identity(name)
        if not rec:
            return {"player_npub": ""}
        out = {"player_npub": rec["npub"], "player": rec.get("name") or name}
        if rec.get("name_ts") is not None:
            out["name_ts"] = rec["name_ts"]
        evt = self.guests.event(rec["grant_id"]) if rec.get("grant_id") and self.guests is not None else None
        if isinstance(evt, dict):
            out["player_pass"] = evt
        return out

    def player_is_guest(self, name) -> bool:
        """A name with a guest pass on record (live or ended), or a guest row in the roster. The pass
        store decides: the roster row can be removed with ✕, and a guest must never turn into a
        resident by that (a removed live guest played ranked as a resident). A name that
        lives here now with a household pass is a member, not a guest, whatever its old passes were."""
        if self._live_member(name) is not None or self._key_of(name) is not None:
            return False                 # a key file here now: their ID is on the board
        guests = getattr(self, "guests", None)
        if guests is not None and guests.by_display(name) is not None:
            return True
        roster = getattr(self, "roster", None)
        return roster is not None and hasattr(roster, "guest_row") and roster.guest_row(name) is not None

    def player_guest_locked(self, name, now=None) -> bool:
        """A guest whose pass has ended (or whose pass file is gone): may not start a game."""
        return self.player_is_guest(name) and self._live_guest(name, now) is None

    def central_key(self, name) -> "str | None":
        """The key central lists this name's player under (None: no ID). THE one resolver name <->
        npub <-> old names: a name bound here (its current name, an old name, a
        removed key, a pass) is its npub's; else a key file here."""
        if self.identity is None or not getattr(self.identity, "AVAILABLE", False):
            return None
        npub = self.bound_npub(name) or self.central_identity(name)
        if not npub:
            return None
        return self.identity.central_key(npub)

    def name_aliases(self) -> dict:
        """Every old name -> its npub's current name (normalised; empty when nobody renamed): what
        the board's readers of stats.db file an old name's history under."""
        b = getattr(self, "bindings", None)
        return b.aliases() if b is not None else {}

    def previous_ids(self) -> dict:
        """Every freed name -> its previous IDs (trainer.bindings.previous_ids): what the board's readers
        of stats.db file a freed name's old games under, so they stay the old ID's."""
        b = getattr(self, "bindings", None)
        return b.previous_ids() if b is not None else {}

    def canonical_name(self, name) -> str:
        """The current name of `name`'s player (an old name's current one), normalised."""
        b = getattr(self, "bindings", None)
        return b.canonical(name) if b is not None else str(name or "").strip().lower()

    def seat_groups(self, player=None, npub=None) -> list:
        """[{hash, name}] one seat counts for: the board's own groups, and the groups the seat's player
        (`npub`, as they played) is a member of. No npub: the board's only."""
        groups = self.groups.list()
        roster = getattr(self, "roster", None)
        if player and npub and roster is not None:
            groups = groups + roster.groups_of(player, npub)
        return groups

    def tags(self, extra=None, player=None, npub=None):
        """The scope tags of one seat's row: this board and the seat's groups (seat_groups)."""
        return boards.board_tags(self.rig_id, self.seat_groups(player, npub), extra=extra)

    def dart_groups(self, player=None, npub=None) -> list[str]:
        """The group hashes a seat's dart carries (`context.groups`): the same set as that seat's score row's
        `group:` tags, so central counts a member's 180s and 140+ visits win or lose."""
        out: list[str] = []
        for g in self.seat_groups(player, npub):
            if g.get("hash") and g["hash"] not in out:
                out.append(g["hash"])
        return out

    def post_board(self, payload, extra_tags=None):
        """ONE exit for every board row: same payload to central and the local board.

        `extra_tags` merges onto the scope tags (board/group) — used for cricket `variant:*`
        so one game_mode keeps three clean boards without mode-string fragmentation."""
        if payload.get("metric") is None:
            return
        extra = list(extra_tags or [])
        player = payload.get("player")
        from trainer import send_consent
        if send_consent.stays_here(self, self.st, player):
            payload["tags"] = self.tags([*extra, boards.NO_GLOBAL_TAG], player=player, npub="")
            self.local_lb.add(payload, self.ts_fn())
            return
        who = self.upload_identity(player)
        from trainer.m13_send import consent_fields, off_global
        npub = who.get("player_npub") or ""
        if type(npub) is not str:
            npub = ""
        # A consenting seat is unmarked only when this central advertises delegation and the
        # clock is reliable. The pass still travels. A board with no K keeps today's
        # marks, including a pass seat staying off Global.
        if off_global(self, player, npub=npub, roster_off=send_consent.off_global_here(self, self.st, player),
                      on_pass=self.played_on_a_pass(player)):
            extra.append(boards.NO_GLOBAL_TAG)
        payload["tags"] = self.tags(extra, player=player, npub=who.get("player_npub"))
        # the upload's own copy: who played (fixed at play time) and the name only the player sets;
        # the board's own list keeps its board name. A consenting seat also names its pass id
        # and when the game started — both, or neither.
        upload = {**send_consent.without_names(self, self.st, payload), **who}
        played = getattr(getattr(self, "st", None), "game_started_ts", None)
        upload.update(consent_fields(self, player, played))
        self.submitter.post_highscore(upload)
        self.local_lb.add(payload, self.ts_fn())

    def elog(self, ev_type, **kw):
        """Append one structured decision record (best-effort; never on the hot path's critical
        section, never raises). The raw material for event-reliability measurement.

        When the motion-sampling A/B is armed, verdict-relevant types are also dual-written to
        the durable SD log (`sampling_ab/events.jsonl`) so a reboot that clears /dev/shm cannot
        wipe the months-long window.
        """
        rec = {"ts": time.time(), "type": ev_type, **kw}
        try:
            with open(self.elog_path, "a") as f:
                f.write(json.dumps(rec, default=str) + "\n")
        except Exception:
            pass       # the decision log IS the error channel; there is nowhere to report its own
        sab = self.sampling_ab
        if sab is not None and sab.enabled:
            try:
                sab.append_evidence(rec)
            except Exception as e:
                if not self._evidence_warned:        # once: this runs on every decision record
                    self._evidence_warned = True
                    print("[trainer] sampling A/B evidence write failed (%s: %s) — the durable "
                          "A/B log is missing records" % (type(e).__name__, e), flush=True)

    def signals(self, emitted):
        """Both trigger arms for the decision log, or {} when there is no A/B-aware monitor
        (manual rig / tests without a monitor). emitted distinguishes the FSM-fired path (peaks =
        snapshot at emit) from the human-forced path (peaks = running episode)."""
        if self.monitor is not None:
            try:
                return self.monitor.signals(emitted)
            except Exception:
                return {}
        return {}

    def stats_safe(self, fn):
        """A stats.db error must never cost the dart — label.json and the central submit have
        already happened / still happen. Log it and move on."""
        if self.stats is None:
            return
        try:
            fn()
        except Exception as e:
            self.elog("error", where="stats", err=str(e))
            # ...and make it VISIBLE: the decision log alone let a board save no
            # stats for a day while every dart looked fine. Only a write the DB refused counts —
            # a bug in a stats call is not "your stats are not being saved".
            import sqlite3
            if isinstance(e, sqlite3.Error):
                from trainer.stats.store import describe_write_error
                path = getattr(self.stats, "path", "stats.db")
                try:
                    self.stats.write_error = describe_write_error(path, e)
                except Exception:
                    pass
        else:
            if getattr(self.stats, "write_error", None):
                self.stats.write_error = None

    @property
    def online_match(self):
        """Deprecated alias for match_port. Every trainer reader uses match_port; this stays
        until the hosted plugin (a separately shipped deb that still sets and reads
        ctx.online_match) moves to match_port AND the trainer raises its bridge floor past
        that release — removing it first breaks every rig with an older bridge."""
        return self.match_port

    @online_match.setter
    def online_match(self, value):
        self.match_port = value

    def touch(self):
        """The visit/game changed — every client's view is now stale until it re-reads. See
        SessionState.rev: /poll's event is a destructive read, so `rev` is how a client that lost
        the race finds out a dart landed."""
        self.st.rev += 1
        mp = self.match_port
        if mp is not None:
            try:
                if mp.live():
                    mp.on_state_changed()
            except Exception as e:  # a plugin must never break the FSM
                self.elog("error", where="match_port.on_state_changed", err=str(e))

    def idle_boundary(self) -> bool:
        """The ONLY moments a model may change under the player (OTA hot-swap AND fieldab arm
        apply share this — one helper so the two definitions of idle cannot diverge): no
        game running, no un-committed visit state, no pending correction/dispute."""
        st = self.st
        game_idle = st.game is None or getattr(st.game, "is_over", False)
        return (game_idle and not st.visit_buf and not st.held and not st.history
                and st.pending is None and st.pending_takeout is None
                and st.takeout_confirm is None and not st.disputed)

    def bounce_session(self):
        """Fieldab arm boundary: finish this session and mint a fresh one IN-PROCESS, so every
        (session, model_version) block is single-arm (switching arms without bouncing
        mixed sessions). Mutates st in place — same SessionState object, every reference stays
        valid. Keeps empty_anchor (it describes the physical board, not the session) and the
        process-lifetime event log (an upload buffer with a telemetry cursor, not a session
        artifact). Only ever
        called under _pending_lock at an idle boundary."""
        from trainer import throw_store
        st = self.st
        ts = self.ts_fn()
        base = os.path.join(self.stage, "session-%s" % ts)
        if os.path.exists(base):
            n = 1
            while os.path.exists("%s-b%d" % (base, n)):
                n += 1
            ts = "%s-b%d" % (ts, n)
        st.session_dir = throw_store.new_session(self.stage, ts)
        st.round_idx, st.round_dir = 0, None
        st.throw_in_visit, st.throws_in_session = 0, 0
        st.history.clear()
        st.visit_buf.clear()
        st.visit_frames.clear()
        st.held.clear()
        st.last_flushed.clear()
        st.revert_open = {}
        st.pending_out_of_turn.clear()
        st.pending, st.ref_frames = None, None
        st.game, st.mode, st.finished, st.run_id = None, None, False, ""
        st.play_ids = None
        st.origin = "bounce"                # this session exists because an arm flipped, not
        # because the process started — see SessionState.origin for why that distinction is
        # load-bearing for a field A/B.
        self.elog("session_bounce", session_id=st.session_dir.name)
        self.touch()

    def _on_current_geometry(self, source, version) -> bool:
        """Give a model that is about to serve the calibration as it is now: it was built when it was downloaded, and
        the board may have been calibrated since. False when it cannot read it: the serving model goes on, and the
        next idle moment asks again. Never raises, this runs in the decision loop."""
        try:
            if hasattr(source, "reload"):
                source.reload()
        except Exception as e:  # noqa: BLE001
            if self._swap_refused is not source:
                self._swap_refused = source
                self.elog("error", where="model_swap_reload", err=str(e))
                print("[trainer] model %s waits: it cannot read the calibration (%s)" % (version, e), flush=True)
            return False
        self._swap_refused = None
        return True

    @contextlib.contextmanager
    def _calibration_at_rest(self):
        """True while no calibration is being written, and none starts inside the block. False: half of the
        files may be new already, so no model comes in now. The next idle moment asks again."""
        free = self.calibration_lock.acquire(blocking=False)
        try:
            yield free
        finally:
            if free:
                self.calibration_lock.release()

    def maybe_swap_model(self):
        """Apply a downloaded OTA model when idle — unless a fieldab arm overlay is active
        (overlay wins over OTA, fieldab v3 spec): the staged stable head stays pending and
        lands right after the overlay drops."""
        with self._pending_lock:
            if self.fieldab_active:
                return
            waiting = self.st.pending_source
            if waiting is None or not self.idle_boundary():
                return
            with self._calibration_at_rest() as at_rest:
                if not at_rest or not self._on_current_geometry(waiting, self.st.pending_version):
                    return
                self.st.throw_source = waiting
                self.st.model_version = self.st.pending_version
                self.st.pending_source = None
                print("[trainer] hot-swapped to model %s" % self.st.model_version, flush=True)

    def maybe_apply_fieldab(self, pre_game: bool = False):
        """Request-path fieldab hook (call BEFORE maybe_swap_model at every game boundary).
        Applies/updates/drops the blind arm overlay — bounce first, always; ModelPref is never
        written (the overlay is transient by design; a restart serves the pref until the next
        poll reasserts the arm)."""
        fc = self.fieldab
        if fc is None:
            return
        with self._pending_lock:
            if not self.idle_boundary():
                return
            fc.wake_if_stale()
            if not pre_game and self.st.game is not None:
                # A FINISHED game still on display is NOT a fieldab boundary: bounce_session
                # would set st.game=None and destroy the recap the player is looking at (0.7.53:
                # the menu appeared seconds after the last pull).
                # The arm applies/drops at the pre-game_new hook (routes/game.py) instead; the
                # wake above still lets the client notice a central flip between games.
                return
            des = fc.desired()
            serves_already = (not self.fieldab_active if des is None
                              else self.fieldab_active and des[1] == self.st.model_version)
            if serves_already:
                return
            with self._calibration_at_rest() as at_rest:
                if at_rest:
                    self._turn_fieldab(des)

    def _turn_fieldab(self, des) -> None:
        """Put the arm `des` on, or take the overlay off (None). maybe_apply_fieldab holds the locks."""
        if des is None:
            src, ver = self._fieldab_prev or (None, None)
            if src is not None and not self._on_current_geometry(src, ver):
                return
            self.bounce_session()
            if src is not None:
                self.st.throw_source, self.st.model_version = src, ver
            self.fieldab_active, self._fieldab_prev = False, None
            self.elog("fieldab_overlay_drop")
            return
        fid, ver, src = des
        if not self._on_current_geometry(src, ver):
            return
        if not self.fieldab_active:
            self._fieldab_prev = (self.st.throw_source, self.st.model_version)
        self.bounce_session()
        self.st.throw_source, self.st.model_version = src, ver
        self.fieldab_active = True
        self.elog("fieldab_arm_apply", fieldab_id=fid, version=ver)

    def first_calibration(self) -> bool:
        """A calibration was accepted. A board that started without one has no model running: load the
        installed one now. True when it scores from here on.

        Not held back for an idle moment like a model swap: nothing was scoring before, and a
        calibration is only taken with no dart in the board."""
        bm = self.board_model
        if bm is None or getattr(self.st.throw_source, "source", "manual") == "model":
            return False
        bm.calibrated = True
        model = None
        try:
            model = bm.installed()
        except Exception as e:  # noqa: BLE001 — the calibration is good and stays; the board still takes taps
            self.elog("error", where="first_calibration_model", err=str(e))
            print("[trainer] calibrated, but the model does not load: %s" % e, flush=True)
        if model is not None:
            with self._pending_lock:
                self.st.throw_source, self.st.model_version = model     # a newer download swaps in after it
            print("[trainer] calibrated: scoring with model %s" % self.st.model_version, flush=True)
        if self.model_sync is not None:
            self.model_sync.wake()       # it could not load any download before this
        return model is not None

    def set_pending_model(self, source, version):    # called by the OTA poller (off the request path)
        with self._pending_lock:
            self.st.pending_source, self.st.pending_version = source, version

    def await_pinned_model(self, timeout_s: float | None = None) -> dict | None:
        """Block a game start until a MANUAL pin is actually serving (v15).

        The swap is idle-only, so pinning a model and immediately starting a game played
        the OLD model for the WHOLE game while the swap landed after the last dart — the
        player believed they were testing the new one and were not (130 darts attributed to the wrong model). The pane's `pending` string was the only
        signal and it is easy to miss.

        Returns None when the pin is already serving (the overwhelmingly common path — no
        wait, no cost), else a dict describing what happened, for the caller to surface as
        a game_new warning. NEVER raises and never blocks longer than the budget: a board
        with no central must still start games instantly (offline-first), so a version that
        has already failed its wait is not waited on again.
        """
        from trainer import params as _p
        from trainer.model_pref import MANUAL
        pref = getattr(self, "model_pref", None) or getattr(self, "pref", None)
        if pref is None or getattr(pref, "mode", None) != MANUAL or not pref.version:
            return None
        want = str(pref.version)
        if want == (self.st.model_version or ""):
            return None                                  # already serving the pin
        if getattr(self, "_model_gate_gaveup", None) == want:
            return {"pinned": want, "serving": self.st.model_version, "waited_s": 0.0,
                    "outcome": "skipped"}                # asked once, central said no
        budget = float(_p._MODEL_GATE_S if timeout_s is None else timeout_s)
        sync = getattr(self, "model_sync", None)
        if sync is not None and hasattr(sync, "wake"):
            sync.wake()                                  # do not wait out the poll interval
        t0 = time.time()
        while time.time() - t0 < budget:
            self.maybe_swap_model()                      # idle here by construction (pre-game)
            if want == (self.st.model_version or ""):
                return {"pinned": want, "serving": want,
                        "waited_s": round(time.time() - t0, 2), "outcome": "swapped"}
            time.sleep(0.15)
        self._model_gate_gaveup = want
        return {"pinned": want, "serving": self.st.model_version,
                "waited_s": round(time.time() - t0, 2), "outcome": "timeout"}

    def wire_composite(self):
        """Build the monitor's board-space composite (fix B) from THIS rig's OWN current calibration
        — board-frame homographies, φ-free, independent of the model's channel order. Called at
        startup and after every /calibrate reload so a recalibration takes effect live. Best-effort:
        any failure leaves B off and maxcam driving."""
        if self.monitor is None:
            return
        try:
            from calibration.frames import DEFAULT_CAMS, has_calibration
            from model.infer import load_homographies
            calibrated = has_calibration(self.cal_root, self.cams)
            if not calibrated and self.cams != DEFAULT_CAMS:
                return                       # the packaged calibration is three cameras' only
            Hc = load_homographies(self.cal_root if calibrated else None, self.cams)
            self.monitor.set_composite(Hc, order=self.cams)
        except Exception as e:
            print("[trainer] composite wiring skipped: %s" % e, flush=True)
