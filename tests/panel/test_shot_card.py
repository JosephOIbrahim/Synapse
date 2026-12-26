"""Check this shot, a mark and what changed, from the typed line to the card. The reading side is a fake."""
import sys
import types
from datetime import datetime

import pytest

pytest.importorskip("PySide6")
from PySide6 import QtWidgets  # noqa: E402

from synapse.panel import dive_card, dive_words, prompt_drive, shot_action, shot_words as W  # noqa: E402
from synapse.server.long_operation import OperationCancelled  # noqa: E402
from synapse.shot import report as R  # noqa: E402
from tests.test_prompt_panel import _make_panel  # noqa: E402

KARMA = "/stage/karma1"


def line(group, kind, path, **more):
    more.setdefault("node", "/stage/" + (path.strip("/").replace("/", "_") or "shot"))
    return R.Line(group, kind, path, **more)


EXAMPLE = R.Report(
    lines=(line(R.WILL_BITE, R.BROKEN, "/set/crate_07"), line(R.WILL_BITE, R.CLIPPED, "/char/hero/eyes", target="near"),
           line(R.UNSURE, R.PART, "/set/floor"), line(R.STANDS_IN, R.BOX, "/set/tree_03")),
    node=KARMA, source="/stage/out", frame=1012.0, read=412, total=412, finished=True,
    unread=(("/set/rocks", "packed"),), no_aim=("/lights/dome",))


class Reading:
    """``synapse.server.shot_read``, saying what the test puts in it."""

    def __init__(self):
        self.calls, self.replies = [], {"check": [EXAMPLE], "mark": [], "compare": []}
        self.free = lambda name: name

    def _say(self, what, *args, **more):
        self.calls.append((what, args, more))
        got = self.replies[what]
        reply = got.pop(0) if len(got) > 1 else got[0]
        return reply(**more) if callable(reply) else reply

    def check(self, hou, node="", **more):
        return self._say("check", node, **more)

    def mark(self, hou, name, node="", **more):
        return self._say("mark", name, node, **more)

    def compare(self, hou, name="", node="", **more):
        return self._say("compare", name, node, **more)


@pytest.fixture(scope="module")
def app():
    yield QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


class Hip:
    path = "/shots/sh010_v012.hip"
    unsaved = False


@pytest.fixture
def reading(monkeypatch):
    fake = Reading()
    module = types.ModuleType("synapse.server.shot_read")
    module.check, module.mark, module.compare = fake.check, fake.mark, fake.compare
    module.free_name = lambda hou, name: fake.free(name)
    monkeypatch.setitem(sys.modules, "synapse.server.shot_read", module)
    return fake


@pytest.fixture
def panel(app, reading, monkeypatch):
    from synapse.panel import synapse_panel
    monkeypatch.delenv("SYNAPSE_PROMPTS", raising=False)
    monkeypatch.setattr(synapse_panel, "ClaudeWorker", None)        # a line for the model stops there
    monkeypatch.setattr("synapse.server.session_store.save_conversation_pinned", lambda *a, **k: None)
    hou = types.SimpleNamespace(hipFile=types.SimpleNamespace(path=lambda: Hip.path, hasUnsavedChanges=lambda: Hip.unsaved))
    monkeypatch.setattr(prompt_drive, "_hou", lambda: hou)
    monkeypatch.setattr(prompt_drive, "_hip", lambda: Hip.path)
    monkeypatch.setattr(Hip, "path", "/shots/sh010_v012.hip")
    monkeypatch.setattr(Hip, "unsaved", False)
    p = _make_panel()
    p.resize(520, 800)
    p.said, p.asked, p.shown = [], [], []
    monkeypatch.setattr(p._chat, "append_system_message", p.said.append)
    shown = p._chat.append_synapse_message
    monkeypatch.setattr(p._chat, "append_synapse_message",
                        lambda text, signed=None: (p.asked.append(str(text)), shown(text, signed=signed))[1])
    monkeypatch.setattr(p, "_on_node_clicked", p.shown.append)
    p._spatial_launch = lambda work: work()
    p._spatial_run_on_main = lambda fn: fn()
    p._messages[:] = []
    yield p
    p.deleteLater()


