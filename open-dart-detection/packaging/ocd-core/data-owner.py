#!/usr/bin/python3
"""Hand foreign-owned files in the trainer data dir back to the service user.

Runs as root before every trainer start. Walks with directory file descriptors
and never follows a symlink, so a swapped subdirectory cannot chown a file
outside the data dir. Two levels deep, same filesystem only. Never fails the
start: a repair nicety must not keep the board from playing.
"""
from __future__ import annotations

import os
import pwd
import stat
import sys

DEFAULT_DIR = "/var/lib/ocd-core"
MAX_DEPTH = 2
LOG_LIMIT = 20


def owner_ids(name: str) -> tuple[int, int]:
    pw = pwd.getpwnam(name)
    return pw.pw_uid, pw.pw_gid


def repair(dirpath: str, owner: str | None = None) -> int:
    try:
        _repair(dirpath, owner)
    except Exception:
        pass
    return 0


def _repair(dirpath: str, owner: str | None) -> None:
    owner = owner or os.environ.get("DT_DATA_OWNER") or "opendarts"
    try:
        uid, gid = owner_ids(owner)
    except KeyError:
        return
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    try:
        fd = os.open(dirpath, flags)
    except OSError:
        return
    try:
        st = os.fstat(fd)
        logged = [0]
        _maybe_chown_fd(fd, st, uid, gid, owner, dirpath, logged)
        _walk(fd, uid, gid, st.st_dev, 1, dirpath, owner, logged)
    finally:
        os.close(fd)


def _walk(fd: int, uid: int, gid: int, root_dev: int, depth: int, path: str,
          owner: str, logged: list[int]) -> None:
    try:
        entries = list(os.scandir(fd))
    except OSError:
        return
    for entry in entries:
        name = entry.name
        try:
            st = os.stat(name, dir_fd=fd, follow_symlinks=False)
        except OSError:
            continue
        if st.st_dev != root_dev:
            continue
        child = path + "/" + name
        _maybe_chown_at(fd, name, st, uid, gid, owner, child, logged)
        if (depth < MAX_DEPTH and stat.S_ISDIR(st.st_mode)
                and not stat.S_ISLNK(st.st_mode)):
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            try:
                cfd = os.open(name, flags, dir_fd=fd)
            except OSError:
                continue
            try:
                cst = os.fstat(cfd)
                if cst.st_dev == root_dev:
                    _walk(cfd, uid, gid, root_dev, depth + 1, child, owner, logged)
            finally:
                os.close(cfd)


def _maybe_chown_fd(fd: int, st: os.stat_result, uid: int, gid: int, owner: str,
                    path: str, logged: list[int]) -> None:
    if st.st_uid == uid:
        return
    _log(path, st, owner, logged)
    try:
        os.fchown(fd, uid, gid)
    except OSError:
        pass


def _maybe_chown_at(fd: int, name: str, st: os.stat_result, uid: int, gid: int,
                    owner: str, path: str, logged: list[int]) -> None:
    if st.st_uid == uid:
        return
    # A hard-linked regular file shares its inode with a name that may sit outside
    # the data dir. Changing that inode would hand the other name over too.
    if stat.S_ISREG(st.st_mode) and st.st_nlink > 1:
        return
    _log(path, st, owner, logged)
    try:
        os.chown(name, uid, gid, dir_fd=fd, follow_symlinks=False)
    except OSError:
        pass


def _log(path: str, st: os.stat_result, owner: str, logged: list[int]) -> None:
    if logged[0] >= LOG_LIMIT:
        return
    logged[0] += 1
    user = _name_uid(st.st_uid)
    group = _name_gid(st.st_gid)
    mode = format(stat.S_IMODE(st.st_mode), "o")
    print("ocd-core: %s was owned by %s:%s (mode %s) - handing it back to %s"
          % (path, user, group, mode, owner), flush=True)


def _name_uid(uid: int) -> str:
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _name_gid(gid: int) -> str:
    try:
        import grp
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    dirpath = args[0] if args else DEFAULT_DIR
    return repair(dirpath)


if __name__ == "__main__":
    sys.exit(main())
