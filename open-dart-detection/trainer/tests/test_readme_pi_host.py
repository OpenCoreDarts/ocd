"""A source run on a Pi must bind the LAN so a tablet can open the UI."""
from pathlib import Path

README = Path(__file__).resolve().parents[1] / "README.md"


def test_pi_run_line_binds_every_interface():
    text = README.read_text()
    start = text.index("## Run (on a Pi)")
    block = text[start:text.index("## Layout")]
    assert "--host 0.0.0.0" in block