def cards(panel):
    return list(dive_card.shelf(panel._chat).cards.values())


def view(panel):
    return cards(panel)[-1].view


# -- check ---------------------------------------------------------------------------------

def test_the_groups_in_their_order_and_the_last_line(panel, reading):
    assert panel._send("check this shot") is True
    got = view(panel)
    assert [s.title for s in got.sections] == ["Will bite (2)", "Unsure (1)", "Stands in for something (1)", "Not checked"]
    assert [i.text for i in got.sections[0].items] == ["/set/crate_07: its material path leads nowhere",
                                                      "/char/hero/eyes: cut by the camera's near clipping"]
    assert got.sections[2].items[0].text == "/set/tree_03 renders as a box"
    left = " ".join(i.text for i in got.sections[-1].items)
    assert "Noise, motion blur and whether caches are current." in left
    assert "/set/rocks: packed." in left and "/lights/dome" in left
    assert got.foot == "Read from /stage/karma1, frame 1012. 412 of 412 objects."
    assert reading.calls[0][1] == ("",) and reading.calls[0][2]["cook"] is False
    assert panel._messages[-2] == {"role": "user", "content": "check this shot"}
    assert "Will bite (2)" in panel._messages[-1]["content"] and not panel._dive_running


def test_nothing_found_is_followed_by_what_was_not_checked(panel, reading):
    reading.replies["check"] = [R.Report(node=KARMA, frame=1.0, read=12, total=12, finished=True)]
    panel._send("/check")
    got = view(panel)
    assert got.headline == "Nothing found in these checks."
    assert [s.title for s in got.sections] == ["Not checked"] and W.MAY_MISS in [i.text for i in got.sections[0].items]
    words = dive_words.text(got).lower()
    assert "no problem" not in words and "ready" not in words and "all good" not in words


def test_an_unfinished_read_says_what_it_did_not_read_in_the_same_line():
    cut = R.Report(node=KARMA, read=300, total=412, finished=False, stopped=True, unread=(("/set/trees", "Esc"),))
    assert W.check(cut).headline == "Stopped. Nothing found in the 300 of 412 objects I read; /set/trees wasn't read."
    bare = R.Report(node=KARMA, read=300, total=412, finished=False)
    assert W.check(bare).headline == "Nothing found in the 300 of 412 objects I read; the other 112 weren't read."
    uncounted = R.Report(node=KARMA, read=0, total=0, finished=False)
    assert W.check(uncounted).headline == "Nothing found in the 0 objects I read; the rest of the shot wasn't read."
    assert "wasn't counted" in W.check(uncounted).foot
    found = R.Report(lines=(line(R.WILL_BITE, R.BARE, "/a"),), node=KARMA, read=1, total=2, finished=False)
    assert W.check(found).headline == "1 will bite in the 1 of 2 objects I read; the other 1 wasn't read."


def test_many_lines_of_one_kind_fold_into_one(panel, reading):
    many = tuple(line(R.WILL_BITE, R.BARE, "/set/rock_%02d" % i) for i in range(38))
    reading.replies["check"] = [R.Report(lines=(*many, line(R.WILL_BITE, R.BROKEN, "/set/a")), node=KARMA,
                                         read=412, total=412, finished=True)]
    panel._send("check this shot")
    got = view(panel)
    title, fold = got.sections[0], got.sections[1]
    assert title.title == "Will bite (39)" and len(title.items) == 1
    assert fold.title == "38 objects have no material" and not fold.open and len(fold.items) == 38
    buttons = [b for b in cards(panel)[-1].findChildren(QtWidgets.QAbstractButton) if b.isCheckable()]
    labels = [l.text().replace("\u200b", "") for b in buttons for l in b.findChildren(QtWidgets.QLabel)]
    assert "38 objects have no material" in labels


