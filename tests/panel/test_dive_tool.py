"""``houdini_dive`` for outside clients: the same answers as the panel, as plain data, and never a cook."""
import json

import pytest

pytest.importorskip("pxr")
from tests.panel import dive_scenes as S  # noqa: E402
from synapse.core.errors import SynapseUserError  # noqa: E402
from synapse.server import handlers_dive  # noqa: E402


@pytest.fixture
def ask(monkeypatch):
    from synapse.server import main_thread
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, **_: fn())

    def open_and_ask(build, **payload):
        s = S.scene(monkeypatch)
        build(s)
        monkeypatch.setattr(handlers_dive, "hou", s.hou)
        monkeypatch.setattr(handlers_dive, "HOU_AVAILABLE", True)
        before = s.fingerprint()
        out = handlers_dive.DiveHandlerMixin()._handle_dive(payload)
        assert s.fingerprint() == before                    # nothing changed and nothing cooked
        json.dumps(out)                                     # plain data, without a special encoder
        return out
    return open_and_ask


def test_a_trace_names_the_node_and_carries_every_step(ask):
    out = ask(S.look_asset, ask="trace", node="/obj/geo1/OUT", what="Cd")
    assert out["state"] == "proven" and out["answer"]["steps"]
    assert "Cd on OUT comes from hero_look" in out["text"]


def test_a_light_is_followed_on_the_stage(ask):
    out = ask(S.lighting, ask="trace", node="/lights/key", what="exposure")
    assert out["state"] == "proven" and "exposure" in out["text"]


@pytest.mark.parametrize("kind", ["why", "reach"])
def test_why_and_reach_answer(ask, kind):
    out = ask(S.stopped if kind == "why" else S.look_asset, ask=kind, node="/obj/geo1/ripple" if kind == "why" else "/obj/geo1/body")
    assert out["ask"] == kind and out["text"] and out["state"] != "no_answer"


def test_two_lights_that_fit_are_listed(ask):
    out = ask(S.lighting, ask="trace", node="/stage/OUT", what="exposure")
    assert out["state"] == "choose" and "/lights/fill" in out["options"]


def test_a_missing_node_is_said_and_not_guessed(ask):
    out = ask(S.look_asset, ask="why", node="/obj/geo1/nope")
    assert out["state"] == "no_answer" and "/obj/geo1/nope" in out["text"]


def test_what_would_cook_is_named_and_not_cooked(ask):
    def dirty(s):
        S.look_asset(s)
        s.hou.node("/obj/geo1/body").parm("sizex").set(3)
    out = ask(dirty, ask="trace", node="/obj/geo1/OUT", what="Cd")
    assert out["state"] == "needs_cook" and out["would_cook"]


@pytest.mark.parametrize("payload", [
    {"ask": "fix", "node": "/obj/geo1"}, {"ask": "why", "node": " "}, {"ask": "trace", "node": "/obj/geo1"}])
def test_a_bad_request_is_refused_in_words(payload):
    with pytest.raises(SynapseUserError):
        handlers_dive.DiveHandlerMixin()._handle_dive(payload)


def test_it_is_read_only_everywhere_and_left_off_the_short_list():
    from synapse.mcp._tool_registry import TOOL_DEFS
    from synapse.panel.bridge_adapter import _READ_ONLY_TOOLS
    from synapse.panel.worker_policy import SMALL_WINDOW_TOKENS, TINY_WINDOW_TOKENS, fit_roster_to_window
    from synapse.server.handlers import _READ_ONLY_COMMANDS
    from synapse.server.rbac import _VIEWER_TOOL_COMMANDS

    row = next(d for d in TOOL_DEFS if d[0] == "houdini_dive")
    assert row[5:] == (True, False, True)
    assert "dive" in _READ_ONLY_COMMANDS and "dive" in _VIEWER_TOOL_COMMANDS and "houdini_dive" in _READ_ONLY_TOOLS
    every = [{"name": d[0], "description": d[3], "input_schema": d[4]} for d in TOOL_DEFS]
    for window in (TINY_WINDOW_TOKENS, SMALL_WINDOW_TOKENS):
        short = [t["name"] for t in fit_roster_to_window(every, window, gateway=False)]
        assert short and len(short) < len(every) and "houdini_dive" not in short


def test_the_description_promises_what_the_tool_does(ask):
    """An outside model plans by these words. "Never cooks" can't be promised: Houdini may work out by itself what is read."""
    from synapse.mcp._tool_registry import TOOL_DEFS
    says = next(d for d in TOOL_DEFS if d[0] == "houdini_dive")[3]
    assert "never cooks" not in says and "starts no cook" in says and "reported as not read" in says
    for state in ("needs_cook", "choose", "partly"):
        assert state in says

    def behind_a_cook(s):
        g = s.geo()
        far, near = s.node(g, "box", "far"), s.node(g, "box", "near")
        near.parm("sizex").setExpression('npoints("../far") * 1')
        s.display(near)
        s.cook_all()
        far.parm("sizex").set(4)
    out = ask(behind_a_cook, ask="why", node="/obj/geo1/near", what="sizex")
    assert "driven by an expression" in out["text"] and "It gives" not in out["text"]
