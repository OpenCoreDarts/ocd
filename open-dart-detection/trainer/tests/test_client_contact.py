"""The rig must know whether anyone is listening.

A board that detects throws with no client attached must record that gap
in /status (so feedback packs carry it) rather than only in a browser.
"""


def test_status_reports_no_contact_before_any_client_request(mk_client):
    c = mk_client()
    assert c.get("/status").json()["last_client_contact_age_s"] is None


def test_any_game_loop_request_counts_as_contact(mk_client):
    """Not just /poll: an A3 client streams events and never polls, and it is
    still very much present."""
    c = mk_client()
    c.get("/poll")
    assert c.get("/status").json()["last_client_contact_age_s"] is not None

    c2 = mk_client()
    c2.get("/games")                       # a plain read from the game loop
    assert c2.get("/status").json()["last_client_contact_age_s"] is not None


def test_client_resume_is_logged_where_feedback_can_see_it(mk_client, tmp_path):
    c = mk_client()
    r = c.post("/client/resume", json={"gap_s": 42.5})
    assert r.status_code == 200
    log = "".join(p.read_text() for p in tmp_path.rglob("events-*.jsonl"))
    assert "client_resume" in log and "42.5" in log


def test_client_shown_is_logged_with_the_rigs_clock(mk_client, tmp_path):
    """The UI painted a new dart: logged rig-side (landing -> visible)."""
    import json
    c = mk_client()
    r = c.post("/client/shown", json={"held_n": 2, "rev": 17})
    assert r.status_code == 200
    rows = [json.loads(line) for p in tmp_path.rglob("events-*.jsonl")
            for line in p.read_text().splitlines() if line.strip()]
    shown = [e for e in rows if e.get("type") == "client_shown"]
    assert shown and shown[-1]["held_n"] == 2 and shown[-1]["rev"] == 17
    assert isinstance(shown[-1]["ts"], float)
    assert c.post("/client/shown", json={}).status_code == 200      # every field optional
    c.post("/client/shown", json={"held_n": 1, "hosted": True, "paint_ms": 31, "rtt_ms": 240})
    rows = [json.loads(line) for p in tmp_path.rglob("events-*.jsonl")
            for line in p.read_text().splitlines() if line.strip()]
    last = [e for e in rows if e.get("type") == "client_shown"][-1]
    assert (last["hosted"], last["paint_ms"], last["rtt_ms"]) == (True, 31, 240)


def test_an_opponents_dart_is_logged_as_relayed(mk_client, tmp_path):
    """Online, the opponent's darts reach the screen through the hub: their paint
    report says so, and a report of this board's own dart does not carry the flag at all."""
    import json
    c = mk_client()
    c.post("/client/shown", json={"held_n": 1, "rev": 3, "relayed": True})
    c.post("/client/shown", json={"held_n": 1, "rev": 4})
    rows = [json.loads(line) for p in tmp_path.rglob("events-*.jsonl")
            for line in p.read_text().splitlines() if line.strip()]
    shown = [e for e in rows if e.get("type") == "client_shown"]
    assert shown[-2]["relayed"] is True
    assert "relayed" not in shown[-1]
