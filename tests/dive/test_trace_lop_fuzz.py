"""Random light networks. The strongest opinion is worked out while they are built; the trace may say
it can't tell, and may never name another node as the one that sets the value."""
import random

import pytest

from stand_in import World
from synapse.dive import facts
from test_trace_lop import EXP, EXP_ON, INT, put
from tracing import ask

VALUES = (1.0, 3.0, 3.0, 7.0)


class Shot:
    """Keeps, for each node, its layers as [(node that wrote it, exposure or None)], weakest first."""

    def __init__(self, scene, rng):
        self.s, self.rng, self.n, self.layers = scene, rng, 0, {}

    def name(self, stem):
        self.n += 1
        return f"{stem}{self.n}"

    def adds(self, node, at, value, weakest=False):
        own = [(node.path(), value)]
        before = self.layers[at.path()] if at is not None else []
        self.layers[node.path()] = own + before if weakest else before + own
        return node

    def key(self, parent, at=None):
        value = self.rng.choice(VALUES)
        made = self.s.node(parent, "light", self.name("key"), *([at] if at is not None else []),
                           primpath="/lights/key", **{EXP: value})
        return self.adds(made, at, value)

    def other_setting(self, parent, at):
        node = self.s.node(parent, "light", self.name("dim"), at, primpath="/lights/key",
                           **{INT: self.rng.random(), EXP_ON: "none"})
        return self.adds(node, at, None)

    def other_light(self, parent, at):
        node = self.s.node(parent, "light", self.name("fill"), at, primpath="/lights/fill", **{EXP: 3.0})
        return self.adds(node, at, None)

    def script(self, parent, at):
        value = self.rng.choice(VALUES)
        node = self.s.node(parent, "pythonscript", self.name("script"), at)
        self.s.set_python(node, put("/lights/key", "inputs:exposure", value))
        return self.adds(node, at, value)

    def quiet(self, parent, at):
        node = self.s.node(parent, "pythonscript", self.name("quiet"), at)
        self.s.set_python(node, lambda a, _c: a.touch(a.stage.GetPrimAtPath("/lights/key")))
        return self.adds(node, at, None)

    def weak(self, parent, at):
        value = self.rng.choice(VALUES)

        def run(a, _c):
            from pxr import Sdf
            layer = Sdf.Layer.CreateAnonymous("weak.usda")
            layer.ImportFromString('#usda 1.0\nover "lights"\n{\n over "key"\n {\n'
                                   f'  float inputs:exposure = {value}\n }}\n}}\n')
            a.base.insert(0, layer)
        node = self.s.node(parent, "pythonscript", self.name("weak"), at)
        self.s.set_python(node, run)
        return self.adds(node, at, value, weakest=True)

    def null(self, parent, at):
        node = self.s.node(parent, "null", self.name("null"), at)
        self.layers[node.path()] = list(self.layers[at.path()])
        return node

    def merge(self, parent, at):
        """Branches from one node, or from two starts."""
        other = self.chain(parent, at if self.rng.random() < 0.5 else self.key(parent), self.rng.randrange(1, 3))
        node = self.s.node(parent, "merge", self.name("merge"), at, other)
        lists = [self.layers[at.path()], self.layers[other.path()]]
        if self.s.world.merge_first_strongest:
            lists.reverse()
        flat = lists[0] + lists[1]
        self.layers[node.path()] = [x for i, x in enumerate(flat) if x not in flat[i + 1:]]
        return node

    def switch(self, parent, at):
        other = self.chain(parent, at, self.rng.randrange(1, 3))
        pick = self.rng.randrange(2)
        node = self.s.node(parent, "switch", self.name("switch"), at, other, input=pick)
        self.layers[node.path()] = list(self.layers[[at, other][pick].path()])
        return node

    def inside(self, parent, at):
        kept = []

        def build(node):
            first = self.s.node(node, "null", self.name("in"), node.indirectInputs()[0])
            self.layers[first.path()] = list(self.layers[at.path()])
            last = self.chain(node, first, self.rng.randrange(1, 3))
            self.s.display(last)
            kept.append(last)
        name = self.name("rig")
        if self.rng.random() < 0.5:
            node = self.s.asset(parent, name, f"studio::{name}", build, at, delayed=self.rng.random() < 0.5)
        else:
            node = self.s.node(parent, "subnet", name, at)
            with self.s.building():
                build(node)
        self.layers[node.path()] = list(self.layers[kept[0].path()])
        return node

    def chain(self, parent, at, length):
        for _ in range(length):
            kinds = [self.key, self.key, self.other_setting, self.other_light, self.script, self.quiet,
                     self.weak, self.null, self.merge, self.switch, self.inside]
            if str(parent if isinstance(parent, str) else parent.path()).count("/") > 3:
                kinds.pop()
            at = self.rng.choice(kinds)(parent, at)
        return at


def setter(answer):
    """Who the answer says sets it, after the last place it couldn't see through."""
    name = None
    for step in answer.steps:
        if step.did == facts.CANNOT_TELL:
            name = None
        elif step.did in (facts.CREATED, facts.CHANGED) or "one to change" in step.proof:
            name = step.path
    return name


def run(make_scene, world, seeds):
    asked = proven = 0
    for seed in seeds:
        scene = make_scene(world)
        shot = Shot(scene, random.Random(seed))
        last = shot.chain("/stage", shot.key("/stage"), 2 + seed % 6)
        scene.display(last)
        scene.cook_all()
        truth, value = [x for x in shot.layers[last.path()] if x[1] is not None][-1]
        held = last.stage().GetPrimAtPath("/lights/key").GetAttribute("inputs:exposure").Get()
        if held != value:       # layers that carry their input along change which one wins a merge
            assert world.active_layer_accumulates
            continue
        answer = ask(scene, last, "/lights/key exposure")
        asked += 1
        proven += answer.state == facts.PROVEN
        if answer.state != facts.PROVEN and any(truth in note for note in answer.notes):
            continue            # a script that wrote the same value into a shared layer: said, not hidden
        assert setter(answer) in (truth, None), (seed, setter(answer), truth, answer.state)
        assert setter(answer) == truth or answer.state != facts.PROVEN, (seed, "proven, names nobody", truth)
    return asked, proven


def test_no_wrong_setter_in_random_light_networks(make_scene):
    asked, proven = run(make_scene, World(), range(250))
    assert proven >= 0.7 * asked, f"{proven} of {asked}"


@pytest.mark.parametrize("world", [
    World(merge_first_strongest=True), World(merge_first_strongest=False), World(stage_rewinds=True),
    World(active_layer_accumulates=True), World(indirect_input_node="none")], ids=lambda w: w.name)
def test_no_wrong_setter_in_other_worlds(make_scene, world):
    run(make_scene, world, range(1000, 1080))
