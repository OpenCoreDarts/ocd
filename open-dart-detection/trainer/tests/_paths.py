"""A published tree keeps some documents at a different path than this checkout."""
from __future__ import annotations

from pathlib import Path


def exported_or_private(private: Path, exported: Path) -> Path:
    """The checkout path when that file is present, otherwise the published location."""
    return private if private.exists() else exported
