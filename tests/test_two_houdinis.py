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
def take_back():
    old = m.standing_decisions()[0]
    m.decision("Taken back: " + old.summary, "asked", tags=["withdrawn"], source="user", replaces=old.id)
def standing():
    return len(m.standing_decisions())
def ledger(finding):
    from synapse.memory.models import Memory
    m.store.add(Memory(id="mem_finding", created_at="2026-01-01T00:00:00Z", content=finding,
                       tags=["ledger"]), allow_duplicate_identity=True)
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
def hold(seconds):
    """Another program has the snapshot open, so nobody can read it."""
    from pathlib import Path
    read, end = Path.read_bytes, time.monotonic() + seconds
    def refused(path):
        if path.name == "snapshot.json" and time.monotonic() < end:
            raise PermissionError(13, "held")
        return read(path)
    Path.read_bytes = refused
if len(sys.argv) > 2:
    hold(float(sys.argv[2]))
m = S.SynapseMemory(project_path=sys.argv[1])
for line in sys.stdin:
    name, args = json.loads(line)
    print("> " + json.dumps(globals()[name](*args)), flush=True)
'''


class Houdini:
    def __init__(self, folder, backend, *held):
        env = dict(os.environ, SYNAPSE_MEMORY_BACKEND=backend,
                   PYTHONPATH=os.pathsep.join([PACKAGE] + [p for p in sys.path if p]))
        self.process = subprocess.Popen(
            [sys.executable, "-c", HOUDINI, str(folder), *held], env=env, text=True,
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

    def one(*held):
        running.append(Houdini(tmp_path, backend, *held))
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


DECIDED = "**Decision:** Key exposure stays at 5.5\n**Reasoning:** asked"


def files(tmp_path):
    folder = tmp_path / ".synapse"
    return folder / "memory.jsonl", folder / ".moneta" / "snapshot.json", folder / ".moneta"


def line_of(record):
    """One memory.jsonl line, encrypted as the store writes it."""
    from synapse.memory.store import _get_crypto
    crypto = _get_crypto()
    text = record.to_json()
    return (crypto.encrypt_line(text) if crypto else text) + "\n"


def bad_lines(memory_file):
    """A line cut short, a second record under an id that is there, and another key's."""
    from synapse.memory.models import Memory
    from synapse.memory.store import _get_crypto
    crypto = _get_crypto()
    first = memory_file.read_text(encoding="utf-8").splitlines()[0]
    again = Memory.from_json(crypto.decrypt_line(first) if crypto else first)
    again.tags = ["another"]
    return [line_of(again), "SYNAPSE_ENC_V1:notourkey\n", '{"id": "mem_torn", "crea']


@pytest.mark.usefixtures("moneta_only")
@pytest.mark.parametrize("which", [0, 1, 2], ids=["conflicting", "other-key", "torn"])
def test_a_bad_line_costs_no_decision(start, tmp_path, which):
    memory_file = files(tmp_path)[0]
    a = start()
    a.ask("note", "old")
    a.quit()
    with open(memory_file, "a", encoding="utf-8") as stream:
        stream.write(bad_lines(memory_file)[which])
    a, b = start(), start()
    assert a.ask("decide", "Key exposure stays at 5.5") == "saved"
    assert b.ask("conflicts") == 1
    b.ask("note", "B")                          # B's save keeps A's decision
    a.ask("take_back")
    assert b.ask("standing") == 0
    a.quit()
    b.ask("note", "B again")
    b.quit()
    later = start()
    assert later.ask("standing") == 0
    assert len(later.ask("texts")) == 5


@pytest.mark.usefixtures("moneta_only")
def test_old_lines_are_not_taken_in(start, tmp_path):
    """An upgrader's plain-store file, and what a sleep pass removed before removals
    were noted: neither comes back."""
    from synapse.memory.models import Memory, MemoryTier, MemoryType
    memory_file, _, moneta = files(tmp_path)
    a = start()
    a.ask("note", "forget me")
    assert a.ask("prune") == 1
    a.ask("note", "current")
    a.quit()
    (moneta / "removed.ids").unlink()
    with open(memory_file, "a", encoding="utf-8") as stream:
        stream.writelines(
            line_of(Memory(content=f"from 2025, {kind.value}", memory_type=kind,
                           tier=MemoryTier.SHOW, created_at="2025-03-01T00:00:00Z"))
            for kind in (MemoryType.NOTE, MemoryType.DECISION))
    assert reopened(start) == ["current"]


@pytest.mark.usefixtures("moneta_only")
def test_saved_even_when_the_line_cannot_be(start, tmp_path):
    memory_file = files(tmp_path)[0]
    a, b = start(), start()
    memory_file.unlink(missing_ok=True)
    memory_file.mkdir()                         # nothing can be appended to it
    assert a.ask("decide", "Key exposure stays at 5.5") == "saved"
    b.ask("note", "B")
    holder = hold(tmp_path, "moneta")
    try:                                        # neither snapshot nor line
        assert a.ask("decide", "Fill exposure stays at 2.0") == "kept for now"
    finally:
        holder.kill()
        holder.wait()
    a.quit()
    b.quit()
    assert len(reopened(start)) == 3


@pytest.mark.usefixtures("moneta_only")
def test_bad_bytes_in_removed_ids(start, tmp_path):
    a = start()
    a.ask("note", "old")
    (files(tmp_path)[2] / "removed.ids").write_bytes(b"\xff\xfe junk\n")
    b = start()
    a.ask("decide", "Key exposure stays at 5.5")
    b.ask("note", "B")
    assert b.ask("conflicts") == 1
    a.quit()
    b.quit()
    assert len(reopened(start)) == 3


@pytest.mark.usefixtures("moneta_only")
def test_a_damaged_snapshot_is_copied_and_saving_goes_on(start, tmp_path):
    _, snapshot, moneta = files(tmp_path)
    a = start()
    a.ask("note", "first")
    snapshot.write_bytes(b"half a sna")
    a.ask("note", "second")
    a.quit()
    assert [copy.read_bytes() for copy in moneta.glob("snapshot.json.damaged-*")] == [b"half a sna"]
    b = start()
    assert b.ask("texts") == ["first", "second"]
    assert b.ask("decide", "Key stays 5.5") == "saved"


@pytest.mark.usefixtures("moneta_only")
def test_a_snapshot_somebody_holds_is_not_a_damaged_one(start, tmp_path):
    _, _, moneta = files(tmp_path)
    a, b = start(), start()
    b.ask("note", "theirs")
    a.ask("hold", 2)
    a.ask("note", "mine")       # refused: theirs could not be read
    b.quit()
    a.process.kill()            # and no later save of this one lands
    c = start("0.5")            # held while it opens, too
    assert c.ask("texts") == ["mine", "theirs"]
    assert c.ask("decide", "Key stays 5.5") == "saved"
    assert [p.name for p in moneta.glob("snapshot.json.*")] == []


@pytest.mark.usefixtures("moneta_only")
def test_after_a_sleep_pass_its_own_snapshot_is_not_read_again(start):
    a = start()
    a.ask("note", "x")
    a.ask("prune")
    a.ask("hold", 60)
    assert a.ask("decide", "Key stays 5.5") == "saved"


@pytest.mark.usefixtures("moneta_only")
def test_saving_goes_on_when_removed_ids_cannot_be_read(start, tmp_path):
    _, _, moneta = files(tmp_path)
    a = start()
    a.ask("note", "first")
    (moneta / "removed.ids").mkdir()
    assert a.ask("decide", "Key stays 5.5") == "saved"


@pytest.mark.usefixtures("moneta_only")
def test_the_ledger_keeps_both_rows_of_one_id(start):
    a, b = start(), start()
    a.ask("ledger", "one finding")
    b.ask("ledger", "the other finding")
    a.quit()
    b.quit()
    assert reopened(start) == ["one finding", "the other finding"]


@pytest.mark.usefixtures("moneta_only")
def test_a_note_refused_at_exit_comes_back(start, tmp_path):
    a = start()
    a.ask("note", "before")
    holder = hold(tmp_path, "moneta")
    try:
        a.ask("note", "while held")
        a.quit()
    finally:
        holder.kill()
        holder.wait()
    assert reopened(start) == ["before", "while held"]


@pytest.mark.usefixtures("moneta_only")
@pytest.mark.parametrize("damage", ["older", "empty"])
def test_lost_records_come_back(start, tmp_path, damage):
    snapshot = files(tmp_path)[1]
    a = start()
    a.ask("note", "first")
    older = snapshot.read_bytes()
    a.ask("note", "second")
    a.ask("decide", "Key exposure stays at 5.5")
    a.quit()
    # "older": what an earlier SYNAPSE's overwrite left behind, where only decisions
    # come back. "empty": a damaged file, where everything does.
    snapshot.write_bytes(older if damage == "older" else b"")
    back = [DECIDED, "first"] + (["second"] if damage == "empty" else [])
    assert reopened(start) == back
    assert reopened(start) == back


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


@pytest.mark.usefixtures("moneta_only")
def test_a_decision_refused_over_an_unread_snapshot_survives_a_crash(start):
    a, b = start(), start()
    b.ask("note", "theirs")
    a.ask("hold", 60)
    assert a.ask("decide", "Key stays 5.5") == "kept for now"
    b.quit()
    a.process.kill()            # and no later save of this one lands
    a.process.wait()
    assert start().ask("standing") == 1
