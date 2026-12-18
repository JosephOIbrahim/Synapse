"""A failed build may remove only nodes it owns. Retrying must rebuild them.

The fake host records actual group context, removals and native Undo calls.
"""

import pytest

from synapse.mcp.tool_impls.solaris import (
    component_builder,
    create_variants,
    import_megascans,
    scene_template,
)
from synapse.core.created_nodes import CreatedNodes, failure_text


# ---------------------------------------------------------------------------
# A minimal, transactional fake host.
#
# Undo semantics modelled: a group leaves ONE label on the stack; the actions
# the body performed are kept only if the group exits with an exception, and
# performUndo replays them in reverse. That is what lets a retry prove it saw
# the scene the failed run actually left behind.
# ---------------------------------------------------------------------------

class _FakeUndoGroup:
    def __init__(self, stack, label):
        self._stack = stack
        self._label = label

    def __enter__(self):
        self._stack.labels.append(self._label)
        self._stack.open_groups.append([])
        return self

    def __exit__(self, exc_type, exc, tb):
        actions = self._stack.open_groups.pop()
        if exc_type is not None:
            self._stack.failed_actions.append(actions)
        return False


class FakeUndoStack:
    def __init__(self):
        self.labels = []
        self.open_groups = []
        self.failed_actions = []
        self.perform_undo_calls = 0

    def group(self, label):
        return _FakeUndoGroup(self, label)

    def undoLabels(self):
        return tuple(reversed(self.labels))

    def areEnabled(self):
        return True

    def performUndo(self):
        self.perform_undo_calls += 1
        if self.labels:
            self.labels.pop()
        actions = self.failed_actions.pop() if self.failed_actions else []
        for action in reversed(actions):
            action()


class _FakeParm:
    def __init__(self):
        self.value = None

    def set(self, value):
        self.value = value


class _FakeType:
    def __init__(self, name):
        self._name = name

    def name(self):
        return self._name


class FakeNode:
    def __init__(self, host, name, type_name, parent=None):
        self.host = host
        self._name = name
        self._type_name = type_name
        self._parent = parent
        self._children = []
        self._inputs = {}
        self._display = False

    # -- identity ---------------------------------------------------------
    def name(self):
        return self._name

    def setName(self, name, unique_name=False):
        self._name = name

    def path(self):
        if self._parent is None:
            return "/"
        return self._parent.path().rstrip("/") + "/" + self._name

    def type(self):
        return _FakeType(self._type_name)

    def childTypeCategory(self):
        return _FakeType("Lop")

    def parent(self):
        return self._parent

    # -- children ---------------------------------------------------------
    def children(self):
        return list(self._children)

    def node(self, path):
        node = self
        for part in path.strip("/").split("/"):
            if not part:
                continue
            node = next((c for c in node._children if c.name() == part), None)
            if node is None:
                return None
        return node

    def destroy(self):
        assert self.host.undos.open_groups, "failure cleanup escaped its own group"
        self._parent._children.remove(self)

    def createNode(self, type_name, name=None):
        name = name or type_name
        self.host.raise_if_injected(type_name, name)
        child = FakeNode(self.host, name, type_name, self)
        self._children.append(child)
        if type_name == "componentgeometry":
            # Mirror the real HDA's writable SOP subnet (F9).
            sopnet = FakeNode(self.host, "sopnet", "subnet", child)
            child._children.append(sopnet)
            sopnet._children.append(FakeNode(self.host, "geo", "subnet", sopnet))
        self.host.undo_record(lambda: self._children.remove(child))
        return child

    # -- parms / wiring ---------------------------------------------------
    def parm(self, name):
        return _FakeParm()

    def setInput(self, index, node):
        self._inputs[index] = node

    def inputs(self):
        if not self._inputs:
            return []
        return [self._inputs.get(i) for i in range(max(self._inputs) + 1)]

    def outputs(self):
        return [n for n in self.host.walk() if self in n.inputs()]

    def layoutChildren(self, *args, **kwargs):
        pass

    def position(self):
        return (0.0, 0.0)

    def setPosition(self, pos):
        pass

    def setDisplayFlag(self, flag):
        self._display = flag

    def isDisplayFlagSet(self):
        return self._display

    def setUserData(self, key, value):
        pass


