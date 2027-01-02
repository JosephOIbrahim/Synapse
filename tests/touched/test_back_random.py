"""Random work of an artist and SYNAPSE on one node: edits, values typed again, undo, and settings taken back in parts."""
import random

import pytest

from synapse.touched import back, capture, record
from tests.touched import made
from tests.touched.made import NOW
from tests.touched.test_back import box, hand, values  # noqa: F401

NAMES = ("sizex", "sizey", "sizez")


class Work:
    def __init__(self, scene, box, rng):  # noqa: F811
        self.scene, self.box, self.rng, self.stack, self.last_value = scene, box, rng, [], 10.0
        self.now = dict(zip(NAMES, values(box, *NAMES)))
        self.start = dict(self.now)                         # what taking back has to reach
        self.artist = dict.fromkeys(NAMES, False)           # somebody typed the value it has now
        self.ours = dict.fromkeys(NAMES)                    # SYNAPSE's last value that stands
        self.same = dict.fromkeys(NAMES, False)             # typed the same as SYNAPSE's: the records can't tell, a known limit
        self.again = dict.fromkeys(NAMES, False)            # taken back once: what lies under it is SYNAPSE's older work
        self.used = []

    def keep(self):
        self.stack.append(([dict(d) for d in (self.now, self.start, self.artist, self.ours, self.same)], self.box.userData(record.KEY)))

    def undo(self):
        states, data = self.stack.pop()
        self.now, self.start, self.artist, self.ours, self.same = states
        with self.scene.building():
            for name, value in self.now.items():
                self.box.parm(name).set(value)
            if data is not None:
                self.box.setUserData(record.KEY, data)
            elif self.box.userData(record.KEY) is not None:
                self.box.destroyUserData(record.KEY)

    def type(self, name):
        value = self.rng.choice(self.used[-4:]) if self.used and self.rng.random() < 0.4 else self.new()
        if value == self.now[name]:
            return
        self.keep()
        hand(self.scene, self.box, **{name: value})
        self.same[name] |= value == self.ours[name]
        self.now[name], self.artist[name] = value, True

    def new(self):
        self.last_value += 1
        return self.last_value

    def set(self, names):
        value = self.new()
        self.used.append(value)
        self.keep()
        made.changed(self.scene, self.box, dict.fromkeys(names, value), run=capture.run())
        for name in names:
            if self.artist[name]:
                self.start[name], self.artist[name] = self.now[name], False
            self.now[name] = self.ours[name] = value

    def some(self, steps):
        for _ in range(steps):
            what = self.rng.random()
            if what < 0.1:
                self.type(self.rng.choice(NAMES))
            elif what < 0.2:
                for _ in range(min(self.rng.randint(1, 4), len(self.stack))):
                    self.undo()
            else:
                self.set(self.rng.sample(NAMES, self.rng.choice((1, 1, 2, 3))))


@pytest.mark.parametrize("seed", range(250))
def test_nothing_typed_goes_back_unasked_and_every_value_is_right(scene, box, seed):  # noqa: F811
    capture.watch(scene.hou)
    rng = random.Random(seed)
    work = Work(scene, box, rng)
    for _ in range(rng.choice((1, 3))):
        work.some(rng.choice((10, 50, 140)))
        with scene.read_only():
            plan = back.plan(scene.hou, None, back.OPENED, NOW)
        known = [n for n in NAMES if not work.same[n]]
        for item in plan.items:
            if item.setting in known:
                assert not work.artist[item.setting], "%s was typed, and would go back unasked" % item.setting
                assert item.then["raw"] == work.start[item.setting]
        for item in plan.mine:
            if item.setting in known and item.sure and not work.again[item.setting]:
                assert work.artist[item.setting] and item.then["raw"] == work.start[item.setting]
                assert item.ours["raw"] == work.ours[item.setting]
        named = {i.setting for i in (*plan.items, *plan.mine)} | {path.rsplit("/", 1)[-1] for path, _ in plan.left}
        assert all(n in named or work.now[n] == work.start[n] or work.ours[n] is None for n in known), "a setting was left out without a word"
        plan.items = rng.sample(plan.items, rng.randint(0, len(plan.items)))
        if plan.items:
            work.keep()
            back.do(plan, scene.hou)
            for item in plan.items:
                work.now[item.setting] = item.then["raw"]
                work.ours[item.setting] = None
                work.again[item.setting] = True
                work.artist[item.setting] = False
