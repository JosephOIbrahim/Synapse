"""The whole turn: a question for a number reaches the model with the finished count, and a wrong reply is told (panel/counted.py)."""
from synapse.panel import counted
from tests.panel.test_read_first import scene, turn  # noqa: F401 -- fixtures


def test_the_count_goes_with_the_question(turn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "0")
    ran = turn("how many points are there in the end?", ["There are 98765 points."], "/obj")
    assert "SYNAPSE counted the finished scene" in ran.first or counted.CANNOT in ran.first
    assert ran.shown.count("Check: ") == 1


def test_an_order_is_left_alone(turn, monkeypatch):  # noqa: F811
    monkeypatch.setenv("SYNAPSE_READ_FIRST", "0")
    ran = turn("scatter 500 points on the grid", ["Done."], "/obj")
    assert "SYNAPSE counted" not in ran.first and "Check: SYNAPSE" not in ran.shown


def test_a_reply_with_the_counted_number_gets_no_line():
    from types import SimpleNamespace
    worker = SimpleNamespace(_asked=lambda: "how many are over 100?", _counted=SimpleNamespace(lines=["/obj/a/b2: 1,204 points, 9 primitives"], missing=[]))
    assert counted.note(worker, "Yes, over 100: **1204** points on /obj/a/b77.") == ""
    assert counted.note(worker, "Yes.") == "" and "1,204" in counted.note(worker, "It has 5,000 points.")
    worker._asked = lambda: "both lights still on at 7?"      # not surely a question for a number: no line
    assert counted.note(worker, "Try 3.") == ""
    worker._asked = lambda: "how many points?"
    worker._counted = SimpleNamespace(lines=[], missing=["/obj/a/b: it needs a simulation"])
    assert "is not read from it" in counted.note(worker, "About 400 points.")


def test_things_an_artist_names_are_the_pieces_not_their_faces():
    from types import SimpleNamespace
    held = SimpleNamespace(lines=["/obj/a/end, the finished result shown in /obj/a: 1,304 points, 1,228 primitives (1,228 polygons), in 1,038 separate connected pieces"], missing=[])
    worker = SimpleNamespace(_asked=lambda: "how many barrels are in the yard at the end?", _counted=held)
    told = counted.line(held, counted._pieces(worker._asked(), held))
    assert "closest count is the separate pieces, 1,038" in told and "a ground plane or a loose part is a piece too" in told
    assert "in 1,038 separate connected pieces" in counted.note(worker, "There are 1228 barrels.")
    said = counted.note(worker, "There are 1,038 barrels.")    # it says what was counted, and calls no reply wrong
    assert "1,038 separate pieces of geometry, which SYNAPSE can't tell from the number of barrels" in said and "Check" not in said
    worker._asked = lambda: "how many are there at the end?"
    assert "1,038 separate pieces of geometry, and no things by name" in counted.note(worker, "There are 1,038.")
    worker._asked = lambda: "how many barrels are in the yard at the end?"
    assert "a number above" not in counted.note(worker, "There are 1,037 barrels.")       # the ground is a piece: 1,037 may be right
    for asked in ("how many polys are in the yard?", "how many points do the barrels have?"):
        worker._asked = lambda asked=asked: asked
        assert counted._pieces(asked, held) == "" and counted.note(worker, "1,228 polygons, 1,304 points.") == ""
    one = SimpleNamespace(lines=["/obj/a/end: 90 points, 80 primitives, in 1 separate connected piece"], missing=[])
    assert counted._pieces("how many barrels are left?", one) == ""


def test_a_frame_to_play_to_is_no_count():
    from types import SimpleNamespace
    worker = SimpleNamespace(_asked=lambda: "how many points?", _counted=SimpleNamespace(lines=[], missing=["/obj/a/b: it needs a simulation"]))
    assert counted.note(worker, "It can't be read yet. Play from the first frame to frame 24, or frames 1 to 24, then ask again.") == ""
    assert "is not read from it" in counted.note(worker, "About 400 points at frame 24.")


def test_a_number_that_no_count_of_the_scene_answers_is_left_alone():
    for line in ("how many stops above the approved level is the key", "how many degrees is the camera tilted", "how many decisions did we save",
                 "how many units tall is the crate", "how many fps is this shot?", "how many rows does the grid have?",
                 "how many planks is each crate made of?", "how many people can fit in that room?"):
        assert not counted.asks(line), line
    assert counted.asks("how many crates are there") and counted.asks("how many lights are there")
