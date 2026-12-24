"""SECURITY.md describes the LED shim listen address and request checks."""
from pathlib import Path

HERE = Path(__file__).resolve()
CANDIDATES = (
    HERE.parents[2] / "SECURITY.md",
    HERE.parents[3] / "SECURITY.md",
)


def _doc() -> str:
    for path in CANDIDATES:
        if path.is_file():
            return path.read_text()
    raise AssertionError("SECURITY.md not found")


def test_security_describes_the_led_shim():
    doc = _doc()
    assert "LED shim" in doc
    assert "127.0.0.1" in doc
    assert "WLED_BIND" in doc
    assert "/win" in doc
    assert "cross-site" in doc
    assert "plain HTTP" in doc
