"""Refuse cryptography, then import the board.

A fresh interpreter runs this file. The finder raises ImportError for
cryptography before trainer.server is imported. Exit 0 means create_app loaded.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

for _name in list(sys.modules):
    if _name == "cryptography" or _name.startswith("cryptography."):
        del sys.modules[_name]


class _BlockCryptography:
    def find_spec(self, fullname, path, target=None):
        if fullname == "cryptography" or fullname.startswith("cryptography."):
            raise ImportError(fullname)
        return None


sys.meta_path.insert(0, _BlockCryptography())

from trainer.server import create_app

assert callable(create_app)
