"""The ocd-dartswitch README API table matches the routes the switch serves."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text()
SWITCH = (ROOT / "switch.py").read_text()


def test_the_readme_api_table_matches_the_switch_routes():
    rows = re.findall(r"^\| `?(GET|POST)`? \| `([^`]+)` \| ([^|]*) \|", README, re.M)
    assert rows, "the README has no API table"
    for method, path, body in rows:
        assert 'method == "%s" and path == "%s"' % (method, path) in SWITCH, (method, path)
        if path == "/api/cameras":
            assert '{"state":"asleep"}' in body and '{"state":"on"}' in body
            assert 'payload.get("state")' in SWITCH
            assert '"asleep"' in SWITCH and '"on"' in SWITCH
        if path == "/api/mode" and method == "POST":
            assert '"mode"' in body and '"pin"' in README
        if path == "/api/power" and method == "POST":
            assert '"action"' in body and '"pin"' in README
    assert "GET /api/power` is not a route" in README
    assert 'method == "GET" and path == "/api/power"' not in SWITCH
