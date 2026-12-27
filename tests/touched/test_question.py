"""The fifth question: which typed lines are it, what it asks about on the stage, and how the reply reads."""
import pytest

pytest.importorskip("pxr")

from synapse.core.errors import SynapseUserError  # noqa: E402
from synapse.panel import dive_words, prompt_world  # noqa: E402
from synapse.prompts import dive  # noqa: E402
from synapse.server import dive_read, handlers_dive  # noqa: E402
from synapse.touched import read  # noqa: E402
from tests.panel.dive_scenes import EXPOSURE, lighting  # noqa: E402
from tests.touched.made import changed  # noqa: E402


@pytest.fixture
def lit(scene):
    """SYNAPSE set the exposure at the end of the line, on shot_fix, and on the key light itself."""
    lighting(scene)
    changed(scene, scene.hou.node("/stage/key"), {EXPOSURE: 4.0})
    changed(scene, scene.hou.node("/stage/shot_fix"), {EXPOSURE: 6.0})
    scene.cook_all()
    return scene


def pick(scene, *paths):
    with scene.building():
        for i, path in enumerate(paths):
            scene.hou.node(path).setSelected(True, clear_all_selected=not i)


def routed(scene, line):
    return dive.read(line, prompt_world.gather(scene.hou, line))


@pytest.mark.parametrize("line, node, what", [
    ("who touched this light", "/stage/key", ""),
    ("did synapse set this?", "/stage/key", ""),
    ("did the ai do this", "/stage/key", ""),
    ("was this set by SYNAPSE", "/stage/key", ""),
    ("who changed the exposure", "/stage/key", "exposure"),
    ("did synapse change the exposure", "/stage/key", "exposure"),
    ("who changed the exposure on fill", "/stage/fill", "exposure"),
    ("who changed the key exposure", "/stage/key", "exposure"),
    ("hey, who edited the intensity on fill please", "/stage/fill", "intensity"),
    ("what did you change on shot_fix", "/stage/shot_fix", ""),
    ("what has synapse changed on /stage/shot_fix?", "/stage/shot_fix", ""),
    ("has synapse touched fill", "/stage/fill", ""),
    ("who changed exposure on /lights/fill", "/lights/fill", "exposure"),
    ("/who", "/stage/key", ""),
    ("/who exposure", "/stage/key", "exposure"),
    ("/who exposure on fill", "/stage/fill", "exposure"),
    ("/who fill", "/stage/fill", "")])
def test_lines_that_ask_it(lit, line, node, what):
    pick(lit, "/stage/key")
    world = prompt_world.gather(lit.hou, line)
    got = dive.slash(line, world) if line.startswith("/") else dive.read(line, world)
    assert got and got.action == dive.WHO and not got.asks
    assert (got.values["node"], got.values.get("what", "")) == (node, what)


@pytest.mark.parametrize("line", [
    "who changed the exposure on key and set it back", "who changed the exposure on key to 3", "did synapse set this, if so undo it",
    "did the ai do this wrong? fix it", "what did you do?", "what did you change?", "did you set the exposure on /stage/key?",
    "who is overriding exposure", "who sets the exposure on key", "who set the exposure on key", "who touched my cheese",
    "who made the sky", "change the exposure on key", "undo what synapse changed on key"])
def test_lines_that_do_not(lit, line):
    pick(lit, "/stage/key")
    got = routed(lit, line)
    assert got is None or got.action != dive.WHO


@pytest.mark.parametrize("line", ["who touched it", "did synapse set this?", "who changed the exposure"])
def test_with_nothing_selected_a_bare_it_is_left_to_the_chat(lit, line):
    got = routed(lit, line)
    assert got is None or got.action != dive.WHO


def test_with_nothing_selected_a_named_kind_of_thing_is_asked_about(lit):
    got = routed(lit, "who touched this light")
    assert got.action == dive.WHO and got.asks == "node"


def ask(scene, path, what=""):
    with scene.read_only():
        return dive_read.read(scene.hou, "who", path, what)


def test_on_the_stage_the_setting_that_holds_the_value_is_asked_about(lit):
    reply = ask(lit, "/lights/key", "exposure")
    assert reply.kind == "who" and reply.answer.verdict == read.SYNAPSE_HOLDS
    assert reply.answer.says.startswith("Exposure on /lights/key is set by shot_fix. SYNAPSE set ")
    assert reply.answer.rows[0].path == "/stage/shot_fix"


def test_a_light_node_named_is_followed_to_the_node_that_wins(lit):
    assert ask(lit, "/stage/key", "exposure").answer.says.startswith("Exposure on /lights/key is set by shot_fix.")


def test_a_setting_named_by_its_path_is_that_setting(lit):
    reply = ask(lit, "/stage/key/" + EXPOSURE)
    assert reply.answer.rows[0].path == "/stage/key" and reply.answer.says.startswith("SYNAPSE set ")


def test_the_whole_light_says_that_later_nodes_can_change_it(lit):
    answer = ask(lit, "/stage/key").answer
    assert answer.verdict == read.SYNAPSE_HOLDS and "Nodes further down" in answer.unknown[-1]


def test_a_value_that_would_need_a_cook_is_not_guessed(lit):
    with lit.building():
        lit.hou.node("/stage/shot_fix").parm(EXPOSURE).set(7.0)
    reply = ask(lit, "/lights/key", "exposure")
    assert reply.answer.verdict == read.CANNOT_TELL and "doesn't cook" in reply.answer.says and not reply.would_cook


def test_two_lights_are_listed_as_a_who_question(lit):
    reply = ask(lit, "/stage/OUT", "exposure")
    assert reply.kind == "who" and reply.choose == "node" and "/lights/fill" in reply.options


def test_the_card_and_its_words(lit):
    reply = ask(lit, "/lights/key", "exposure")
    view = dive_words.story(reply.kind, reply.answer, reply.stage, reply.setting_of)
    assert view.kind == "who" and view.headline == "Exposure on /lights/key is set by shot_fix."
    assert view.rows[0].before and view.rows[0].value == "6"
    said = dive_words.text(view)
    assert "SYNAPSE set" in said and "→ 6" in said and said.endswith("nothing was changed")


@pytest.fixture
def tool(lit, monkeypatch):
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_: fn())
    monkeypatch.setattr(handlers_dive, "hou", lit.hou)
    monkeypatch.setattr(handlers_dive, "HOU_AVAILABLE", True)

    def call(**payload):
        with lit.read_only():
            return handlers_dive.DiveHandlerMixin()._handle_dive(payload)
    return call


def test_the_tool_answers_it(tool):
    out = tool(ask="who", node="/lights/key", what="exposure")
    assert out["ask"] == "who" and out["state"] == read.SYNAPSE_HOLDS and "SYNAPSE set" in out["text"]
    assert out["answer"]["rows"][0]["path"] == "/stage/shot_fix"


def test_the_tool_needs_a_node(tool):
    with pytest.raises(SynapseUserError):
        tool(ask="who")
