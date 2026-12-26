"""Decisions on the memory library that artists really use. Run both, in this order:

    hython scripts/decision_store_probe.py write
    hython scripts/decision_store_probe.py read

The second run is a new process, as after closing Houdini. Uses the SYNAPSE that this hython has
installed, not the one beside this file, and says which. Clears the open scene. Its scenes and their
memory are in one new temp folder, which the second run removes. One JSON line per check, then a count."""
import json
import shutil
import sys
import tempfile
from pathlib import Path

import hou

from synapse.host import memory_lifecycle
from synapse.memory import store
from synapse.session import tracker

RESULTS = []
FOLDER = Path(tempfile.gettempdir()) / "synapse_decision_store_probe"


def check(name, expected, measure):
    try:
        measured = measure()
        row = {"check": name, "ok": measured == expected, "measured": measured}
        if not row["ok"]:
            row["expected"] = expected
    except Exception as exc:  # noqa: BLE001 -- the other checks still run
        row = {"check": name, "ok": False, "measured": "%s: %s" % (type(exc).__name__, exc)}
    RESULTS.append(row["ok"])
    print(json.dumps(row, sort_keys=True, default=str), flush=True)


def bridge():
    found = tracker.get_bridge()
    found.refresh_memory_owner()
    return found


def new():
    hou.hipFile.clear(suppress_save_prompt=True)
    hou.putenv("JOB", FOLDER.as_posix())


def save(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    hou.hipFile.save(file_name=path.as_posix())


def load(path):
    hou.hipFile.load(path.as_posix(), suppress_save_prompt=True, ignore_load_warnings=True)


def decide(words, **more):
    """As the panel does with a typed line."""
    said = bridge().handle_memory_decide({"decision": words, "source": "user", "scope": "scene", **more})
    if not said.get("recorded") or not said.get("on_disk"):
        raise RuntimeError(said)
    return said


def standing():
    return sorted(d["decision"] for d in bridge().handle_decisions_standing({})["decisions"])


def take_back(words):
    (found,) = [d for d in bridge().handle_decisions_standing({})["decisions"] if d["decision"] == words]
    return bridge().handle_decision_withdraw({"id": found["id"], "said": "forget that"}).get("recorded")


def held(node, value):
    """What stands against setting this light's exposure to ``value``."""
    parm = next(p.name() for p in hou.node(node).parms() if "exposure" in p.name() and "control" not in p.name())
    found = bridge().handle_decision_check({"edits": [{"op": "set_parm", "node": node, "parm": parm, "value": value}]})
    return found["error"] if "error" in found else len(found["conflicts"])


def the_library():
    """What serves the memory of the open scene. A plain store in its place is a failure here."""
    owner = memory_lifecycle.ensure_current_memory()
    health = store.backend_health(owner.store) or {}
    print(json.dumps({"synapse": str(Path(store.__file__).parent.parent), "memory": health}, sort_keys=True, default=str), flush=True)
    return [health.get("active_backend"), owner.store.duplicate_identities() if hasattr(owner.store, "duplicate_identities") else None]


KEY, NOTE, GONE, FILL = "the key stays at 5.5", "hero res is 4k, proxies 1k", "we always render on the cpu", "the fill stays at 2"
FIRST, COPY = FOLDER / "sh010" / "sh010_v001.hip", FOLDER / "sh020" / "sh020_v001.hip"
OTHER, HERE = FOLDER / "lib" / "other.hip", FOLDER / "sh030" / "sh030_v001.hip"


def light(name, exposure):
    node = hou.node("/stage").createNode("light", name)
    next(p for p in node.parms() if "exposure" in p.name() and "control" not in p.name()).set(exposure)


def write():
    if FOLDER.exists():
        shutil.rmtree(FOLDER)
    FOLDER.mkdir()
    new()
    light("key", 5.5)
    save(FIRST)
    check("the library serves the memory", ["moneta", []], the_library)
    check("a decision is saved with its guard", 1, lambda: len(decide(KEY)["guards"]))
    check("a note is saved", True, lambda: decide(NOTE)["recorded"])
    check("one is taken back", True, lambda: decide(GONE)["recorded"] and take_back(GONE))
    check("the others stand", sorted([KEY, NOTE]), standing)
    check("another value is held, the same one isn't", [1, 0], lambda: [held("/stage/key", 3.0), held("/stage/key", 5.5)])
    save(FIRST)

    def copied():
        COPY.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIRST, COPY)
        load(COPY)
        came = bridge().handle_decisions_came_along({})
        again = bridge().handle_decisions_came_along({})
        return [sorted(d["decision"] for d in came["decisions"]), again["decisions"], standing()]
    check("a copy for another shot names them once", [sorted([KEY, NOTE]), [], sorted([KEY, NOTE])], copied)
    check("taken back in the copy", [True, [NOTE]], lambda: [take_back(KEY), standing()])
    save(COPY)

    def merged():
        new()
        light("fill", 2.0)
        save(OTHER)
        decide(FILL)
        save(OTHER)
        new()
        save(HERE)
        hou.hipFile.merge(OTHER.as_posix(), ignore_load_warnings=True)
        before = standing()
        offer = bridge().handle_decisions_merged_in({})
        bridge().handle_decisions_take_in({"records": offer["records"]})
        save(HERE)
        return [before, [d["decision"] for d in offer["decisions"]], standing()]
    check("a merged decision is offered, then taken in", [[], [FILL], [FILL]], merged)

    def untitled():
        new()
        decide(NOTE)
        save(FOLDER / "a.hip")
        kept = standing()
        new()
        save(FOLDER / "b.hip")
        return [kept, standing()]
    check("a first save keeps them, and another new scene gets none", [[NOTE], []], untitled)


def read():
    if not FOLDER.exists():
        sys.exit("Run it with write first.")
    load(FIRST)
    check("the library serves the memory", ["moneta", []], the_library)
    check("the first shot has both, whatever the copy did", sorted([KEY, NOTE]), standing)
    check("still held after a restart", [1, 0], lambda: [held("/stage/key", 3.0), held("/stage/key", 5.5)])
    for name, path, expected in (("the copy has one", COPY, [NOTE]), ("the scene merged into has it", HERE, [FILL]),
                                 ("the first save has it", FOLDER / "a.hip", [NOTE]), ("the other new scene has none", FOLDER / "b.hip", [])):
        check(name, expected, lambda path=path: (load(path), standing())[1])


def main(step):
    if hou.isUIAvailable():
        sys.exit("Run this with hython: it clears the open scene.")
    try:
        {"write": write, "read": read}[step]()
    finally:
        hou.hipFile.clear(suppress_save_prompt=True)
        store.reset_synapse_memory()
        if step == "read":
            shutil.rmtree(FOLDER, ignore_errors=True)
    print(json.dumps({"ok": sum(RESULTS), "of": len(RESULTS)}), flush=True)


if __name__ == "__main__":
    if sys.argv[1:] not in (["write"], ["read"]):
        sys.exit(__doc__)
    main(sys.argv[1])
