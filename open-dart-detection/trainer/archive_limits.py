"""Size cap for a personal archive.

The board imports this at startup. It must not import cryptography: a rig
without that library still has to start, and the cap is only a number.
"""

MAX_ARCHIVE_BYTES = 32 * 1024 * 1024
