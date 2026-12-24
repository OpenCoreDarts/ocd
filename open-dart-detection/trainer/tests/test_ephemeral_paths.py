"""Disposable data belongs on the ramdisk, not the rig's microSD.

The principle central_client._spill_to_disk() already encodes: RAM is the working set, the SD
card is the durability fallback, central is the durable copy. Debug overlays and the event log
(which exists to be shipped to central) are disposable; the outbox, calibration, highscores and
the OTA model are not.
"""
import os

import pytest

from trainer.__main__ import _resolve_stage_dir


def test_stage_dir_is_used_when_writable(tmp_path):
    preferred = tmp_path / "shm" / "ocd-core"
    assert _resolve_stage_dir(str(preferred), str(tmp_path / "sd")) == str(preferred)
    assert preferred.is_dir()


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores the read-only bit")
def test_unwritable_stage_dir_falls_back_to_a_uid_suffixed_path(tmp_path):
    """The stage dir is shared: if it was created by a DIFFERENT user (the rig user changed),
    mkdir(exist_ok=True) succeeds but writes inside it fail. That is the /opt bug again, in a
    new place — so fall back instead of dying."""
    preferred = tmp_path / "shm" / "ocd-core"
    preferred.mkdir(parents=True)
    preferred.chmod(0o555)                       # exists, but we cannot write in it

    got = _resolve_stage_dir(str(preferred), str(tmp_path / "sd"))

    assert got == "%s-%d" % (preferred, os.getuid())
    assert os.access(got, os.W_OK)


@pytest.mark.skipif(os.geteuid() == 0, reason="root ignores the read-only bit")
def test_no_ramdisk_at_all_falls_back_to_the_durable_dir(tmp_path, monkeypatch):
    """No tmpfs (a machine without a ramdisk, an odd image): stage on the durable dir rather than refusing to run."""
    unwritable = tmp_path / "ro"
    unwritable.mkdir()
    unwritable.chmod(0o555)
    fallback = tmp_path / "sd"

    got = _resolve_stage_dir(str(unwritable / "ocd-core"), str(fallback))

    assert got == str(fallback)
    assert fallback.is_dir()