def test_a_click_shows_the_node_and_nothing_is_shown_before(panel, reading):
    panel._send("check this shot")
    assert panel.shown == []
    row = next(b for b in cards(panel)[-1].findChildren(QtWidgets.QAbstractButton) if "crate_07" in b.accessibleName())
    assert "xn__" not in row.toolTip()
    row.click()
    assert panel.shown == ["/stage/set_crate_07"]


def test_the_words_give_no_cause_and_never_say_a_light_is_off():
    lines = tuple(line(g, k, "/a", target="near", setting="file") for g in (R.WILL_BITE, R.UNSURE)
                  for k in (R.BARE, R.BROKEN, R.CLIPPED, R.SEES_NOTHING, R.LIGHT_MISSES, R.FILE, R.PART, R.NO_CAMERA,
                            R.NO_LIGHT, R.LINKED_TO_NOTHING, R.NO_OBJECTS))
    words = dive_words.text(W.check(R.Report(lines=(*lines, line(R.STANDS_IN, R.PROXY, "/p")), finished=True))).lower()
    for said in ("is off", "unlit", "because", "that's why", "no problem", "ready", "revert", "missing"):
        assert said not in words, said


# -- the questions ---------------------------------------------------------------------------

def test_several_render_nodes_are_asked_about(panel, reading):
    reading.replies["check"] = [R.Report(choose=("/stage/karma1", "/stage/karma2")), EXAMPLE]
    panel._send("check this shot")
    assert not cards(panel) and "Which render node?" in panel.asked[-1] and "2. /stage/karma2" in panel.asked[-1]
    panel._send("2")
    assert reading.calls[-1][1] == ("/stage/karma2",) and len(cards(panel)) == 1


def test_a_cook_needs_a_yes(panel, reading):
    reading.replies["check"] = [R.Report(would_cook=("/stage/out",)), EXAMPLE]
    panel._send("check this shot")
    assert not cards(panel) and "would have to cook 1 node: /stage/out" in panel.asked[-1] and len(reading.calls) == 1
    panel._send("yes")
    assert reading.calls[-1][2]["cook"] is True and len(cards(panel)) == 1


def test_no_means_no_cook(panel, reading):
    reading.replies["check"] = [R.Report(would_cook=("/stage/out",))]
    panel._send("check this shot")
    panel._send("no")
    assert len(reading.calls) == 1 and "Nothing was changed" in panel.said[-1] and panel._prompt_talk.waiting is None


def test_a_mark_takes_the_scene_version_when_none_is_given(panel, reading):
    reading.replies["mark"] = [R.Marked("v012", "/shots/sh010.look_v012.json", 1012.0, KARMA, True)]
    panel._send("mark this look")
    assert reading.calls[-1][1] == ("v012", "") and reading.calls[-1][2]["replace"] is False
    assert panel.said[-1].startswith("Marked this look as v012, at frame 1012, read from /stage/karma1.")
    assert "what changed since v012" in panel.said[-1]


def test_an_existing_mark_is_replaced_only_after_a_yes(panel, reading):
    reading.replies["mark"] = [R.Marked("v012", why="A mark called v012 is already there.", more={"exists": True}),
                               R.Marked("v012", "f", 1.0, KARMA, True, True)]
    panel._send("mark this look as v012")
    assert "Replace it?" in panel.asked[-1] and len(reading.calls) == 1
    panel._send("yes")
    assert reading.calls[-1][2]["replace"] is True and panel.said[-1].startswith("Replaced the mark v012")


def test_an_unfinished_mark_says_nothing_was_marked(panel, reading):
    reading.replies["mark"] = [R.Marked("v012", stopped=True)]
    panel._send("mark this look as v012")
    assert panel.said[-1] == "Stopped: the read didn't finish, so nothing was marked."


