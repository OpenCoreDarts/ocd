"""Throw model attribution — stamp at hold/propose time so OTA hot-swap cannot re-label a flush.

The post-game recap needs this stamp: maybe_swap_model() can run after game.is_over and
before batch _commit_held; the version that *proposed* the dart is the held value.
"""
from __future__ import annotations


def resolve_throw_model_version(held_or_captured, current: str | None) -> str | None:
    """Prefer the version captured when the dart was proposed/held; else live st.model_version."""
    if held_or_captured:  # non-empty string
        return str(held_or_captured)
    return current or None
