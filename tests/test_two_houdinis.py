"""Two Houdinis open on scenes in one folder share $HIP/.synapse. Neither may
overwrite what the other saved. Every "Houdini" here is a real process."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from synapse.memory import moneta_runtime

PACKAGE = str(Path(__file__).resolve().parent.parent / "python")

# One command per line in, one JSON answer per line out. ``m`` is this process's memory.
HOUDINI = r'''
import json, logging, os, sys, time
logging.basicConfig(level=logging.CRITICAL)
from synapse.memory import store as S
from synapse.memory.models import MemoryQuery
EDIT = [{"op": "set_parm", "node": "/stage/key", "parm": "exposure", "value": 3.0}]
def note(text):
    m.note(text)
def decide(text):
    try:
        m.decision(text, "asked", targets=[{"node": "/stage/key", "parm": "exposure", "value": 5.5}],
                   tier=S.MemoryTier.SHOW)
    except S.NotOnDiskYet:
        return "kept for now"
    return "saved"
def texts():
    return sorted(x.content for x in m.store.all())
def conflicts():
    return len(m.decision_conflicts(EDIT))
def found(text):
    return len(m.store.search(MemoryQuery(text=text)))
def close():
    getattr(m.store, "close", m.save)()
def prune():
    real = time.time
    time.time = lambda: real() + 30 * 86400
    try:
        return m.store.run_sleep_pass().pruned
    finally:
        time.time = real
m = S.SynapseMemory(project_path=sys.argv[1])
for line in sys.stdin:
    name, args = json.loads(line)
    print("> " + json.dumps(globals()[name](*args)), flush=True)
'''


class Houdini:
    def __init__(self, folder, backend):
        env = dict(os.environ, SYNAPSE_MEMORY_BACKEND=backend,
                   PYTHONPATH=os.pathsep.join([PACKAGE] + [p for p in sys.path if p]))
        self.process = subprocess.Popen(
            [sys.executable, "-c", HOUDINI, str(folder)], env=env, text=True,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def send(self, name, *args):
        self.process.stdin.write(json.dumps([name, args]) + "\n")
        self.process.stdin.flush()

    def answer(self):
        for line in self.process.stdout:
            if line.startswith("> "):
                return json.loads(line[2:])
        raise AssertionError(f"that Houdini died (exit {self.process.wait()})")

    def ask(self, name, *args):
        self.send(name, *args)
        return self.answer()

    def quit(self, close=True):
        if close:
            self.ask("close")
        self.process.stdin.close()
        self.process.wait(timeout=60)


@pytest.fixture(params=["moneta", "jsonl"])
def backend(request):
    if request.param == "moneta" and not moneta_runtime.moneta_available():
        pytest.skip("Moneta is not installed")
    return request.param


@pytest.fixture
def start(tmp_path, backend):
    running = []

    def one():
        running.append(Houdini(tmp_path, backend))
        running[-1].ask("texts")        # loaded
        return running[-1]

    yield one
    for houdini in running:
        if houdini.process.poll() is None:
            houdini.process.kill()
            houdini.process.wait()


def reopened(start):
    houdini = start()
    texts = houdini.ask("texts")
    houdini.quit()
    return texts


def test_both_add_in_turns(start):
    a, b = start(), start()
    for number in range(4):
        a.ask("note", f"A{number}")
        b.ask("note", f"B{number}")
    a.quit()
    b.quit()
    assert reopened(start) == ["A0", "A1", "A2", "A3", "B0", "B1", "B2", "B3"]


def test_both_at_the_same_moment(start):
    a, b = start(), start()
    for number in range(40):
        a.send("note", f"A{number:02d}")
        b.send("note", f"B{number:02d}")
    for _ in range(40):
        a.answer()
        b.answer()
    a.quit()
    b.quit()
    assert reopened(start) == sorted(f"{who}{n:02d}" for who in "AB" for n in range(40))


@pytest.mark.parametrize("closes_last", ["the idle one", "the busy one"])
def test_one_only_opens_and_closes(start, closes_last):
    first = start()
    first.ask("note", "old")
    first.quit()
    idle, busy = start(), start()
    for number in range(3):
        busy.ask("note", f"new{number}")
    for houdini in ([busy, idle] if closes_last == "the idle one" else [idle, busy]):
        houdini.quit()
    assert reopened(start) == ["new0", "new1", "new2", "old"]


def test_a_decision_made_in_one_holds_in_the_other(start):
    a, b = start(), start()
    assert b.ask("conflicts") == 0
    assert a.ask("decide", "Key exposure stays at 5.5") == "saved"
    assert b.ask("conflicts") == 1              # while both are open
    assert b.ask("found", "exposure stays") == 1
    b.ask("note", "B")
    a.quit()
    b.quit()
    later = start()
    assert later.ask("conflicts") == 1


HOLD = r'''
import sys, time
from synapse.core.file_lock import locked
with locked(sys.argv[1]):
    print("held", flush=True)
    time.sleep(120)
'''


def hold(tmp_path, backend):
    """A process in the middle of a save that does not end."""
    name = ".moneta/store" if backend == "moneta" else "memory.jsonl"
    holder = subprocess.Popen(
        [sys.executable, "-c", HOLD, str(tmp_path / ".synapse" / name)], text=True,
        stdout=subprocess.PIPE, env=dict(os.environ, PYTHONPATH=PACKAGE))
    assert holder.stdout.readline().strip() == "held"
    return holder


def test_a_save_that_cannot_get_its_turn_loses_nothing(start, tmp_path, backend):
    a = start()
    a.ask("note", "before")
    holder = hold(tmp_path, backend)
    try:
        assert a.ask("decide", "Key exposure stays at 5.5") == "kept for now"
    finally:
        holder.kill()                           # killed while it holds the lock
        holder.wait()
    a.ask("note", "after")                      # the next one goes on at once
    if backend == "moneta":
        a.process.kill()                        # no clean exit, and the lock files stay
        a.process.wait()
    else:
        a.quit()
    b = start()
    assert b.ask("conflicts") == 1
    assert len(b.ask("texts")) == 3


@pytest.fixture
def moneta_only(backend):
    if backend != "moneta":
        pytest.skip("the plain store has no snapshot and no sleep pass")


@pytest.mark.usefixtures("moneta_only")
@pytest.mark.parametrize("damage", ["older", "empty"])
def test_lost_records_come_back(start, tmp_path, damage):
    snapshot = tmp_path / ".synapse" / ".moneta" / "snapshot.json"
    a = start()
    a.ask("note", "first")
    older = snapshot.read_bytes()
    a.ask("note", "second")
    a.quit()
    # "older": what another Houdini's overwrite left behind. "empty": a damaged file.
    snapshot.write_bytes(older if damage == "older" else b"")
    assert reopened(start) == ["first", "second"]
    assert reopened(start) == ["first", "second"]


@pytest.mark.usefixtures("moneta_only")
def test_pruned_records_stay_gone(start):
    a, b = start(), start()
    a.ask("note", "forget me")
    b.ask("note", "me too")
    assert a.ask("found", "me too")             # A has both before the pass
    assert a.ask("prune") == 2
    b.ask("note", "later")                      # B still had both in memory
    assert b.ask("texts") == ["later"]
    b.quit()
    a.quit()
    assert reopened(start) == ["later"]
