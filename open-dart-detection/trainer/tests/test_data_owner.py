"""The root data-owner walk never follows a symlink out of the data directory."""
import importlib.util
import os
import stat
from pathlib import Path

PKG = Path(__file__).resolve().parents[2] / "packaging" / "ocd-core"


def _load():
    path = PKG / "data-owner.py"
    spec = importlib.util.spec_from_file_location("data_owner", path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _foreign(monkeypatch, mod):
    """Treat every entry as owned by someone else, and record chown calls."""
    calls = []
    target_uid = os.geteuid() + 1
    target_gid = os.getegid() + 1
    monkeypatch.setattr(mod, "owner_ids", lambda _name: (target_uid, target_gid))

    real_chown = os.chown

    def record(name, uid, gid, *, dir_fd=None, follow_symlinks=True):
        calls.append({
            "name": name,
            "uid": uid,
            "gid": gid,
            "dir_fd": dir_fd,
            "follow_symlinks": follow_symlinks,
        })
        # Do not actually chown: the test is not root.

    monkeypatch.setattr(os, "chown", record)
    return calls, real_chown


def test_a_symlinked_subdirectory_is_never_descended(tmp_path, monkeypatch):
    data = tmp_path / "data"
    outside = tmp_path / "outside"
    data.mkdir()
    outside.mkdir()
    secret = outside / "secret"
    secret.write_text("keep")
    (data / "identities").symlink_to(outside)
    (data / "stats.db").write_text("")

    mod = _load()
    calls, _ = _foreign(monkeypatch, mod)
    monkeypatch.setenv("DT_DATA_OWNER", "opendarts")
    assert mod.repair(str(data), owner="opendarts") == 0

    names = [c["name"] for c in calls]
    assert "secret" not in names
    assert secret.read_text() == "keep"
    # the symlink itself may be handed back as a link; its target must not
    for c in calls:
        assert c["follow_symlinks"] is False


def test_a_symlink_entry_is_never_chowned_through_to_its_target(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    target = tmp_path / "outside-file"
    target.write_text("keep")
    link = data / "stats.db"
    link.symlink_to(target)

    mod = _load()
    calls, _ = _foreign(monkeypatch, mod)
    assert mod.repair(str(data), owner="opendarts") == 0

    assert target.read_text() == "keep"
    for c in calls:
        assert c["follow_symlinks"] is False
        if c["name"] == "stats.db":
            assert c["dir_fd"] is not None


def test_a_foreign_owned_file_is_handed_back(tmp_path, monkeypatch):
    data = tmp_path / "data"
    (data / "identities").mkdir(parents=True)
    (data / "stats.db-wal").write_text("")
    (data / "identities" / "p.nsec").write_text("")

    mod = _load()
    calls, _ = _foreign(monkeypatch, mod)
    assert mod.repair(str(data), owner="opendarts") == 0
    names = {c["name"] for c in calls}
    assert "stats.db-wal" in names
    assert "p.nsec" in names
    assert all(c["follow_symlinks"] is False for c in calls)


def test_a_hard_linked_regular_file_is_not_chowned(tmp_path, monkeypatch):
    data = tmp_path / "data"
    data.mkdir()
    outside = tmp_path / "outside-secret"
    outside.write_text("keep")
    linked = data / "stats.db"
    os.link(outside, linked)
    assert linked.stat().st_nlink > 1

    mod = _load()
    calls, _ = _foreign(monkeypatch, mod)
    assert mod.repair(str(data), owner="opendarts") == 0
    names = [c["name"] for c in calls]
    assert "stats.db" not in names
    assert outside.read_text() == "keep"


def test_repair_never_fails_on_a_missing_dir(tmp_path):
    mod = _load()
    assert mod.repair(str(tmp_path / "nope"), owner="opendarts") == 0


def test_postinst_does_not_chown_hard_linked_files():
    text = (PKG / "postinst.sh").read_text()
    assert "chown -R" not in text
    assert "chown -h" not in text
    assert "xargs" not in text
    assert "data-owner" in text


def test_the_helper_is_what_the_package_installs():
    nfpm = (PKG / "nfpm.yaml").read_text()
    offline = (PKG / "nfpm-offline.yaml").read_text()
    build = (PKG / "build-deb.sh").read_text()
    assert "data-owner.py" in nfpm
    assert "data-owner.py" in offline
    assert "data-owner.py" in build
    mode = (PKG / "data-owner.py").stat().st_mode
    assert mode & stat.S_IXUSR
