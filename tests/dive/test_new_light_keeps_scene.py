"""A new light never takes the scene out of the picture, whichever tool makes it or wires it.

In a window "add one more light" once cut the ball, the key and the fill off the render settings, and once put
the light after them."""
import pytest

from synapse.core import request_scope
from synapse.server import handlers_node, handlers_solaris_graph, main_thread, wiring


@pytest.fixture
def stage(scene, monkeypatch):
    import hou
    ball = scene.node("/stage", "cube", "ball")
    key = scene.node("/stage", "light", "key", ball)
    fill = scene.node("/stage", "light", "fill", key)
    scene.display(scene.node("/stage", "karmarendersettings", "render", fill))
    for module in (handlers_node, handlers_solaris_graph):
        monkeypatch.setattr(module, "hou", hou, raising=False)
        monkeypatch.setattr(module, "HOU_AVAILABLE", True, raising=False)
    monkeypatch.setattr(main_thread, "run_on_main", lambda fn, *a, **k: fn())
    with scene.building():
        yield hou.node("/stage")


@pytest.fixture
def scope():
    made = request_scope.begin("test")
    made.any_place, made.asked_for = True, "light"
    yield made
    request_scope.end(made)


class _Hands(handlers_node.NodeHandlerMixin):
    _session_id = None

    def _get_bridge(self):
        return None


def _call(handler, scope, **given):
    tool = "houdini_create_node" if handler == "_handle_create_node" else "houdini_connect_nodes"
    return getattr(_Hands(), handler)(request_scope.dispatch_input(tool, given, scope))


def _above(node):
    return [n.name() for n in node.inputs() if n is not None]


def test_a_light_made_alone_goes_before_the_render_settings(stage, scope):
    made = _call("_handle_create_node", scope, parent="/stage", type="light", name="rim")
    assert _above(stage.node("rim")) == ["fill"] and _above(stage.node("render")) == ["rim"]
    assert stage.displayNode().name() == "render" and "between /stage/fill and /stage/render" in made["place_note"]


def test_a_loose_light_wired_into_the_settings_keeps_what_was_there(stage, scope):
    scope.any_place = False
    _call("_handle_create_node", scope, parent="/stage", type="light", name="rim")
    scope.record(["/stage/rim"])
    wired = _call("_handle_connect_nodes", scope, source="/stage/rim", target="/stage/render")
    assert _above(stage.node("rim")) == ["fill"] and _above(stage.node("render")) == ["rim"]
    assert "still reaches /stage/render" in wired["kept"] and "replaced" not in wired and "warning" not in wired


@pytest.mark.parametrize("kind, ours, fed", [("cube", True, ""), ("light", False, ""), ("light", True, "ball")])
def test_a_wire_that_may_give_up_the_old_one_does(stage, scope, kind, ours, fed):
    rim = stage.createNode(kind, "rim")
    if fed:
        rim.setInput(0, stage.node(fed))
    assert wiring.scene_kept(rim, stage.node("render"), 0, lambda n: ours and n.name() == "rim") is None