class FakeHou:
    """The `hou` surface the four tools actually touch."""

    def __init__(self):
        self.undos = FakeUndoStack()
        self.fail_on = set()
        self.root = FakeNode(self, "", "root")
        self.Vector2 = lambda x, y: (x, y)  # noqa: E731 — instance attribute

    # -- scene ------------------------------------------------------------
    def make_stage(self):
        stage = FakeNode(self, "stage", "lopnet", self.root)
        self.root._children.append(stage)
        return stage

    def add_child(self, parent, name, type_name):
        child = FakeNode(self, name, type_name, parent)
        parent._children.append(child)
        return child

    def node(self, path):
        if path in (None, "", "/"):
            return self.root
        node = self.root
        for part in path.strip("/").split("/"):
            node = next((c for c in node._children if c.name() == part), None)
            if node is None:
                return None
        return node

    def walk(self):
        stack = list(self.root._children)
        while stack:
            node = stack.pop()
            yield node
            stack.extend(node._children)

    # -- failure injection -------------------------------------------------
    def raise_if_injected(self, type_name, name):
        if (type_name, name) in self.fail_on:
            raise RuntimeError(
                "induced mid-build failure creating %s %r" % (type_name, name))

    def undo_record(self, action):
        if self.undos.open_groups:
            self.undos.open_groups[-1].append(action)

    def copyNodesTo(self, nodes, parent):
        copies = []
        for src in nodes:
            copy = FakeNode(self, src.name(), src.type().name(), parent)
            parent._children.append(copy)
            self.undo_record(lambda p=parent, c=copy: p._children.remove(c))
            copies.append(copy)
        return copies

    # -- remaining hou surface --------------------------------------------
    def lopNodeTypeCategory(self):
        return _FakeType("Lop")

    def nodeType(self, category, name):
        return None

    def applicationVersionString(self):
        return "22.0.400"


def _bind(monkeypatch, module, host):
    """Point the tool module at the fake host (never touches sys.modules)."""
    monkeypatch.setattr(module, "hou", host)
    monkeypatch.setattr(module, "HOU_AVAILABLE", True)


def _fresh_lopnet():
    host = FakeHou()
    net = host.add_child(host.make_stage(), "build_net", "lopnet")
    return host, net


# ---------------------------------------------------------------------------
# The guard itself.
# ---------------------------------------------------------------------------

class TestGuardedUndo:
    def test_empty_group_is_not_undone(self):
        host = FakeHou()
        host.undos.labels.append("Artist edit")
        with pytest.raises(RuntimeError, match="before creation"):
            with host.undos.group("Build"), CreatedNodes():
                raise RuntimeError("before creation")
        assert host.undos.perform_undo_calls == 0
        assert host.undos.labels == ["Artist edit", "Build"]

    def test_cleanup_failure_surfaces_residual_node_and_original_error(self, monkeypatch):
        host, parent = _fresh_lopnet()
        def failed_cleanup():
            raise RuntimeError("unavailable")
        with pytest.raises(ValueError, match="could not finish") as caught:
            with host.undos.group("Build"), CreatedNodes() as own:
                child = own(parent.createNode("null", "temp"))
                monkeypatch.setattr(child, "destroy", failed_cleanup)
                raise ValueError("could not finish")
        assert parent.node("temp") is child
        assert "Cleanup incomplete" in failure_text(caught.value)
        assert child.path() in failure_text(caught.value)
        assert host.undos.perform_undo_calls == 0

    def test_unreadable_history_and_same_name_replacement_never_target_the_replacement(self):
        host, parent = _fresh_lopnet()
        host.undos.undoLabels = lambda: pytest.fail("must not inspect labels")
        with pytest.raises(RuntimeError, match="stopped") as caught:
            with host.undos.group("Build"), CreatedNodes() as own:
                temp = own(parent.createNode("null", "temp"))
                temp.destroy()
                artist = parent.createNode("null", "temp")
                raise RuntimeError("stopped")
        assert parent.node("temp") is artist
        assert artist.path() in failure_text(caught.value)
        assert host.undos.perform_undo_calls == 0


# ---------------------------------------------------------------------------
# component_builder
# ---------------------------------------------------------------------------

