"""The five kinds of progress line (docs/PROGRESS.md): when each is said and when not, the
memory, the walk up from the display node, and where they reach the artist."""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "python"), str(ROOT / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from synapse.panel import look  # noqa: E402
from synapse.prompts import reader as typed  # noqa: E402
from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes import reader  # noqa: E402
from synapse.scene_recipes.panel_turn import TurnWatch  # noqa: E402
from synapse.scene_recipes.reader import NetSnapshot, NodeRow  # noqa: E402
from synapse.sight import live, progress, shot  # noqa: E402
from synapse.sight.shot import Light, Shot, Thing  # noqa: E402


@pytest.fixture(autouse=True)
def forget():
    progress.memory.clear()
    yield
    progress.memory.clear()


def thing(path, material="bound", view="in", **more):
    return Thing(path, 1, material, view=view, **more)


def row(ident, *sources, kind="xform", display=False, parms=None, category="Lop", **flags):
    return NodeRow(kind, category, ident, tuple((i, s, 0) for i, s in enumerate(sources)), display, parms or {}, flags)


def snap(nodes, complete=True, scene="/tmp/a.hip"):
    return NetSnapshot(nodes, complete, scene)


BASE = {"/stage/chair": row(1), "/stage/mix": row(2, "/stage/chair", kind="merge", display=True)}
SHOT = Shot((thing("/chair"),), (Light("/lights/key", "RectLight", True),), (), "/cam1", ("/cam1",))


def at(shot_=SHOT, nodes=BASE, display="/stage/mix", **more):
    ident = nodes[display].ident
    fields = dict(network="/stage", network_id=9, display=display, ident=ident, frame=1.0, shot=shot_,
                  snapshot=snap(nodes))
    fields.update(more)
    return progress.Look(**fields)


def said(before, now, **how):
    return progress.lines(before, now, **how)


def after(nodes, **more):
    return at(nodes=nodes, **more)


# -- other networks ------------------------------------------------------------------------

@pytest.mark.parametrize("now", [
    at(nodes={**BASE, "/stage/x": row(3)}, snapshot=snap({**BASE, "/stage/x": row(3)}, complete=False)),
    at(nodes={"/stage/z": row(99, display=True)}, display="/stage/z", snapshot=snap({"/stage/z": row(99)}, scene="/tmp/b.hip")),
    at(nodes={path: replace(node, ident=node.ident + 100) for path, node in BASE.items()}),      # loaded again
    at(nodes={**BASE, "/stage/x": row(3)}, network_id=10),
])
def test_nothing_is_compared_across_part_readings_or_other_nodes(now):
    assert "last look" not in " ".join(said(at(), now))


# -- wires ------------------------------------------------------------------------

def test_a_new_node_that_is_not_wired_in_is_named_with_the_display_node():
    now = at(nodes={**BASE, "/stage/keylight": row(3, kind="light::2.0")})
    assert said(at(), now) == ("/stage/keylight is not wired into the node on display, /stage/mix.",)


def test_below_the_display_node():
    now = at(nodes={**BASE, "/stage/after": row(3, "/stage/mix")})
    assert said(at(), now) == (
        "/stage/after is below the node on display, /stage/mix.",)


def test_several_are_counted():
    now = at(nodes={**BASE, "/stage/a": row(3), "/stage/b": row(4), "/stage/c": row(5, "/stage/mix")})
    assert said(at(), now) == (
        "2 nodes are not wired into the node on display, /stage/mix.",
        "/stage/c is below the node on display, /stage/mix.")


def test_a_node_cut_off_from_the_display_node_is_named():
    now = at(nodes={"/stage/chair": row(1), "/stage/mix": row(2, kind="merge", display=True)})
    assert said(at(), now) == ("/stage/chair is not wired into the node on display, /stage/mix.",)


def test_a_node_left_alone_and_unwired_is_not_mentioned_again():
    nodes = {**BASE, "/stage/spare": row(3)}
    assert said(at(nodes=nodes), at(nodes=nodes)) == ()


@pytest.mark.parametrize("extra", [
    {"/stage/x": row(3, bypass=True)},
    {"/stage/x": row(3, kind="usdrender_rop")},
    {"/stage/x": row(3, category="Driver")},
    {"/stage/x": row(3), "/stage/fetch": row(4, "/stage/mix", parms={"loppath": "../x"})},
    {"/stage/sub/x": row(3)},
])
def test_what_is_left_out_of_not_wired(extra):
    now = at(nodes={**BASE, **extra})
    assert "/stage/x is not wired" not in " ".join(said(at(), now))


def test_a_part_read_says_nothing_about_wires():
    nodes = {**BASE, "/stage/x": row(3)}
    assert said(at(), at(nodes=nodes, snapshot=snap(nodes, complete=False))) == ()
    assert said(at(snapshot=snap(BASE, complete=False)), at(nodes=nodes)) == ()


def test_a_snapshot_without_the_flag_on_that_node_says_nothing_about_wires():
    nodes = {"/stage/chair": row(1), "/stage/mix": row(2, "/stage/chair"), "/stage/x": row(3)}
    assert progress.wires_lines(at(), at(nodes=nodes)) == ()


def test_asked_says_what_is_unwired_with_no_earlier_look():
    now = after({**BASE, "/stage/spare": row(3)})
    assert said(None, now) == ()
    assert said(None, now, asked=True) == ("/stage/spare is not wired into the node on display, /stage/mix.",)


# -- what the last look counted ------------------------------------------------------

def test_the_last_counts_are_repeated_when_they_differ():
    two = replace(SHOT, things=SHOT.things + (thing("/crate"),))
    assert said(at(), at(two)) == ("At the last look, with /stage/mix on display: 1 object, 1 light, 1 camera.",)
    assert said(at(two), at(two)) == ()
    assert said(at(Shot()), at(two)) == ()                          # a count of none is not said


@pytest.mark.parametrize("odd", [
    dict(copies=3), dict(copied_lights=True), dict(stand_ins=(("/tree", "unloaded"),)), dict(guides=("/g",)),
    dict(hidden=(("/crate", "hidden"),)), dict(why="Houdini was busy"),
    dict(things=(thing("/a", instancer=True),)), dict(lights=(Light("/chair", "Mesh"),)),
])
def test_counts_are_not_repeated_when_a_count_could_mean_two_things(odd):
    two = at(replace(SHOT, things=SHOT.things + (thing("/crate"),)))
    strange = at(replace(SHOT, **odd))
    assert progress.counts_line(strange, two) == progress.counts_line(two, strange) == ""


def test_counts_of_another_frame_are_not_repeated():
    assert said(at(), at(replace(SHOT, lights=()), frame=2.0)) == ()


# -- errors and warnings -------------------------------------------------------------

def test_errors_and_warnings_are_the_nodes_own_words():
    broken = at(Shot(why="/stage/mix has an error"), error=("/stage/ref1", "Unable to open file.\nx"),
                warnings=(("/stage/a", "Unresolved."), ("/stage/b", "y")))
    assert said(at(), broken) == ("An error is at /stage/ref1: Unable to open file. x.",
                                  "A warning is at /stage/a: Unresolved.")


def test_a_long_message_ends_with_a_mark_at_a_word():
    line = progress.error_line(("/stage/ref1", "missing " * 60))
    assert line.endswith("missing\u2026") and len(line) < 200


def test_asked_with_networks_not_read_whole_says_so():
    assert said(at(), at(snapshot=snap(BASE, complete=False)), asked=True) == (progress.NOT_WHOLE,)


def test_the_look_kept_is_the_last_one_even_when_its_shot_was_not_read():
    progress.memory.keep(at())
    progress.memory.keep(at(Shot(why="Houdini is set to manual update")))
    assert progress.memory.last("/stage").shot.why
    progress.memory.forget("/stage")
    assert progress.memory.last("/stage") is None


def test_turn_watch_keeps_the_reading_from_after_the_turn(monkeypatch):
    monkeypatch.setenv("SYNAPSE_SCENE_RECIPES", "1")
    made = {**BASE, "/stage/y": row(4)}
    reads = iter([snap(BASE), snap(made)])
    watch = TurnWatch(lambda: next(reads))
    watch.before("houdini_create_node", {})
    watch.closing()
    assert watch.after.nodes == made


# -- the walk up from the display node ----------------------------------------------

class Node:
    def __init__(self, path, *inputs, errors=(), warnings=()):
        self._path, self._inputs, self._errors, self._warnings = path, inputs, errors, warnings

    path = lambda self: self._path  # noqa: E731
    inputs = lambda self: self._inputs  # noqa: E731
    errors = lambda self: self._errors  # noqa: E731
    warnings = lambda self: self._warnings  # noqa: E731


def test_the_error_is_one_with_none_above_it():
    ref = Node("/stage/ref", errors=("Cannot open",), warnings=("Unresolved",))
    mid = Node("/stage/mid", ref, None, errors=("Error in input",))
    end = Node("/stage/end", mid, errors=("Error in input",))
    assert live.upstream(end) == {"error": ("/stage/ref", "Cannot open"), "warnings": (("/stage/ref", "Unresolved"),)}
    assert live.upstream(Node("/stage/ok")) == {"error": (), "warnings": ()}


def test_the_walk_is_bounded():
    chain = Node("/stage/n0", errors=("deep",))
    for i in range(1, 6):
        chain = Node("/stage/n%d" % i, chain, errors=("Error in input",))
    assert live.upstream(chain, max_nodes=3)["error"][0] == "/stage/n3"
    assert live.upstream(chain, seconds=-1)["error"][0] == "/stage/n5"


# -- dots and subnet inputs, as far as a stand-in can tell ------------------------------

def _hou(*connections):
    """A /stage with node a, node b holding ``connections``, for reader.snapshot."""
    class N:
        def __init__(self, path, wires=()):
            self._path, self._wires = path, wires

        path = lambda self: self._path  # noqa: E731
        type = lambda self: NS(name=lambda: "xform", category=lambda: NS(name=lambda: "Lop"))  # noqa: E731
        inputConnections = lambda self: self._wires  # noqa: E731
        isDisplayFlagSet = lambda self: self._path.endswith("/b")  # noqa: E731
        parms = lambda self: ()  # noqa: E731
        sessionId = lambda self: len(self._path) + ord(self._path[-1])  # noqa: E731
        children = lambda self: ()  # noqa: E731
        isLockedHDA = lambda self: False  # noqa: E731

    a, b = N("/stage/a"), N("/stage/b", connections)
    root = NS(children=lambda: (a, b), isLockedHDA=lambda: False)
    return NS(node=lambda path: root, hipFile=NS(path=lambda: "/tmp/a.hip"))


def _wire(node=None, indirect=None):
    return NS(inputNode=lambda: node, subnetIndirectInput=lambda: indirect, inputIndex=lambda: 0, outputIndex=lambda: 0)


def test_a_wire_through_a_dot_reads_as_the_node_behind_it():
    far = NS(path=lambda: "/stage/a")          # Houdini's inputNode() looks past a dot
    got = reader.snapshot(_hou(_wire(far)), roots=("/stage",))
    assert got.complete and got.nodes["/stage/b"].wires == ((0, "/stage/a", 0),)


def test_a_subnet_input_is_a_dead_end_and_an_unresolved_wire_leaves_the_read_not_whole():
    boundary = NS(path=lambda: "/stage/1")
    got = reader.snapshot(_hou(_wire(indirect=boundary)), roots=("/stage",))
    assert got.complete and progress._above(got.nodes, "/stage/b") == {"/stage/1"}
    assert not reader.snapshot(_hou(_wire()), roots=("/stage",)).complete     # a dot fed by nothing known


# -- where it reaches the artist -----------------------------------------------------

def _reads(monkeypatch, *looks):
    """``live.read`` that answers each of ``looks`` in turn and says what was on display."""
    queue = list(looks)

    def read(paths=(), scene="", found=None, counted=True):
        shot_, context = queue.pop(0)
        if found is not None:
            found.update(dict(network="/stage", network_id=9, display="/stage/mix", ident=2, frame=1.0), **context)
        return shot_

    monkeypatch.setattr(live, "read", read)


def test_progress_goes_above_the_facts_and_never_in_their_place(monkeypatch):
    _reads(monkeypatch, (SHOT, {}), (replace(SHOT, things=SHOT.things + (thing("/lamp"),)), {}))
    first = look.shot(["/stage/mix"], "/tmp/a.hip", True, snap(BASE))
    assert first[0].startswith("### In the scene when this finished") and first[1].startswith("In the scene now")
    second = look.shot(["/stage/mix"], "/tmp/a.hip", True, snap(BASE))
    assert second[0].startswith("### Progress\n- At the last look, with /stage/mix on display: 1 object")
    assert "\n\n### In the scene when this finished\n- 2 objects" in second[0]
    assert second[1].startswith("In the scene now: 2 objects")


def test_without_a_snapshot_the_receipt_is_as_before(monkeypatch):
    monkeypatch.setattr(live, "read", lambda paths, scene="", found=None: SHOT)
    assert look.shot(["/stage/mix"])[0].startswith("### In the scene when this finished")
    assert progress.memory.last("/stage") is None


def test_asking_gives_the_facts_and_says_nothing_of_nothing(monkeypatch):
    monkeypatch.setattr(live, "scene", lambda: "/tmp/a.hip")
    monkeypatch.setattr(look, "_snapshot", lambda: snap(BASE))
    monkeypatch.setattr(look, "_editor_network", lambda: "/stage")
    _reads(monkeypatch, (SHOT, {}), (SHOT, {}))
    for _ in range(2):
        answer = look.coming_along()
        assert answer.startswith("### In the scene now\n- /stage/mix is the node on display.") and "1 object" in answer


def test_asking_when_nothing_is_on_display_still_answers(monkeypatch):
    monkeypatch.setattr(live, "scene", lambda: "/tmp/a.hip")
    monkeypatch.setattr(look, "_snapshot", lambda: None)
    monkeypatch.setattr(live, "read", lambda *a, **k: None)
    assert look.coming_along().startswith("Could not tell")


def test_an_asked_read_never_counts_toward_stopping(monkeypatch):
    monkeypatch.setattr(live, "_slow", live.SLOW_READS)
    assert live.read(counted=False).why == live.SLOW and live.read(counted=False).why == live.SLOW
    assert live._slow == live.SLOW_READS


@pytest.mark.parametrize("line", [
    "how is the network coming along?", "How's my network coming along", "how is the node graph looking so far",
    "can you show me the network progress", "progress on the network", "how far along is the network"])
def test_typed_requests(line):
    assert typed.might(line)
    got = typed.read(line, World())
    assert (got.route, got.action) == (typed.ACT, "network_progress")


@pytest.mark.parametrize("line", [
    "how is the network coming along with the chair", "make the network go", "why is the network slow"])
def test_lines_that_are_not_that_request(line):
    assert typed.read(line, World()).action != "network_progress"


def test_the_typed_request_says_the_answer_and_waits_for_a_build(monkeypatch):
    pytest.importorskip("PySide6")
    from synapse.panel import prompt_drive, recipe_action

    heard = []
    panel = NS(_chat=NS(append_synapse_message=lambda words, signed: heard.append(words)), _spatial_launch=lambda work: work(),
               _spatial_run_on_main=lambda call: call())
    monkeypatch.setattr(look, "coming_along", lambda: "### Progress")
    assert prompt_drive._coming_along(panel) is None and heard == ["### Progress"]
    panel._recipe_running = True
    assert prompt_drive._coming_along(panel) == recipe_action.BUSY


def test_a_second_ask_waits_while_the_first_is_read(monkeypatch):
    pytest.importorskip("PySide6")
    from synapse.panel import prompt_drive, recipe_action

    heard, queued = [], []
    panel = NS(_chat=NS(append_synapse_message=lambda words, signed: heard.append(words)), _spatial_launch=queued.append,
               _spatial_run_on_main=lambda call: call())
    monkeypatch.setattr(look, "coming_along", lambda: "### Progress")
    assert prompt_drive._coming_along(panel) is None
    assert prompt_drive._coming_along(panel) == recipe_action.BUSY and len(queued) == 1
    queued[0]()
    assert heard == ["### Progress"] and panel._spatial_running is False


def test_the_typed_answer_shows_its_headings_and_bullets(monkeypatch):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    if not isinstance(QtWidgets.QApplication, type):
        pytest.skip("Real Qt required, not a mock QApplication")
    from synapse.panel import chat_display, prompt_drive, prompt_text

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    chat = chat_display.ChatDisplay()
    panel = NS(_chat=chat, _spatial_launch=lambda work: work(), _spatial_run_on_main=lambda call: call())
    monkeypatch.setattr(look, "coming_along", lambda: (
        "### Progress\n- An error is at /stage/chair.\n- 2 nodes are not wired in.\n\n"
        "### In the scene now\n- /stage/all is the node on display."))
    prompt_drive._coming_along(panel)
    # A node's path is drawn as a link: a small square before it, a space after it.
    lines = [" ".join(line.replace("\u25aa", " ").replace(" .", ".").split()) for line in chat.toPlainText().splitlines()]
    assert "###" not in chat.toPlainText() and not any(line.startswith("-") for line in lines)
    for words in ("Progress", "An error is at /stage/chair.", "2 nodes are not wired in.",
                  "In the scene now", "/stage/all is the node on display."):
        assert words in lines
    assert prompt_text.SIGNED in chat.toPlainText()
    chat.deleteLater()
    app.processEvents()
