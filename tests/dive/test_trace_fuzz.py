"""Random networks whose true history is written down while they are built. The trace may say it can't
tell. It may never name a node that didn't do it, and an answer it calls proven has to be complete."""
import random

import numpy as np
import pytest

from stand_in import World
from synapse.dive import facts
from tracing import ask

REDS = [(1, 0, 0), (0, 0, 1), (0.5, 0.5, 0.5)]


class Net:
    """Builds nodes and keeps, for each node, who made and who changed each attribute."""

    def __init__(self, scene, rng):
        self.s, self.rng, self.n, self.history = scene, rng, 0, {}
        self.either = set()        # nodes with more than one true account
        self.home = scene.geo()

    def name(self, stem):
        self.n += 1
        return f"{stem}{self.n}"

    def tell(self, node, history):
        self.history[node.path()] = history
        return node

    def of(self, node):
        return {k: (set(a), set(b)) for k, (a, b) in self.history[node.path()].items()}

    def values(self, node, key):
        return node.geometry()._geo.attribs[key[0]][key[1]].values

    def wrote(self, node, source, key):
        """After ``node`` wrote ``key``: it made it, changed it, or gave it the value it had."""
        told = self.of(source)
        if key not in told:
            told[key] = ({node.path()}, set())
        elif len(self.values(node, key)) != len(self.values(source, key)) or \
                not np.array_equal(self.values(node, key), self.values(source, key)):
            told[key][1].add(node.path())
        return self.tell(node, told)

    # -- sources ---------------------------------------------------------------------------------
    def start(self, parent):
        kind = self.rng.choice(["box", "grid"])
        node = self.s.node(parent, kind, self.name(kind))
        return self.tell(node, {("point", "P"): ({node.path()}, set())})

    # -- steps -----------------------------------------------------------------------------------
    def color(self, parent, at):
        cls = self.rng.choice(["point", "point", "prim"])
        rgb = self.rng.choice(REDS)
        node = self.s.node(parent, "color", self.name("color"), at, color=rgb)
        self.s.set(node, **{"class": {"prim": 1, "point": 2}[cls]})
        if cls == "prim":               # the stand-in's own color cook doesn't know "primitive"
            self.s.set_python(node, lambda geo, _c: geo.set("prim", "Cd", rgb, "float"))
        if self.rng.random() < 0.3 and cls == "point":
            self.s.set(node, group="0-2", grouptype="points")
        return self.wrote(node, at, (cls, "Cd"))

    def paint(self, parent, at):
        name = self.rng.choice(["Cd", "mask"])
        seed = self.rng.randrange(1000)

        def run(geo, _c):
            geo.set("point", name, np.random.default_rng(seed).random((geo.npoints, 3)), "float")
        return self.wrote(self.s.wrangle(parent, self.name("paint"), at, run=run), at, ("point", name))

    def flat(self, parent, at):
        value = self.rng.choice(REDS)
        node = self.s.wrangle(parent, self.name("flat"), at, snippet="@mask = 1;",
                              run=lambda geo, _c: geo.set("point", "Cd", value, "float"))
        return self.wrote(node, at, ("point", "Cd"))

    def liar(self, parent, at):
        node = self.s.wrangle(parent, self.name("liar"), at, snippet="@Cd = {1,0,0}; @mask = 1;",
                              run=lambda geo, _c: None)
        return self.tell(node, self.of(at))

    def delete(self, parent, at):
        name = self.rng.choice(["Cd", "mask"])
        node = self.s.node(parent, "attribdelete", self.name("delete"), at, ptdel=name)
        told = self.of(at)
        told.pop(("point", name), None)
        return self.tell(node, told)

    def rename(self, parent, at):
        a, b = self.rng.choice([("Cd", "mask"), ("mask", "Cd")])
        script = self.rng.random() < 0.5

        def run(geo, _c):
            if geo.has("point", a):
                geo.set("point", b, geo.get("point", a), "float")
                geo.remove("point", a)
        node = self.s.wrangle(parent, self.name("script"), at, run=run) if script else \
            self.s.node(parent, "attribute", self.name("rename"), at, frompt1=a, topt1=b)
        told = self.of(at)
        if ("point", a) in told:
            told[("point", b)] = told.pop(("point", a))
        return self.tell(node, told)

    def promote(self, parent, at):
        """prim to point: every point takes the first primitive's value."""
        node = self.s.node(parent, "attribpromote", self.name("promote"), at, inname="Cd",
                           inclass="primitive", outclass="point", method="first")

        def run(geo, _c):
            if geo.has("prim", "Cd") and len(geo.get("prim", "Cd")):
                geo.set("point", "Cd", np.tile(geo.get("prim", "Cd")[0], (geo.npoints, 1)), "float")
                geo.remove("prim", "Cd")
        self.s.set_python(node, run)
        told = self.of(at)
        if ("prim", "Cd") in told and len(self.values(at, ("prim", "Cd"))):    # else nothing to promote
            told[("point", "Cd")] = told.pop(("prim", "Cd"))
        return self.tell(node, told)

    def sort(self, parent, at):
        node = self.s.node(parent, "sort", self.name("sort"), at, ptsort=self.rng.choice(["rev", "byx"]))
        return self.tell(node, self.of(at))

    def move(self, parent, at):
        return self.wrote(self.s.node(parent, "xform", self.name("move"), at, t=(0, 1, 0)), at, ("point", "P"))

    def cut(self, parent, at):
        return self.tell(self.s.node(parent, "blast", self.name("cut"), at, group="0-1", grouptype="points"),
                         self.of(at))

    def bypassed(self, parent, at):
        node = self.s.node(parent, "color", self.name("off"), at, color=(1, 0, 0))
        with self.s.building():
            node.bypass(True)
        return self.tell(node, self.of(at))

    def side(self, parent, at):
        """A wrangle with a second input it only looks at, and its own color."""
        other = self.color(parent, self.start(parent))
        value = self.rng.choice(REDS)
        node = self.s.wrangle(parent, self.name("side"), at, other,
                              run=lambda geo, _c: geo.set("point", "Cd", value, "float"))
        return self.wrote(node, at, ("point", "Cd"))

    def merge(self, parent, at):
        other = self.chain(parent, self.start(parent), self.rng.randrange(3))
        pair = [at, other]
        self.rng.shuffle(pair)
        node = self.s.node(parent, "merge", self.name("merge"), *pair)
        told, second = self.of(at), self.of(other)
        if not other.geometry()._geo.npoints:           # an empty branch brings names, no values
            second = {k: (set(), set()) for k in second}
        elif not at.geometry()._geo.npoints:
            told = {k: (set(), set()) for k in told}
        for key, (made, changed) in second.items():
            told.setdefault(key, (set(), set()))
            told[key][0].update(made)
            told[key][1].update(changed)
        return self.tell(node, told)

    def switch(self, parent, at):
        other = self.chain(parent, at, self.rng.randrange(1, 3))
        pick = self.rng.randrange(2)
        node = self.s.node(parent, "switch", self.name("switch"), at, other, input=pick)
        return self.tell(node, self.of([at, other][pick]))

    def dive(self, parent, at, locked):
        """The steps so far end at a subnet's input; more follow inside it."""
        inner = []

        def build(node):
            first = self.s.node(node, "null", self.name("in"), node.indirectInputs()[0])
            self.tell(first, self.of(at))
            last = self.chain(node, first, self.rng.randrange(1, 4))
            self.s.display(last)
            inner.append(last)
        if locked:
            name = self.name("asset")
            node = self.s.asset(parent, name, f"studio::{name}", build, at, delayed=self.rng.random() < 0.5)
        else:
            node = self.s.node(parent, "subnet", self.name("subnet"), at)
            with self.s.building():
                build(node)
        return self.tell(node, self.of(inner[0]))

    def subnet(self, parent, at):
        return self.dive(parent, at, False)

    def asset(self, parent, at):
        return self.dive(parent, at, True)

    def borrow(self, parent, at):
        """A wrangle that takes Cd from its second input, point by point."""
        other = self.paint_cd(parent, self.start(parent))

        def run(geo, c):
            rows = c.geo(1).get("point", "Cd")
            geo.set("point", "Cd", rows[np.arange(geo.npoints) % len(rows)], "float")
        node = self.s.wrangle(parent, self.name("borrow"), at, other, run=lambda geo, c: run(geo, c))
        told, had = self.of(at), self.of(at).get(("point", "Cd"))
        made, changed = self.of(other)[("point", "Cd")]
        # Either is a true account: it changed what it had, or it brought the other one in.
        told[("point", "Cd")] = (made | (had[0] if had else set()),
                                 changed | ((had[1] | {node.path()}) if had else set()))
        self.either.add(node.path())
        return self.tell(node, told)

    def paint_cd(self, parent, at):
        seed = self.rng.randrange(1000)
        node = self.s.wrangle(parent, self.name("paint"), at, snippet="v@Cd = rand(@ptnum);", run=lambda geo, _c: geo.set(
            "point", "Cd", np.random.default_rng(seed).random((geo.npoints, 3)), "float"))
        return self.wrote(node, at, ("point", "Cd"))

    def cut_and_rename(self, parent, at):
        """A script that renames Cd to mask and takes points away in the same go."""
        def run(geo, _c):
            if geo.has("point", "Cd"):
                geo.set("point", "mask", geo.get("point", "Cd"), "float")
                geo.remove("point", "Cd")
            if geo.npoints > 4:
                geo.__dict__.update(geo.rebuild(np.arange(2, geo.npoints)).__dict__)
        node = self.s.wrangle(parent, self.name("both"), at, run=run)
        told = self.of(at)
        if ("point", "Cd") in told:
            told[("point", "mask")] = told.pop(("point", "Cd"))
        return self.tell(node, told)

    def loop(self, parent, at):
        """Everything inside is one step, and it is the end of the block that is named."""
        begin = self.s.node(parent, "block_begin", self.name("begin"), at, method="piece")
        body = self.paint_cd(parent, self.tell(begin, self.of(at)))
        end = self.s.node(parent, "block_end", self.name("end"), body)
        self.s.set(end, blockpath=f"../{begin.name()}")
        self.s.set(begin, blockpath=f"../{end.name()}")
        return self.wrote(end, at, ("point", "Cd"))

    def elsewhere(self, parent, at):
        if self.s.hou.node(parent.path()).type().name() != "geo":
            return self.liar(parent, at)
        node = self.s.node(parent, "object_merge", self.name("bring"), objpath1=at.path())
        return self.tell(node, self.of(at))

    def chain(self, parent, at, length):
        for _ in range(length):
            kinds = [self.color, self.paint, self.flat, self.liar, self.delete, self.rename, self.sort,
                     self.promote, self.move, self.cut, self.bypassed, self.side, self.merge, self.switch, self.borrow, self.cut_and_rename,
                     self.loop,
                     self.subnet, self.asset, self.elsewhere]
            if parent.path().count("/") > 4:
                kinds = kinds[:-3]
            at = self.rng.choice(kinds)(parent, at)
        return at