class TestComponentBuilderFailurePath:
    def test_mid_build_cleans_only_fresh_nodes_and_retry_rebuilds(self, monkeypatch):
        host, net = _fresh_lopnet()
        _bind(monkeypatch, component_builder, host)
        host.fail_on.add(("componentoutput", "output_undo_cb"))

        with pytest.raises(RuntimeError, match="induced"):
            component_builder.execute(
                {"asset_name": "undo_cb", "parent_path": net.path()})

        assert host.undos.perform_undo_calls == 0
        assert net.node("component_undo_cb") is None, (
            "cleanup did not remove the half-built subnet")

        host.fail_on.clear()
        result = component_builder.execute(
            {"asset_name": "undo_cb", "parent_path": net.path()})
        assert result["status"] == "created"
        assert host.undos.perform_undo_calls == 0  # success performs none

    def test_half_built_component_reports_incomplete(self, monkeypatch):
        host, net = _fresh_lopnet()
        _bind(monkeypatch, component_builder, host)
        comp = host.add_child(net, "component_half", "subnet")
        host.add_child(comp, "geo_half", "componentgeometry")

        result = component_builder.execute(
            {"asset_name": "half", "parent_path": net.path()})

        assert result["status"] == "incomplete"
        assert set(result["missing_nodes"]) == {"mat_half", "output_half"}
        assert host.undos.perform_undo_calls == 0


# ---------------------------------------------------------------------------
# import_megascans
# ---------------------------------------------------------------------------

class TestImportMegascansFailurePath:
    def test_mid_build_cleans_only_fresh_nodes_and_retry_rebuilds(self, monkeypatch):
        host, net = _fresh_lopnet()
        _bind(monkeypatch, import_megascans, host)
        host.fail_on.add(("componentmaterial", "mat_undo_ms"))

        params = {
            "usdc_path": "/tmp/rock.usdc",
            "asset_name": "undo_ms",
            "parent_path": net.path(),
        }
        with pytest.raises(RuntimeError, match="induced"):
            import_megascans.execute(params)

        assert host.undos.perform_undo_calls == 0
        assert net.node("component_undo_ms") is None, (
            "cleanup did not remove the half-built component")

        host.fail_on.clear()
        result = import_megascans.execute(params)
        assert result["status"] == "created"
        assert host.undos.perform_undo_calls == 0

    def test_half_built_component_reports_incomplete(self, monkeypatch):
        host, net = _fresh_lopnet()
        _bind(monkeypatch, import_megascans, host)
        comp = host.add_child(net, "component_half_ms", "subnet")
        host.add_child(comp, "geo_half_ms", "componentgeometry")
        host.add_child(comp, "mat_half_ms", "componentmaterial")

        result = import_megascans.execute({
            "usdc_path": "/tmp/rock.usdc",
            "asset_name": "half_ms",
            "parent_path": net.path(),
        })

        assert result["status"] == "incomplete"
        assert set(result["missing_nodes"]) == {
            "output_half_ms", "mtl_ref_half_ms"}
        assert host.undos.perform_undo_calls == 0


# ---------------------------------------------------------------------------
# scene_template
# ---------------------------------------------------------------------------

class TestSceneTemplateFailurePath:
    def test_mid_build_cleans_only_fresh_nodes_and_retry_rebuilds(self, monkeypatch):
        host, net = _fresh_lopnet()
        _bind(monkeypatch, scene_template, host)
        host.fail_on.add(("camera", "camera1"))

        params = {"scene_name": "undo_st", "parent_path": net.path()}
        with pytest.raises(RuntimeError, match="induced"):
            scene_template.execute(params)

        assert host.undos.perform_undo_calls == 0
        assert net.node("primitive_undo_st") is None, (
            "cleanup did not remove the half-built chain")

        host.fail_on.clear()
        result = scene_template.execute(params)
        assert result["status"] == "created"
        assert host.undos.perform_undo_calls == 0

    def test_half_built_chain_reports_incomplete(self, monkeypatch):
        host, net = _fresh_lopnet()
        _bind(monkeypatch, scene_template, host)
        host.add_child(net, "primitive_half_st", "primitive")

        result = scene_template.execute(
            {"scene_name": "half_st", "parent_path": net.path()})

        assert result["status"] == "incomplete"
        assert set(result["missing_nodes"]) == {
            "camera1", "materials", "physical_sky",
            "render_settings", "render"}
        assert host.undos.perform_undo_calls == 0