def test_without_a_mark_it_offers_to_make_one(panel, reading):
    reading.replies["compare"] = [R.Difference(why="no mark")]
    reading.replies["mark"] = [R.Marked("v012", "f", 1.0, KARMA, True)]
    panel._send("what changed since the mark")
    assert "Nothing has been marked" in panel.asked[-1] and not cards(panel)
    assert "no mark called" not in panel.asked[-1]
    assert [c[0] for c in reading.calls] == ["compare"]
    panel._send("yes")
    assert reading.calls[-1][0] == "mark" and reading.calls[-1][1][0] == "v012"


def test_an_asked_name_that_is_not_there_is_said_and_nothing_is_offered(panel, reading):
    reading.replies["compare"] = [R.Difference(name="v010", why="no mark")]
    panel._send("what changed since v010")
    assert panel.said[-1].startswith("There is no mark called v010") and not panel.asked and panel._prompt_talk.waiting is None


def test_long_paths_show_where_they_differ(panel):
    ends = "/library/very/long/folder/names/that/go/on/v014/building_facade_diffuse.<UDIM>.exr"
    got = W._pair(R.Change(R.VALUE, "/mat/a", "file", "P:/show_a" + ends, "Q:/show_b" + ends))
    assert got[0] != got[1] and got[0].startswith("P:/show_a")


def test_a_mark_of_another_render_node_is_said():
    got = W.compare(R.Difference(name="v012", marked_node="/stage/a", node="/stage/b", finished=True))
    assert "Marked from /stage/a, read from /stage/b." in dive_words.text(got)


@pytest.mark.parametrize("more, said", [
    ({"scene": "sh010_v012.hip", "other_shot": True},
     " It was made in sh010_v012.hip, which is another shot."),
    ({"scene": "shot_v011.hip", "other_shot": False}, " It was made in shot_v011.hip."),
    ({"scene": "", "other_shot": True}, " It belongs to another shot."),
    ({}, "")])
def test_replacing_names_the_scene_the_old_mark_was_made_in(panel, reading, more, said):
    reading.replies["mark"] = [R.Marked("v012", why="there", more={"exists": True, **more})]
    panel._send("mark this look as v012")
    assert "There is already a mark called v012.%s Replace it? The old one is lost." % said in panel.asked[-1]
    assert "for this scene" not in panel.asked[-1]


def test_a_name_nobody_typed_takes_no_other_shots_mark(panel, reading):
    reading.free = lambda name: name + "_2"
    reading.replies["mark"] = [R.Marked("v012_2", why="there", more={"exists": True}),
                               R.Marked("v012_2", "f", 1.0, KARMA, True, True)]
    panel._send("mark this look")
    assert reading.calls[-1][1][0] == "v012_2" and "called v012_2" in panel.asked[-1]
    panel._send("yes")
    assert reading.calls[-1][1][0] == "v012_2" and reading.calls[-1][2]["replace"] is True


def test_a_typed_name_is_kept(panel, reading):
    reading.free = lambda name: name + "_2"
    reading.replies["mark"] = [R.Marked("v012", "f", 1.0, KARMA, True)]
    panel._send("mark this look as v012")
    assert reading.calls[-1][1][0] == "v012"


def test_a_reading_side_without_free_names_still_marks(panel, reading):
    del sys.modules["synapse.server.shot_read"].free_name
    reading.replies["mark"] = [R.Marked("v012", "f", 1.0, KARMA, True)]
    panel._send("mark this look")
    assert reading.calls[-1][1][0] == "v012"


def test_a_name_without_a_version_is_asked_about_with_the_word_mark(panel, reading):
    reading.replies["mark"] = [R.Marked("hero", "f", 1.0, KARMA, True)]
    panel._send("mark this look as hero")
    assert "what changed since mark hero" in panel.said[-1]


