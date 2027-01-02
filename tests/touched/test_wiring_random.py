"""Random work of an artist and SYNAPSE on a network: nodes, wires, flags, settings, names, undo and redo. A plain model
written from the promise, not from the code, says what may never be lost and what "back" means."""
import copy
import random

import pytest

from synapse.touched import wiring
from tests.touched.living import Living

KINDS = ("box", "xform", "subnet", "merge", "attribwrangle")


class Work:
    def __init__(self, live, rng):
        self.live, self.rng, self.hou, self.count = live, rng, live.hou, 0
        self.nets = [live.scene.geo("g1"), live.scene.geo("g2")]
        with live.scene.building():
            for net in self.nets:
                last = None
                for i in range(rng.randint(1, 4)):
                    last = live.scene.node(net, "xform", "start%d" % i, *([last] if last else []))
                last.setDisplayFlag(True)
                last.setRenderFlag(True)
        self.m = {"made": set(), "touched": set(), "value": {}, "named": {}}
        self.left, self.prints = {}, {}         # what SYNAPSE ever left, also when it was undone since
        self.m["value"] = {key: (v, "artist", [v], False) for key, v in self.values().items()}
        self.past, self.future = [], []

    # -- the model: who last gave each wire list and flag its value, and every value since the artist's
    def values(self):
        out = {}
        for net in self.all(nets=True):
            out["shows", net.sessionId()] = next((c.sessionId() for c in net._children if c.__dict__.get("_display")), None)
            out["renders", net.sessionId()] = next((c.sessionId() for c in net._children if c.__dict__.get("_render")), None)
        for node in self.all():
            out["wires", node.sessionId()] = tuple((i, s.sessionId(), o) for i, (s, o) in sorted(node._wires.items()))
            out["bypass", node.sessionId()] = node._bypass
        return out

    def all(self, nets=False):
        found = [n for net in self.nets for n in net.allSubChildren()]
        return self.nets + [n for n in found if n._type == "subnet"] if nets else found

    def work(self, who, what):
        before, was = self.values(), copy.deepcopy(self.m)
        ids = {n.sessionId() for n in self.all()}
        touched = {id_ for id_ in ids if self.touched(id_)}
        with (self.live.artist() if who == "artist" else self.live.synapse("SYNAPSE: step %d" % len(self.past))):
            what()
        self.past.append(was)
        del self.future[:]
        now = self.values()
        for key, value in now.items():
            if key not in before:
                self.m["value"][key] = (value, who, [value], False)
            elif before[key] != value:
                _, last, chain, same = self.m["value"][key]
                if who == "artist":             # the same as SYNAPSE left once, set by hand: nobody can tell, a known limit
                    same = value in self.left.get(key, ())
                self.m["value"][key] = (value, who, [value] if who == "artist" else ([before[key]] if last == "artist" else chain) + [value], same)
        if who == "synapse":
            self.m["made"] |= {n.sessionId() for n in self.all()} - ids
            for key, value in now.items():
                self.left.setdefault(key, set()).add(value)        # typed again by hand, nobody can tell it from this
            for id_ in (self.m["made"] & now_there(now)) - touched:
                self.prints.setdefault(id_, set()).add(self.content(id_))
        return now

    def touch(self, *nodes):
        for node in nodes:
            while node is not None:
                self.m["touched"].add(node.sessionId())
                node = node.parent()

    def content(self, id_):
        """All there is to the node, but for whether it is shown."""
        top, look = self.hou.nodeBySessionId(id_), self.live.look()
        return top and tuple((look[n.sessionId()][:4], look[n.sessionId()][5]) + ((look[n.sessionId()][4],) if n is not top else ()) for n in (top, *top.allSubChildren()))

    def touched(self, id_):
        return id_ in self.m["touched"] and self.content(id_) not in self.prints.get(id_, ())

    # -- what either of them does
    def step(self, who):
        rng, nodes = self.rng, self.all()
        what = rng.choice(("make", "make", "insert", "insert", "wire", "cut", "bypass", "show", "render", "set", "rename", "delete", "name", "undo", "redo"))
        if what in ("undo", "redo") and who == "synapse":
            what = "insert"
        net = rng.choice(self.all(nets=True))
        inside = list(net.children())
        self.count += 1
        name = "n%d" % self.count
        if what == "undo" and self.past:
            for _ in range(min(rng.randint(1, 3), len(self.past))):
                self.future.append(copy.deepcopy(self.m))
                self.m = self.past.pop()
                self.live.undo()
        elif what == "redo" and self.future:
            self.past.append(copy.deepcopy(self.m))
            self.m = self.future.pop()
            self.live.again()
        elif what == "make":
            def make():
                new = net.createNode(rng.choice(KINDS), name)
                if inside and rng.random() < 0.7:
                    new.setInput(0, rng.choice(inside))
                if rng.random() < 0.3:
                    new.setDisplayFlag(True)
            self.work(who, make)
            self.inner(who, net)
        elif what == "insert" and len(inside) > 1:
            below = rng.choice([n for n in inside if n._wires] or [None])
            if below is None:
                return
            index = rng.choice(sorted(below._wires))
            above = below._wires[index][0]

            def insert():
                new = net.createNode("xform", name)
                new.setInput(0, above)
                below.setInput(index, new)
            self.work(who, insert)
            self.wired(who, below)
            self.inner(who, net)
        elif what == "wire" and len(inside) > 1:
            below, above = rng.sample(inside, 2)
            if self.reaches(above, below):
                return
            index = rng.randint(0, 2) if below._type == "merge" else 0
            self.work(who, lambda: below.setInput(index, above))
            self.wired(who, below)
        elif what == "cut" and [n for n in inside if n._wires]:
            below = rng.choice([n for n in inside if n._wires])
            self.work(who, lambda: below.setInput(rng.choice(sorted(below._wires)), None))
            self.wired(who, below)
        elif what == "bypass" and inside:
            node = rng.choice(inside)
            self.work(who, lambda: node.bypass(not node._bypass))
            self.wired(who, node)
        elif what == "show" and inside:
            node = rng.choice(inside)
            self.work(who, lambda: node.setDisplayFlag(True))
            self.inner(who, net)
        elif what == "render" and inside:
            node = rng.choice(inside)
            self.work(who, lambda: node.setRenderFlag(True))
            self.inner(who, net)
        elif what == "set" and nodes:
            node = rng.choice(nodes)
            if self.number(node) is not None and (who == "artist" or node.sessionId() in self.m["made"]):
                self.work(who, lambda: self.number(node).set(self.count + 0.5))
                self.wired(who, node)
        elif what == "rename" and [n for n in nodes if who == "artist" or n.sessionId() in self.m["made"]]:
            node = rng.choice([n for n in nodes if who == "artist" or n.sessionId() in self.m["made"]])
            self.work(who, lambda: node.setName(name))
            self.wired(who, node)
        elif what == "delete" and inside:
            node = rng.choice(inside)
            self.work(who, lambda: node.destroy())
            self.inner(who, net)
        elif what == "name" and who == "artist":
            users = [n for n in nodes if n._type == "attribwrangle"]
            if users:
                user, used = rng.choice(users), rng.choice(nodes)
                self.work(who, lambda: user.parm("snippet").set('x = point("op:../%s", "P", 0);' % used.name()))
                self.wired(who, user)
                if used is not user and used.parent() is user.parent():      # from elsewhere the words name nothing
                    self.m["named"][user.sessionId()] = used.sessionId()

    @staticmethod
    def number(node):
        return next((p for p in node.parms() if isinstance(p.eval(), float)), None)

    def reaches(self, node, target):
        return node is target or any(self.reaches(s, target) for s, _ in node._wires.values())

    def wired(self, who, node):
        if who == "artist":
            self.touch(node)

    def inner(self, who, net):
        """What an artist does in a network changes the network."""
        if who == "artist":
            self.touch(net)

    # -- the promise
    def check(self):
        live, before, look = self.live, self.values(), self.live.look()
        there = {n.sessionId(): n for n in self.all()}
        with live.scene.read_only():
            plan = wiring.plan(self.hou)
        users = {u: used for u, used in self.m["named"].items() if u in there}
        touched = {id_ for id_ in there.keys() & self.m["made"] if self.touched(id_)}
        names = {id_: n.name() for id_, n in there.items()}
        live.take()
        after, still = self.values(), {n.sessionId() for n in self.all()}
        gone = there.keys() - still
        for id_ in gone:
            assert id_ in self.m["made"], "a node of the artist's went"
            assert id_ not in touched, "a node that the artist touched went"
            assert not [u for u, used in users.items() if u in still and used == id_ and 'op:../%s"' % names[id_] in look_text(there[u])], "a used node went"
        said = dict(plan.left)
        for key, value in after.items():
            now, last, chain, same = self.m["value"][key]
            assert now == before[key], "the model is wrong"
            empty = key[0] in wiring.FLAGS and not self.hou.nodeBySessionId(key[1]).children()
            if empty or same:
                continue
            if last == "artist":
                assert value == now, "%s %s was the artist's" % key
            else:
                assert value in chain, "%s %s has a value it never had" % key
            if key[0] == "wires":
                cut = {w[1] for w in now} - {w[1] for w in value}
                assert not cut & touched, "a node that the artist touched was cut off"
            if last != "artist" and value != chain[0] and not plan.missed:
                path = self.hou.nodeBySessionId(key[1]).path()
                assert any(path == p.split(",")[0] or path.startswith(p.split(",")[0] + "/") for p in said), "%s %s isn't back, and nothing says so" % key
        for id_ in self.m["made"] & still:
            path = self.hou.nodeBySessionId(id_).path()
            assert any(path == p or path.startswith(p + "/") for p in said), "%s stays, and nothing says so" % path
        if plan.backs or plan.nodes:
            live.undo()
            assert live.look() == look, "one undo doesn't bring it back"
        del live.redo[:], self.future[:]
        return len(plan.nodes), len(plan.backs)