# ---------------------------------------------------------------------------
# create_variants
# ---------------------------------------------------------------------------

class TestCreateVariantsFailurePath:
    def test_mid_build_cleans_only_fresh_nodes_and_retry_rebuilds(self, monkeypatch):
        host = FakeHou()
        stage = host.make_stage()
        comp = host.add_child(stage, "comp", "subnet")
        host.add_child(comp, "mat_base", "componentmaterial")
        _bind(monkeypatch, create_variants, host)
        host.fail_on.add(("explorevariants", "explore_comp"))

        params = {
            "component_path": comp.path(),
            "variant_type": "material",
            "variants": [{"name": "red"}, {"name": "blue"}],
        }
        with pytest.raises(RuntimeError, match="induced"):
            create_variants.execute(params)

        assert host.undos.perform_undo_calls == 0
        assert comp.node("mat_red") is None and comp.node("mat_blue") is None, (
            "cleanup did not remove the half-built variants")

        host.fail_on.clear()
        result = create_variants.execute(params)
        assert result["status"] == "created"
        assert host.undos.perform_undo_calls == 0

    def test_half_built_variant_set_reports_incomplete(self, monkeypatch):
        host = FakeHou()
        stage = host.make_stage()
        comp = host.add_child(stage, "comp", "subnet")
        host.add_child(comp, "mat_base", "componentmaterial")
        host.add_child(comp, "mat_red", "componentmaterial")
        _bind(monkeypatch, create_variants, host)

        result = create_variants.execute({
            "component_path": comp.path(),
            "variant_type": "material",
            "variants": [{"name": "red"}, {"name": "blue"}],
            "add_explore_node": False,
        })

        assert result["status"] == "incomplete"
        assert result["missing_nodes"] == ["mat_blue"]
        assert host.undos.perform_undo_calls == 0


def test_geometry_retry_after_unfinished_rewire_cannot_claim_completion(monkeypatch):
    host = FakeHou()
    stage = host.make_stage()
    comp = host.add_child(stage, "component", "subnet")
    base = host.add_child(comp, "original", "componentgeometry")
    terminal = host.add_child(comp, "output", "componentoutput")
    terminal.setInput(0, base)
    _bind(monkeypatch, create_variants, host)
    settings = {
        "component_path": comp.path(), "variant_type": "geometry",
        "variants": [{"name": "a"}, {"name": "b"}], "add_explore_node": False,
    }
    def stopped(*args):
        raise RuntimeError("connection stopped")
    with monkeypatch.context() as patch:
        patch.setattr(terminal, "setInput", stopped)
        with pytest.raises(RuntimeError, match="connection stopped"):
            create_variants.execute(settings)
    assert terminal.inputs() == [base] and not host.undos.perform_undo_calls
    children = comp.children()
    receipt = create_variants.execute(settings)
    assert receipt["status"] == "incomplete" and "unconfirmed" in receipt["warning"]
    assert comp.children() == children and terminal.inputs() == [base]
    terminal.setInput(0, comp.node("geo_variants"))  # simulated artist completes the wire
    assert create_variants.execute(settings)["status"] == "already_exists"
    assert not host.undos.perform_undo_calls


def test_variant_layout_excludes_artist_owned_siblings(monkeypatch):
    host = FakeHou()
    stage = host.make_stage()
    comp = host.add_child(stage, "component", "subnet")
    original = host.add_child(comp, "source", "componentmaterial")
    sibling = host.add_child(stage, "artist", "null")
    _bind(monkeypatch, create_variants, host)
    layouts = []
    def layout(*, items):
        layouts.append(items)
    monkeypatch.setattr(comp, "layoutChildren", layout)
    monkeypatch.setattr(stage, "layoutChildren", layout)
    result = create_variants.execute({
        "component_path": comp.path(), "variant_type": "material",
        "variants": [{"name": "a"}, {"name": "b"}],
    })
    assert result["status"] == "created"
    assert layouts == [(comp.node("mat_a"), comp.node("mat_b")), (stage.node("explore_component"),)]
    assert all(original not in items and sibling not in items and items for items in layouts)
