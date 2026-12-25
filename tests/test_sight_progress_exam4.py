"""The fourth reader's scenes (docs/PROGRESS.md). The first five are the ones that ended the
line that counted nodes added or removed: it must not come back for them."""
from test_sight_progress_exam import (UsdGeom, ask, base, fresh, progress_part, stage)  # noqa: F401


def relook(h, edit=None):
    ask()
    if edit:
        edit()
    return progress_part(ask())


def move(h, old, new):
    """A node that keeps its session id under another path."""
    node = h.nodes.pop(old)
    node._path = new
    h.nodes[new] = node


# -- node counts stay out -----------------------------------------------------------------

def test_deleted_and_made_again_under_the_same_name_counts_as_added_and_removed():
    h = base()
    h.lop("crate", kind="sopcreate")
    h.lop("mix", "lamp", "crate", kind="merge")
    h.show("/stage/mix")

    def edit():
        h.delete("/stage/crate")
        h.lop("crate", kind="sopcreate")
        h.nodes["/stage/mix"].src = [h.node("/stage/lamp"), h.node("/stage/crate")]
        h.lop("table", "mix")
        h.show("/stage/table")

    assert "Since the last look" not in relook(h, edit)


def test_a_node_replaced_by_another_type_under_the_same_name():
    h = base()

    def edit():
        h.delete("/stage/chair")
        h.lop("chair", kind="reference")
        h.nodes["/stage/lamp"].src = [h.node("/stage/chair")]
        h.lop("table", "lamp")
        h.show("/stage/table")

    assert "Since the last look" not in relook(h, edit)


def test_extracting_a_subnet_does_not_read_as_one_node_fewer():
    h = base()
    h.add("/stage/subnet1", "subnet", inputs=["/stage/lamp"], child="Lop")
    h.add("/stage/subnet1/a")
    h.add("/stage/subnet1/b", inputs=["/stage/subnet1/a"])
    h.lop("out", "subnet1")
    h.show("/stage/out")

    def edit():
        for name in "ab":
            move(h, "/stage/subnet1/" + name, "/stage/" + name)
        h.delete("/stage/subnet1")
        h.nodes["/stage/a"].src = [h.node("/stage/lamp")]
        h.nodes["/stage/out"].src = [h.node("/stage/b")]

    assert "Since the last look" not in relook(h, edit)


def test_collapsing_into_a_subnet_does_not_read_as_only_one_node_more():
    h = base()
    h.lop("a", "lamp")
    h.lop("b", "a")
    h.lop("out", "b")
    h.show("/stage/out")

    def edit():
        h.add("/stage/subnet1", "subnet", inputs=["/stage/lamp"], child="Lop")
        for name in "ab":
            move(h, "/stage/" + name, "/stage/subnet1/" + name)
        h.nodes["/stage/subnet1/a"].src = []
        h.nodes["/stage/out"].src = [h.node("/stage/subnet1")]

    assert "Since the last look" not in relook(h, edit)


def test_the_flag_is_not_said_to_move_from_a_name_to_the_same_name():
    h = base()
    a, b = ("%s_key_light_rig_for_the_closeup_shot_version_final" % w for w in ("chair", "crate"))
    h.lop(a, "lamp")
    h.lop(b, "lamp")
    h.show("/stage/" + a)
    assert "Since the last look" not in relook(h, lambda: h.show("/stage/" + b))


# -- passing -----------------------------------------------------------------

def test_flag_moved_and_back_says_nothing():
    h = base()
    assert relook(h, lambda: (h.show("/stage/chair"), h.show("/stage/lamp"))) == ""


def test_another_file_with_the_same_names_says_nothing_about_change():
    h = base()
    ask()
    other = base()
    other.file = "/tmp/b.hip"
    assert progress_part(ask()) == ""


def test_node_left_aside_is_said():
    h = base()
    h.lop("crate")
    assert relook(h) == "- /stage/crate is not wired into the node on display, /stage/lamp."


def test_error_on_an_unused_switch_branch_names_that_node():
    h = base()
    h.lop("crate")
    h.lop("pick", "lamp", "crate", kind="switch")
    h.show("/stage/pick")
    h.nodes["/stage/crate"].errs = ["Missing file"]
    assert relook(h) == "- An error is at /stage/crate: Missing file."


def test_added_light_repeats_the_last_count():
    h = base()
    line = relook(h, lambda: h.stages.__setitem__("*", stage(lights=("/lights/lamp", "/lights/fill"))))
    assert line == "- At the last look, with /stage/lamp on display: 1 object, 1 light, 1 camera."


def test_hidden_chair_says_no_count():
    h = base()
    hide = stage(extra=lambda st: UsdGeom.Imageable(st.GetPrimAtPath("/world/chair")).MakeInvisible())
    assert relook(h, lambda: h.stages.__setitem__("*", hide)) == ""


def test_frame_change_says_no_count():
    h = base()

    def edit():
        h.fr = 20
        h.stages["*"] = stage(lights=())

    assert relook(h, edit) == ""
