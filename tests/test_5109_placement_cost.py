"""Tidying must not freeze Houdini as a network grows (5.109, pass 4).

Times measured before, on stand-ins: stepping a new arrangement past 5,000 nodes
11 s, a note above a stack of 5,000 nodes 6 s, and each note reading every node again.
"""
import json
import time

from synapse.server import network_organise as org
from synapse.server.network_flow import step_aside


class Item:
    def __init__(self, x, y, w, h, name="n", reads=None):
        self.at, self.wh, self.label, self.reads = (x, y), (w, h), name, reads

    def position(self):
        if self.reads is not None:
            self.reads[0] += 1
        return self.at

    def size(self):
        return self.wh

    def name(self):
        return self.label

    def comment(self):
        return self.label

    def items(self):
        return ()

    def setPosition(self, at):
        self.at = tuple(at)

    def setSize(self, wh):
        self.wh = tuple(wh)


class Native:
    Vector2 = staticmethod(tuple)


def test_seating_several_notes_reads_each_node_once():
    reads = [0]
    kids = [Item(10 + i * 2.0, 0, 1, 0.3, reads=reads) for i in range(200)]
    boxes = [Item(-5.0 * i, 0, 3, 4, org._BOX_PREFIX + "d%d" % i) for i in range(6)]
    notes = [Item(0, 0, 1, 1, org._NOTE_PREFIX + "d%d" % i) for i in range(6)]
    parent = Item(0, 0, 0, 0)
    parent.children, parent.networkBoxes, parent.stickyNotes = lambda: kids, lambda: boxes, lambda: notes
    saved = json.dumps({"boxes": {b.label: b.label for b in boxes},
                        "notes": {n.label: "t" for n in notes}, "deleted_notes": []})
    parent.userData = lambda key: saved
    org.seat_notes(Native, parent)
    assert [n.at for n in notes] == [(-5.0 * i, 4.3) for i in range(6)]
    assert reads[0] == len(kids)


def test_a_note_above_a_tall_stack_is_found_in_one_pass():
    box, note = Item(0, 0, 3, 2, "own"), Item(0, 0, 1, 1, "note")
    kids = [Item(0.5, 2.3 + i, 1.1, 0.3) for i in range(5000)] + [Item(0.5, -1.0, 1.1, 0.3)]
    parent = Item(0, 0, 0, 0)
    parent.children, parent.networkBoxes, parent.stickyNotes = lambda: kids, lambda: [], lambda: []
    started = time.perf_counter()
    assert org._note_corner(note, box, parent) == (0, 2.3 + 4999 + 0.3 + 0.3)
    assert time.perf_counter() - started < 1.0


def test_stepping_past_a_long_row_or_column_stays_quick():
    corners = {"/a%d" % i: (0.0, -float(i)) for i in range(8)}
    sizes = {path: (1.13, 0.28) for path in corners}
    column = [(0.0, -float(i), 1.5, 0.3) for i in range(5000)]
    row = [(i * 2.0, 0.0, 1.5, 0.3) for i in range(5000)]
    for occupied, direction, axis in ((column, "horizontal", 1), (row, "vertical", 0)):
        started = time.perf_counter()
        moved = step_aside(corners, sizes, occupied, direction)
        assert time.perf_counter() - started < 1.0
        assert abs(moved["/a0"][axis]) > 4999            # past the last one