def check(answer, truth, seed, loose=False):
    """Right names only; and complete when it says proven."""
    made, changed = truth
    named = {s.path for s in answer.steps if s.did == facts.CREATED}
    differs = {s.path for s in answer.steps if s.did == facts.CHANGED}
    assert named <= made, (seed, named, made)
    assert differs <= changed, (seed, differs, changed)
    if answer.state == facts.PROVEN and not loose:
        inside = {s.path for s in answer.steps if s.did == facts.OPAQUE}        # a loop: never proven
        assert not inside and made == named, (seed, "proven, but some are missing", named, made)
        shown = {s.path for s in answer.steps}
        assert changed <= shown, (seed, "a change is not shown", changed - shown)
    return answer.state == facts.PROVEN


def run(make_scene, world, seeds):
    asked = proven = 0
    for seed in seeds:
        scene = make_scene(world)
        net = Net(scene, random.Random(seed))
        last = net.chain(net.home, net.start(net.home), 3 + seed % 6)
        scene.display(last)
        scene.cook_all()
        for (cls, name), truth in net.history[last.path()].items():
            asked += 1
            proven += check(ask(scene, last, f"{cls} {name}"), truth, seed, bool(net.either))
    return asked, proven


def test_no_wrong_name_in_random_networks(make_scene):
    asked, proven = run(make_scene, World(), range(400))
    # Lower than it could be on purpose: a node whose second input has the color too, and whose values are
    # new, may have used that input. Such an answer is only partly shown, and so is one from inside a loop.
    assert proven >= 0.68 * asked, f"{proven} of {asked}"


@pytest.mark.parametrize("world", [World(data_ids="fresh"), World(data_ids="stale"),
                                   World(upstream_recooks=True), World(indirect_input_node="none")],
                         ids=lambda w: w.name)
def test_no_wrong_name_in_other_worlds(make_scene, world):
    run(make_scene, world, range(1000, 1080))
