"""Stats files owned by another user: stats.db-wal/-shm, mode 644.

The store OPENED (opening an existing WAL db only reads), every write then failed with
"attempt to write a readonly database", and the only trace was an `error` line in the decision
log — for a day the board scored and uploaded every dart and saved none to its own stats. These
tests pin both halves of the fix: the store notices at open, and the status line says so.
"""
import os
import sqlite3
import subprocess
import sys
import textwrap
import types
from typing import Any

import pytest

from trainer.stats.store import StatsStore

if hasattr(os, "geteuid") and os.geteuid() == 0:
    pytest.skip("root ignores file modes — cannot simulate an unwritable sidecar", allow_module_level=True)


def _leave_unwritable_sidecars(out_dir):
    """A process that dies holding a WAL db leaves -wal/-shm behind (a clean close deletes them).
    chmod 444 stands in for 'owned by somebody else, 644'. The -wal holds a committed row."""
    code = textwrap.dedent("""
        import os, sqlite3, sys
        from trainer.stats.store import StatsStore
        s = StatsStore(sys.argv[1])
        s.new_game("r-before", "x01", {}, "p", "rig", 1.0)
        os.kill(os.getpid(), 9)
    """)
    subprocess.run([sys.executable, "-c", code, str(out_dir)],
                   cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
    for suf in ("-wal", "-shm"):
        p = os.path.join(out_dir, "stats.db" + suf)
        assert os.path.exists(p), "the simulation needs a leftover " + suf
        os.chmod(p, 0o444)


def test_a_writable_store_reports_no_write_error(tmp_path):
    s = StatsStore(str(tmp_path))
    assert s.write_error is None


def test_open_notices_an_unwritable_sidecar_and_names_it(tmp_path):
    _leave_unwritable_sidecars(tmp_path)
    s = StatsStore(str(tmp_path))          # must still open: reads keep working
    assert s.write_error, "an unwritable stats.db must be noticed at open, not on the first dart"
    assert "stats.db-wal" in s.write_error or "stats.db-shm" in s.write_error
    # the committed row in the leftover WAL is still readable — the reason never to delete it
    assert s._conn is not None
    rows = s._conn.execute("SELECT run_id FROM games").fetchall()
    assert [r[0] for r in rows] == ["r-before"]


def test_describe_names_a_foreign_owner(tmp_path, monkeypatch):
    from trainer.stats import store as st
    (tmp_path / "stats.db").write_bytes(b"")
    (tmp_path / "stats.db-wal").write_bytes(b"")
    me = os.geteuid()
    real_stat = os.stat

    def fake_stat(p, *a, **k):
        r = real_stat(p, *a, **k)
        if str(p).endswith("-wal"):
            return os.stat_result((r.st_mode, r.st_ino, r.st_dev, r.st_nlink, me + 4242, r.st_gid,
                                   r.st_size, r.st_atime, r.st_mtime, r.st_ctime))
        return r
    monkeypatch.setattr(st.os, "stat", fake_stat)
    msg = st.describe_write_error(str(tmp_path / "stats.db"), sqlite3.OperationalError("x"))
    assert "stats.db-wal" in msg and "owned by" in msg


class _Ctx:
    """Just enough of AppContext for stats_safe."""
    def __init__(self, stats):
        from trainer.context import TrainerContext
        self.stats = stats
        self.events = []
        self.stats_safe: Any = types.MethodType(TrainerContext.stats_safe, self)

    def elog(self, kind, **kw):
        self.events.append((kind, kw))


def test_a_failed_write_sets_the_reason_and_a_good_one_clears_it(tmp_path):
    s = StatsStore(str(tmp_path))
    ctx = _Ctx(s)

    def boom():
        raise sqlite3.OperationalError("attempt to write a readonly database")
    ctx.stats_safe(boom)
    assert s.write_error and "readonly" in s.write_error
    assert ctx.events[-1][0] == "error"           # the decision log keeps its line too
    ctx.stats_safe(lambda: None)
    assert s.write_error is None, "a successful write must clear the warning"


def test_status_carries_stats_unsaved(tmp_path):
    from trainer.pipeline import events
    src = open(events.__file__).read()
    assert '"stats_unsaved"' in src


def test_ui_shows_the_stats_unsaved_line():
    here = os.path.dirname(os.path.abspath(__file__))
    ts = open(os.path.join(here, "..", "ui", "src", "app", "render.ts")).read()
    assert "v.stats_unsaved" in ts
    html = open(os.path.join(here, "..", "static", "index.html")).read()
    assert "stats_unsaved" in html, "the BUILT UI must carry it (npm run build)"
