"""Registry model ids, and nothing else.

A version is placed in an authenticated URL and, for a field arm, in a cache
filename. The allowlist is the shapes the registry publishes (a token of
letters, digits, dots, underscores and hyphens). A slash, a percent-escape or
a doubled dot is not an id, so it is refused before either use.
"""
from __future__ import annotations

import re

_VERSION = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,78}[A-Za-z0-9])?$")
_SHA = re.compile(r"^[0-9a-fA-F]{64}$")


def version_ok(version: object) -> bool:
    if not isinstance(version, str) or ".." in version:
        return False
    return _VERSION.fullmatch(version) is not None


def sha256_ok(sha: object) -> bool:
    return isinstance(sha, str) and _SHA.fullmatch(sha) is not None