@pytest.mark.parametrize("more, listed", [({"marked": "2026-12-22T18:10:00"}, False), ({}, True)])
def test_marks_are_listed_only_when_none_was_settled_on(panel, reading, more, listed):
    reading.replies["compare"] = [R.Difference(name="v012", why="That mark was made at another frame.",
                                               names=("v012", "hero"), **more)]
    panel._send("what changed since v012")
    assert panel.said[-1].startswith("That mark was made at another frame.")
    assert ("The marks beside this scene: v012, hero." in panel.said[-1]) is listed


UNKNOWN = "of a type this Houdini doesn't know (GolaemCrowdProcedural)"


def test_what_was_not_read_is_named_beside_nothing_found():
    counted = R.Report(node=KARMA, read=12, total=12, finished=True, unread=(("/crowd/a", UNKNOWN),))
    assert W.check(counted).headline == "Nothing found in these checks; /crowd/a wasn't read."
    assert "/crowd/a: %s." % UNKNOWN in dive_words.text(W.check(counted))
    many = R.Report(node=KARMA, read=1, total=9, finished=False,
                    unread=tuple(("/crowd/%d" % i, UNKNOWN) for i in range(8)))
    assert W.check(many).headline == "Nothing found in the 1 of 9 objects I read; /crowd/0, /crowd/1, /crowd/2 and 5 more weren't read."
    assert W.check(many).sections[-1].title == "8 places weren't read"
    nowhere = R.Report(node=KARMA, read=1, total=1, finished=True, unread=(("", "a mesh is malformed"),))
    assert W.check(nowhere).headline == "Nothing found in these checks; some of the shot wasn't read."
    found = R.Report(lines=(line(R.WILL_BITE, R.BARE, "/a"),), node=KARMA, read=2, total=2, finished=True,
                     unread=(("/crowd/a", UNKNOWN),))
    assert W.check(found).headline == "1 will bite; /crowd/a wasn't read."


def test_another_request_sets_a_waiting_yes_aside(panel, reading):
    reading.replies["check"] = [R.Report(would_cook=("/stage/out",))]
    reading.replies["compare"] = [R.Difference(name="v012", finished=True)]
    panel._send("check this shot")
    panel._send("what changed since v012")
    assert any("Set aside" in s for s in panel.said) and panel._prompt_talk.waiting is None and len(cards(panel)) == 1


# -- what changed ------------------------------------------------------------------------------

DIFF = R.Difference(
    changes=(R.Change(R.VALUE, "/lights/key", "exposure", 1.5, 0.5, "/stage/key"),
             R.Change(R.BOUND_TO, "/char/coat", "material", "/mtl/wool_v4", "/mtl/wool_v5", "/stage/assign"),
             R.Change(R.VALUE, "/cam/main", "focal length", 50.0, 65.0, "/stage/cam"),
             R.Change(R.ADDED, "/set/new", node="/stage/new"), R.Change(R.MOVED, "/set/old", before=(1,), after=(2,))),
    name="v012", marked="2026-12-22T18:10:00", node=KARMA, frame=1012.0, marked_frame=1012.0, finished=True,
    names=("v012",))


def test_the_changes():
    got = W.compare(DIFF, now=datetime(2026, 12, 26, 9, 0))
    assert got.headline == "5 changes since v012 (Tuesday 18:10)."
    assert [i.text for i in got.sections[0].items] == [
        "/lights/key: exposure 1.5, now 0.5", "/char/coat: material wool_v4, now wool_v5",
        "/cam/main: focal length 50, now 65", "/set/new: added", "/set/old: moved"]
    assert got.sections[-1].title == "Not compared"
    assert got.sections[-1].items[-1].text == W.MAY_MISS
    assert got.sections[-1].items[-2].text == "SYNAPSE doesn't know which of these changed the picture."
    words = dive_words.text(got).lower()
    assert "revert" not in words and "because" not in words


