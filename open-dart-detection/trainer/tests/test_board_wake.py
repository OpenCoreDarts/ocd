"""`board_wake`: the board says that it is about to look at the board.

Room lights that went dark while nobody played come back on with it. It has to go out before the
first picture of a new game: the lights change what the cameras see, and a picture taken in the
dark does not read as the empty board of the last game."""
from trainer.tests.test_camera_standby_app import _app, _end_game


def _listen(pipe):
    """(the order of wakes and pictures, the bus events) from now on."""
    order: list[str] = []
    bus = pipe.ctx.events
    real_publish, real_capture = bus.publish, pipe.ctx.capture_fn

    def publish(ev_type, data=None):
        if ev_type in ("board_wake", "game_start"):
            order.append(ev_type)
        return real_publish(ev_type, data)

    def capture():
        order.append("picture")
        return real_capture()
    bus.publish, pipe.ctx.capture_fn = publish, capture
    return order


def test_a_new_game_wakes_the_lights_before_its_first_picture(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    _end_game(cl, st)
    order = _listen(pipe)
    r = cl.post("/game/new", json={"mode": "count_up", "player": "ann", "config": {"rounds": 3}})
    assert r.status_code == 200, r.text
    assert order[:2] == ["board_wake", "picture"], order
    assert order.index("game_start") > order.index("picture")


def test_the_wake_names_what_the_board_is_about_to_do(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    got = []
    pipe.ctx.events.publish = lambda t, d=None: got.append((t, d))
    pipe.ensure_cameras("online_seat")
    assert got == [("board_wake", {"for": "online_seat"})]


def test_a_live_view_does_not_flood_the_event_list(tmp_path):
    """The calibration's live view asks for a picture about once a second. The list keeps 256
    events, and a listener that reconnects needs the game's own."""
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    order = _listen(pipe)
    for _ in range(20):
        with pipe.cameras_busy("calibrating"):
            clk.t += 1
    assert order.count("board_wake") == 1
    clk.t += 30
    with pipe.cameras_busy("calibrating"):
        pass
    assert order.count("board_wake") == 2


def test_a_board_without_cameras_says_it_too(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    pipe.ctx.monitor = None
    order = _listen(pipe)
    assert pipe.ensure_cameras("game_new") == "on"
    assert order == ["board_wake"]


def test_a_board_without_an_event_list_still_starts(tmp_path):
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    pipe.ctx.events = None
    assert pipe.ensure_cameras("game_new") == "on"


def test_status_says_that_this_board_announces_it(tmp_path):
    """A light must only go dark by itself where the board also brings it back."""
    cl, st, pipe, mon, clk, _ = _app(tmp_path)
    assert cl.get("/status").json()["board_wake"] is True