def now_there(values):
    return {id_ for kind, id_ in values if kind == "wires"}


def look_text(node):
    return str(node.parm("snippet").eval()) if node.parm("snippet") else ""


def session(scene, monkeypatch, seed):
    rng = random.Random(seed)
    work = Work(Living(scene, monkeypatch), rng)
    share, taken = rng.choice((0.2, 0.5, 0.8)), [0, 0]
    for _ in range(rng.choice((6, 15, 40))):
        work.step("artist" if rng.random() < share else "synapse")
        if rng.random() < 0.15:
            taken = [a + b for a, b in zip(taken, work.check())]
    return [a + b for a, b in zip(taken, work.check())]


@pytest.mark.parametrize("seed", range(400))
def test_nothing_of_the_artists_is_lost_and_nothing_stays_unsaid(scene, monkeypatch, seed):
    session(scene, monkeypatch, seed)
    wiring.forget()


@pytest.mark.parametrize("seed", range(60))
def test_synapses_work_alone_goes_back_whole(scene, monkeypatch, seed):
    rng = random.Random(seed)
    work = Work(Living(scene, monkeypatch), rng)
    was = work.live.look()
    monkeypatch.setattr(rng, "choice", lambda among, real=rng.choice: real([a for a in among if a not in ("delete", "merge", "cut")] if isinstance(among, tuple) else among))
    for _ in range(rng.choice((3, 12, 25))):
        work.step("synapse")
    plan = work.live.take()
    assert not plan.left and not plan.missed and work.live.look() == was
    wiring.forget()
