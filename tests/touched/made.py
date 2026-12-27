"""Records as BUILD.md says the recorder writes them, made by hand for the reader's tests."""
from datetime import datetime, timezone

from synapse.touched import capture, ledger, record

RUN = capture.RUN
NOW = datetime(2026, 12, 27, 18, 0, tzinfo=timezone.utc)
WHEN = "2026-12-27T14:20:00Z"


def _state(parm, hou):
    return record.typed(parm, hou)


def changed(scene, node, values, *, when=WHEN, by="local", run=RUN, tool="set_parm", put=True, log=True):
    """SYNAPSE sets these settings: the artist's own hands are ``scene.building()``. ``put=False``: the node never
    got the record (undone, or the write failed). ``log=False``: the log never heard of it."""
    hou = scene.hou
    with scene.building():
        here = record.stamp(hou, when)["id"]
        parms = {name: node.parm(name) for name in values}
        before = {name: _state(p, hou) for name, p in parms.items()}
        for name, value in values.items():
            parms[name].set(value)
        states = {name: {"old": before[name], "new": _state(p, hou)} for name, p in parms.items()}
        change = {"id": record.new_id(), "scene": here, "when": when, "tool": tool, "by": by, "made": False,
                  "set": {name: [record.shown(s["old"]), record.shown(s["new"])] for name, s in states.items()}}
        _keep(here, node, change, states, run, put, log)
    return change


def made(scene, node, names, *, when=WHEN, by="local", run=RUN):
    """SYNAPSE made this node; ``names`` are the settings that weren't at their default then."""
    hou = scene.hou
    with scene.building():
        here = record.stamp(hou, when)["id"]
        states = {name: {"old": None, "new": _state(node.parm(name), hou)} for name in names}
        change = {"id": record.new_id(), "scene": here, "when": when, "tool": "create_node", "by": by, "made": True,
                  "set": {name: [None, record.shown(s["new"])] for name, s in states.items()}}
        _keep(here, node, change, states, run, True, True)
    return change


def _keep(here, node, change, states, run, put, log):
    if log:
        ledger.write(here, "change", id=change["id"], record=record.digest(change), when=change["when"], path=node.path(),
                     session=node.sessionId(), run=run, states=states, request="r", words="do it", model="m")
    if put:
        record.add(node, change)


def saved(scene, path=None, synapse=True):
    """The scene is saved. ``synapse=False``: by a Houdini that SYNAPSE doesn't run in."""
    events = list(scene.hip_events)
    if not synapse:
        scene.hip_events.clear()
    with scene.building():
        scene.hou.hipFile.save(str(path) if path else None)
    scene.hip_events[:] = events


def opened(scene, path=None, early=True):
    """Houdini starts again and opens the file. ``early=False``: SYNAPSE starts after that."""
    scene.hip_events.clear()
    capture.RUN, capture._trusted, capture._watching = record.new_id(), (), False
    if path:
        scene.hip_path = str(path)
    if early:
        capture.watch(scene.hou)
    for key in scene._session_ids:
        scene._session_ids[key] += 5000
    if early:
        scene.hou.hipFile._tell(scene.hou.hipFileEventType.AfterLoad)
    else:
        capture.watch(scene.hou)


def step(scene, when=WHEN, paths=()):
    """SYNAPSE ran something and didn't itemise what it changed."""
    with scene.building():
        here = record.stamp(scene.hou, when)["id"]
    ledger.write(here, "step", tool="execute_python", paths=list(paths), when=when, request="r")