def test_no_change_says_of_what_and_a_cut_read_says_so():
    none = R.Difference(name="v012", finished=True, node=KARMA)
    assert W.compare(none).headline == "No change found since v012 in what is compared."
    cut = R.Difference(name="v012", finished=False, unread=(("/set/trees", "Esc"),))
    assert W.compare(cut).headline == "No change found in what I read since v012; /set/trees wasn't read."


def test_small_differences_are_not_written_as_the_same_number():
    said = W.compare(R.Difference(changes=(R.Change(R.VALUE, "/l", "exposure", 1.0, 1.0000000001),), finished=True))
    assert said.sections[0].items[0].text == "/l: exposure 1, now 1.0000000001"


def test_many_changes_of_one_kind_fold():
    many = tuple(R.Change(R.GONE, "/set/r%d" % i) for i in range(9))
    got = W.compare(R.Difference(changes=many, name="v1", finished=True))
    assert got.sections[0].title == "9 are gone" and not got.sections[0].open


# -- running, stopping --------------------------------------------------------------------------

def test_the_scene_marked_unsaved_is_said(panel, reading):
    def read(**_more):
        Hip.unsaved = True
        return EXAMPLE
    reading.replies["check"] = [read]
    panel._send("check this shot")
    assert "marked the scene as unsaved" in view(panel).more


def test_an_answer_for_another_scene_is_left_out(panel, reading):
    def read(**_more):
        Hip.path = "/shots/other.hip"
        return EXAMPLE
    reading.replies["check"] = [read]
    panel._send("check this shot")
    assert not cards(panel) and "scene file changed" in panel.said[-1]


def test_one_read_at_a_time_and_a_typed_stop_ends_it(panel, reading):
    held = []
    panel._spatial_launch = held.append
    panel._send("check this shot")
    assert panel._dive_running and panel.said[-1] == shot_action.READING
    panel._send("check this shot")
    assert "Still working" in panel.said[-1] and len(held) == 1
    seen = []
    reading.replies["check"] = [lambda stopped, **_more: (seen.append(stopped()), EXAMPLE)[1]]
    panel._send("stop")
    held[0]()
    assert seen == [True] and not panel._dive_running


def test_esc_is_noticed_at_the_next_look(panel, reading, monkeypatch):
    class Op:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def step(self, *_):
            raise OperationCancelled("esc")
    monkeypatch.setattr("synapse.server.long_operation.long_operation", lambda *a, **k: Op())
    seen = []
    reading.replies["check"] = [lambda stopped, **_more: (seen.append(stopped()), EXAMPLE)[1]]
    panel._send("check this shot")
    assert seen == [True]


def test_a_read_that_fails_is_said(panel, reading):
    def read(**_more):
        raise ValueError("boom")
    reading.replies["check"] = [read]
    panel._send("check this shot")
    assert "could not be read. ValueError: boom" in panel.said[-1] and not panel._dive_running


@pytest.mark.parametrize("scale", [1.0, 1.5])
@pytest.mark.parametrize("width", [260, 640])
def test_nothing_is_cut_off(app, scale, width):
    for got in (W.check(EXAMPLE), W.compare(DIFF)):
        card = dive_card.DiveCard(got, scale)
        card.set_width(width)
        card.show()
        app.processEvents()
        for label in card.findChildren(QtWidgets.QLabel):
            if label.isVisible():
                assert label.mapTo(card, label.rect().topRight()).x() <= width
                assert label.height() >= label.heightForWidth(label.width()) - 1, label.text()


def test_the_commands_list_has_both():
    from synapse.panel.command_palette import PANEL_ROW_TITLES, build_palette_entries
    listed = {e.command for e in build_palette_entries(force_rebuild=True) if getattr(e, "panel_answered", False)}
    assert {"/check", "/changes"} <= listed and PANEL_ROW_TITLES["/check"] == "Check this shot"
