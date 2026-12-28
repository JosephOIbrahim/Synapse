"""W3-HARDEN target 1 — crash recovery: a write interrupted mid-stage leaves the
root intact and the last durable state readable.

Spec ``docs/SYNAPSE-memory-engineering-spec.md`` §8: *"Crash-recovery: partial
stage writes don't corrupt the root."* Acceptance: *"kill-mid-write then reopen:
root parses, last durable memory readable, no corruption."*

The mechanism under test (VERIFIED live, not asserted from docs):
  * Moneta ``durability.snapshot_ecs`` writes ``snapshot.json.tmp`` -> ``fsync``
    -> ``os.replace`` (atomic). An interruption before the replace leaves the
    previous good ``snapshot.json`` untouched — never a torn root.
    (moneta/durability.py:108-116)
  * ``MonetaBackedStore.add()`` snapshots synchronously on EVERY deposit, so the
    "last durable state" is the last completed deposit (moneta_store.py:445-456).
  * A deposit whose snapshot was refused is in ``memory.jsonl`` and is noted as
    owed, and the next open brings it back (``MonetaBackedStore._recover``). One
    that died with the process before that line was written is gone.
  * On reopen, ``MonetaBackedStore._quarantine_if_corrupt`` runs BEFORE Moneta's
    bare ``json.load`` hydrate, so even a somehow-torn root is renamed aside and
    the store opens fresh rather than crashing (moneta_store.py:319-350).

Skipped cleanly (house rule: unobtainable -> UNKNOWN, never a silent pass) when
Moneta is not importable in this environment.
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from synapse.memory import moneta_runtime as mr

pytestmark = pytest.mark.skipif(
    not mr.moneta_available(),
    reason=f"Moneta not importable ({mr.import_error()}) — crash-recovery is "
           "UNKNOWN in this environment, not a pass",
)

from synapse.memory.moneta_store import MonetaBackedStore  # noqa: E402
from synapse.memory.models import Memory, MemoryType  # noqa: E402


def _mem(cid: str, content: str) -> Memory:
    return Memory(id=cid, content=content, summary=content,
                  memory_type=MemoryType.NOTE)


def _reopen_ids(storage_dir) -> list:
    store = MonetaBackedStore.from_storage_dir(storage_dir)
    try:
        return sorted(m.id for m in store.all())
    finally:
        store.close()


# ---------------------------------------------------------------------------
# in-process: a snapshot whose atomic replace is interrupted leaves the prior
# durable root intact and readable.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("backend", ["moneta", ""])
def test_interrupted_replace_leaves_the_prior_root_whole_and_owes_the_rest(tmp_path, monkeypatch, backend):
    """With Moneta as the memory, every record has a line in memory.jsonl too. Opened on its
    own there is no such file here, and the refused deposit is gone."""
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", backend)
    import moneta.durability as _dur

    store = MonetaBackedStore.from_storage_dir(tmp_path)
    store.add(_mem("mem_A", "durable first deposit"))  # save() completes -> A durable
    assert store.count() == 1
    snap = tmp_path / ".moneta" / "snapshot.json"
    root = snap.read_bytes()

    # Now interrupt the NEXT snapshot exactly at the atomic replace, as a hard
    # crash would. save() swallows the failure (a failed persist must not crash
    # the panel) — the point is the ON-DISK root is untouched. The interruption
    # stays in force through close() too: a real crash never gets a clean
    # re-persist of B, so neither does this model (removing the restore is what
    # separates "crash" from "handled error then tidy shutdown").
    def boom_replace(src, dst, *a, **k):
        raise RuntimeError("simulated crash at os.replace")

    monkeypatch.setattr(_dur.os, "replace", boom_replace)
    store.add(_mem("mem_B", "deposit whose persist is interrupted"))
    # What the artist is told rests on this: kept, not on disk yet, and tried again.
    assert "tried again" in store.health()["unsaved"]
    store.close()  # close()'s own save() also fails (caught); no snapshot ever holds B

    # The good root is untouched, byte for byte, and holds A alone.
    assert snap.read_bytes() == root
    assert "mem_A" in root.decode("utf-8") and "mem_B" not in root.decode("utf-8")
    json.loads(root)                                  # parses -> not torn

    # B's line is in memory.jsonl, and the refused save noted that it is owed. So the
    # next open brings it back, once, beside A.
    monkeypatch.undo()
    monkeypatch.setenv("SYNAPSE_MEMORY_BACKEND", backend)
    expected = ["mem_A", "mem_B"] if backend else ["mem_A"]
    assert _reopen_ids(tmp_path) == expected
    assert _reopen_ids(tmp_path) == expected


# ---------------------------------------------------------------------------
# true hard kill at the exact os.replace instant of the 2nd deposit. Not os._exit():
# inside hython that runs Houdini's exit callbacks first, and the store's close()
# then waits for the save it interrupted. The operating system's kill runs nothing.
# ---------------------------------------------------------------------------

def test_hard_kill_at_replace_instant_preserves_last_durable(tmp_path):
    child = textwrap.dedent('''
        import os, signal, sys
        sys.path.insert(0, "python")
        from synapse.memory import moneta_runtime
        assert moneta_runtime.moneta_available()  # finds MONETA_SRC, as the parent did
        from synapse.memory.moneta_store import MonetaBackedStore
        from synapse.memory.models import Memory, MemoryType
        import moneta.durability as _dur
        d = sys.argv[1]
        def mk(cid): return Memory(id=cid, content=cid, summary=cid, memory_type=MemoryType.NOTE)
        s = MonetaBackedStore.from_storage_dir(d)
        s.add(mk("mem_A"))                     # A durably saved (replace #1 ok)
        _armed = {"go": False}
        _real = _dur.os.replace
        def killing_replace(src, dst, *a, **k):
            if _armed["go"]:
                # hard death mid-write, before replace (on Windows: TerminateProcess)
                os.kill(os.getpid(), 137 if os.name == "nt" else signal.SIGKILL)
            return _real(src, dst, *a, **k)
        _dur.os.replace = killing_replace
        _armed["go"] = True
        s.add(mk("mem_B"))                     # dies inside this deposit's snapshot
        print("CHILD-SURVIVED-UNEXPECTEDLY")   # must never print
    ''')
    cf = tmp_path / "killchild.py"
    cf.write_text(child)
    proc = subprocess.run([sys.executable, str(cf), str(tmp_path)],
                          cwd=str(Path.cwd()), timeout=120,
                          capture_output=True, text=True)
    assert "CHILD-SURVIVED-UNEXPECTEDLY" not in proc.stdout, proc.stdout
    killed = 137 if os.name == "nt" else -signal.SIGKILL
    assert proc.returncode == killed, (proc.returncode, proc.stdout, proc.stderr)

    snap = tmp_path / ".moneta" / "snapshot.json"
    assert snap.exists()
    json.loads(snap.read_text(encoding="utf-8"))     # root parses after hard kill
    assert _reopen_ids(tmp_path) == ["mem_A"]         # last durable readable


# ---------------------------------------------------------------------------
# belt-and-suspenders: a genuinely torn root is quarantined on reopen, not
# loaded and not crashed.
# ---------------------------------------------------------------------------

def test_torn_root_is_quarantined_on_reopen(tmp_path):
    base = tmp_path / ".moneta"
    base.mkdir(parents=True)
    snap = base / "snapshot.json"
    snap.write_text('{"snapshot_version": 1, "rows": [ {"entity_id": ', encoding="utf-8")

    store = MonetaBackedStore.from_storage_dir(tmp_path)  # must NOT crash
    try:
        assert store.count() == 0  # started fresh rather than loading the torn root
    finally:
        store.close()
    quarantined = list(base.glob("snapshot.json.corrupt-*"))
    assert quarantined, "a torn root must be quarantined, not silently discarded"


def test_orphan_tmp_is_never_loaded_as_root(tmp_path):
    store = MonetaBackedStore.from_storage_dir(tmp_path)
    store.add(_mem("mem_A", "the real durable root"))
    store.close()

    base = tmp_path / ".moneta"
    # A leftover partial tmp from an earlier interrupted write, full of garbage.
    (base / "snapshot.json.tmp").write_text("GARBAGE NOT JSON", encoding="utf-8")

    assert _reopen_ids(tmp_path) == ["mem_A"]  # the .tmp is ignored; A survives


# ---------------------------------------------------------------------------
# pin the write primitive: the snapshot is written tmp-first then os.replace'd
# (a regression to a direct in-place write would reintroduce the torn-root risk)
# ---------------------------------------------------------------------------

def test_snapshot_write_primitive_is_tmp_then_atomic_replace(tmp_path, monkeypatch):
    import moneta.durability as _dur

    seen = {}
    real_replace = _dur.os.replace

    def spy_replace(src, dst, *a, **k):
        seen["src"] = str(src)
        seen["dst"] = str(dst)
        return real_replace(src, dst, *a, **k)

    monkeypatch.setattr(_dur.os, "replace", spy_replace)
    store = MonetaBackedStore.from_storage_dir(tmp_path)
    store.add(_mem("mem_A", "x"))
    store.close()

    assert seen.get("src", "").endswith(".tmp"), seen
    assert seen.get("dst", "").endswith("snapshot.json"), seen
