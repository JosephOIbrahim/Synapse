"""What the panel does with SYNAPSE's records and its own work: take changes back, strip the records, note them in
the USD, or keep new work on a layer of its own.

The first two are asked first, with the list of what would change. The list that was shown is the list that is done.
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Tuple

from synapse.prompts.records import HISTORY, LAYER, LAYER_OFF, LAYER_ON, NO_HISTORY, STRIP, TAKE_BACK

_log = logging.getLogger(__name__)
_MOST = 12                      # rows shown; the rest are counted
#: What "undo that" calls each of these.
NAMES = {TAKE_BACK: "take back SYNAPSE's changes", "take_back_mine": "put a setting back to before SYNAPSE", STRIP: "strip SYNAPSE's records", HISTORY: "keep the history in the USD",
         NO_HISTORY: "no history in the USD", LAYER: "SYNAPSE's work on its own layer", LAYER_ON: "SYNAPSE's layer on",
         LAYER_OFF: "SYNAPSE's layer off"}
_SPAN = {"request": " in its last request", "today": " today", "all": "", "opened": " since this scene was opened"}
MINE = "take_back_mine"
_MOST = 12                          # conflicts in one list


def plan(q: Any, hou: Any) -> Tuple[str, Dict[str, Any], str]:
    """``(what the question says, the values to keep with it, why there is nothing to ask)``."""
    if hou is None:
        return "", {}, "There is no open scene to look at."
    return {STRIP: _plan_strip, HISTORY: _plan_history, LAYER: _plan_layer, TAKE_BACK: _plan_back}[q.action](dict(q.values), hou)


def do(action: str, values: Dict[str, Any], hou: Any) -> str:
    if hou is None:
        return "There is no open scene to look at."
    return {STRIP: _strip, TAKE_BACK: _take_back, HISTORY: _keep_history, NO_HISTORY: _stop_history, LAYER: _start_layer,
            LAYER_ON: _layer_on, LAYER_OFF: _layer_off}[action](values, hou)


# -- take back ------------------------------------------------------------------------------------

def _plan_back(values, hou):
    from synapse.touched import back
    node = None
    if values.get("node"):
        node = hou.node(values["node"])
        if node is None:
            return "", {}, "There is no node at %s now." % values["node"]
    got = back.plan(hou, node, values.get("window") or back.ALL)
    where = (" on %s" % node.path() if node is not None else "") + _SPAN[got.window]
    opened = got.window == back.OPENED
    if not got.any and got.mine:
        return "", {"mine": got.mine}, "\n\n".join(p for p in (_stays(got.left), _only_settings(got)) if p)
    if not got.any:
        said = "There is nothing SYNAPSE set%s that can be taken back." % where
        return "", {}, "\n\n".join(p for p in (said, _stays(got.left), _only_settings(got) if opened else _steps(got.steps)) if p)
    text = ["Take back %s%s? It is one undo step." % (_taken(got, _made(got.rest, hou)), where),
            _nodes(got.rest, hou), _along(got.rest), _wires(got.rest, hou),
            _rows(["- %s: %s goes from %s back to %s" % (i.path, i.label, _value(i.now), _value(i.then)) for i in got.items]),
            got.rest.nodes and "I found nothing of yours that uses %s, but I can't see every kind of use." % (
                "that node" if len(got.rest.nodes) == 1 else "those nodes"),
            got.mine and "%s changed after SYNAPSE%s. %s, and I'll ask about %s after this." % (
                _count(len(got.mine), "more setting") + (" was" if len(got.mine) == 1 else " were"), "" if all(i.sure for i in got.mine) else ", or its log can't tell", *(("It stays", "it") if len(got.mine) == 1 else ("They stay", "them"))),
            _stays(got.left), _only_settings(got) if opened else _steps(got.steps)]
    return "\n\n".join(p for p in text if p), {**values, "plan": got}, ""


def _only_settings(got) -> str:
    """What this way can't touch is said every time, also when nothing of it is known."""
    rest = got.rest
    return " ".join(p for p in (
        "Nodes SYNAPSE deleted stay deleted%s, and settings that scripts changed stay%s." % (
            " (%d of them)" % rest.deleted if rest.deleted else "", " (%s without a list)" % _count(got.steps, "step") if got.steps else ""),
        rest.missed and "For %s I can't tell which nodes, wires and flags %s changed. Those stay too." % (
            _count(rest.missed, "edit"), "it" if rest.missed == 1 else "they")) if p)


def _taken(got, made) -> str:
    """ "3 settings SYNAPSE set, 2 wires or flags it changed, and delete 2 nodes it made" """
    flips = [b for b in got.rest.backs if _seen(b)]
    parts = [got.items and "%s SYNAPSE set" % _count(len(got.items), "setting"),
             flips and "what SYNAPSE did to the wires and flags of %s" % _count(len({b.path for b in flips}), "node")]
    parts = [p for p in parts if p]
    nodes = got.rest.nodes and "%s SYNAPSE made" % _count(made, "node")
    return " and ".join(parts) + (", and delete %s" % nodes if parts and nodes else nodes or "")


def _seen(back) -> bool:
    """A change of its own, not one that comes with a node that goes."""
    return not back.by_itself and not (back.kind in ("shows", "renders") and back.then is None)


_INSIDE = 30


def _within(hou, id_) -> list:
    """The nodes inside one that goes, which go with it. Not what is inside an asset."""
    node = hou.nodeBySessionId(id_)
    return list(node.allSubChildren(True, False)) if node is not None else []


def _made(rest, hou) -> int:
    """How many nodes go, with those inside. Counted before they do."""
    return sum(1 + len(_within(hou, id_)) for _, id_ in rest.nodes)


def _nodes(rest, hou) -> str:
    """Each one: a node is never deleted without its name in the question."""
    from synapse.touched.read import safe
    rows = []
    for path, id_ in rest.nodes:
        names = [safe(node.path()[len(path) + 1:], 200) for node in _within(hou, id_)]
        names = names[:_INSIDE] + (["%d more" % (len(names) - _INSIDE)] if len(names) > _INSIDE else [])
        rows.append("- %s, which SYNAPSE made, is deleted%s" % (safe(path, 200), names and ", with what is in it: %s" % ", ".join(names) or ""))
    return "\n".join(rows)


def _along(rest) -> str:
    """The artist's own, which a node that goes takes along."""
    from synapse.touched import wiring
    from synapse.touched.read import safe
    moved, data = ([safe(path, 200) for path, kind in rest.along if kind == what] for what in (wiring.MOVED, wiring.DATA))

    def names(paths):
        return ", ".join(paths[:_INSIDE]) + (" and %d more" % (len(paths) - _INSIDE) if len(paths) > _INSIDE else "")
    parts = [moved and "you moved %s" % names(moved), data and "you changed the node shape or other data on %s" % names(data)]
    return " ".join(p for p in ("**What you did to %s goes too:** %s." % (
        "it" if len({path for path, _ in rest.along}) == 1 else "them", ", and ".join(p for p in parts if p)),) if rest.along)


def _wires(rest, hou) -> str:
    from synapse.touched import wiring
    from synapse.touched.read import safe

    def name(wire):
        if wire is None:
            return "nothing"
        (what, which), output = wire
        if what == "inside":
            return "input %d of its network" % (which + 1)
        node = hou.nodeBySessionId(which) if what == "node" else None
        text = "the dot %s" % safe(which.rsplit("/", 1)[-1]) if what == "dot" else safe(node.name()) if node is not None else "a node that is gone"
        return text + (" (output %d)" % (output + 1) if output else "")

    def row(b):
        if b.kind == "wires":
            now, then = ({w[0]: w[1:] for w in wires} for wires in (b.now, b.then))
            return ": " + ", ".join("input %d goes from %s back to %s" % (i + 1, name(now.get(i)), name(then.get(i)))
                                    for i in sorted(now.keys() | then.keys()) if now.get(i) != then.get(i))
        if b.kind in wiring.FLAGS:
            return " %s %s again" % (b.kind, name((("node", b.then), 0)))
        return (" is bypassed again" if b.then else " is no longer bypassed") if b.kind == "bypass" else " is shown again" if b.then else " is hidden again"
    return _rows(["- %s%s" % (safe(b.path, 200), row(b)) for b in rest.backs if _seen(b)])


def conflicts(items, line: str = "", after_yes: bool = True):
    """The question about settings that were changed after SYNAPSE set them. None goes back without its own yes.
    ``after_yes``: the line before was a yes, and a second one sent by mistake mustn't answer this: it takes a number."""
    from synapse.prompts.conversation import Question
    items, rest = tuple(items)[:_MOST], tuple(items)[_MOST:]
    rows = tuple({"name": i.path.rsplit("/", 1)[-1], "node": i.path, "key": i.label.lower(), "item": i} for i in items)
    one = len(rows) == 1 and not after_yes
    return Question(MINE, {"rows": rows, "rest": rest, "row": 0 if one else None}, None if one else "row",
                    () if one else tuple("%s · %s" % (r["node"], r["item"].label) for r in rows), line=line)


def question(q) -> str:
    """The question about ``conflicts`` in words, or "" for another one."""
    if q.action != MINE:
        return ""
    rows = [r["item"] for r in q.values["rows"]]
    if not q.asks:
        i = rows[q.values["row"]]
        return ("**%s on %s: from %s back to %s?**\n\n%s Type yes to put that back, or no to keep %s." % (
            i.label, i.path, _value(i.now), _value(i.then),
            "It was changed after SYNAPSE had set %s. Before SYNAPSE it was %s." % (_value(i.ours), _value(i.then)) if i.sure else
            "Before SYNAPSE it was %s, as far as its log shows. I can't tell whether it was changed after SYNAPSE." % _value(i.then), _value(i.now)))
    more = len(q.values["rest"])
    doubt = "" if all(i.sure for i in (*rows, *q.values["rest"])) else ", or its log can't tell"
    return ("**%s changed after SYNAPSE set %s%s. %s as %s.**\n\n%s\n\nTo put one back to the value before SYNAPSE, "
            "type its number. To keep %s, type no." % (
                *((_count(1, "setting") + " was", "it", doubt, "It stays", "it is") if len(rows) + more == 1 else
                  (_count(len(rows) + more, "setting") + " were", "them", doubt, "They stay", "they are")), "\n".join(
                    "%d. %s · %s: now %s, %sbefore that %s" % (n, i.path, i.label, _value(i.now),
                                                                "SYNAPSE set %s, " % _value(i.ours) if i.ours and i.sure else "", _value(i.then))
                    for n, i in enumerate(rows, 1)) + ("\n\nAnd %d more, which I ask about once one of these is done." % more if more else ""),
                "it" if len(rows) + more == 1 else "them all"))


def put_mine_back(values, hou) -> str:
    """One setting of ``conflicts``, after its yes."""
    from synapse.core.errors import SynapseUserError
    from synapse.touched import back
    item = values["rows"][values["row"]]["item"]
    try:
        done, left = back.do(back.Plan(back.OPENED, items=[item]), hou)
    except SynapseUserError as exc:
        return str(exc)
    return "%s on %s is %s again. It was %s. That is one undo step." % (item.label, item.path, _value(item.then), _value(item.now)) if done \
        else _stays(left, "Not taken back:")


def _take_back(values, hou) -> str:
    from synapse.core.errors import SynapseUserError
    from synapse.touched import back
    made = _made(values["plan"].rest, hou)
    try:
        done, left = back.do(values["plan"], hou)
    except SynapseUserError as exc:
        return str(exc)
    got = back.Plan(back.OPENED, items=done, rest=values["plan"].rest)
    said = ("Took back %s, as one undo step." % _taken(got, made).replace(", and delete", ", and deleted")) if done or got.any else "Nothing was taken back."
    went = "What you did to those nodes went with them." if got.rest.along and got.rest.nodes else ""
    return "\n\n".join(p for p in (said, went, _stays(left, "Not taken back:")) if p)


def _value(state) -> str:
    from synapse.touched import record
    from synapse.touched.read import safe
    if state.get("code"):
        return "the expression %s" % safe(state["code"][0])
    raw = state.get("raw")
    return "%.7g" % raw if isinstance(raw, float) else safe(raw) if raw not in ("", None) else "empty"


def _steps(steps: int) -> str:
    return ("SYNAPSE also ran %s it kept no list for, such as scripts. What those changed stays." % _count(steps, "step")
            if steps else "")


# -- strip ----------------------------------------------------------------------------------------

def _plan_strip(values, hou):
    from synapse.server.deep_hands import is_shut
    from synapse.touched.read import safe
    from synapse.touched import record, request_code, request_notes, usd_history
    if values.get("edited"):
        return _plan_edited(values)
    root, notes, (reasons, unread) = hou.node("/"), request_notes.find(hou), request_code.find(hou)
    notes.left.extend(unread)
    marked = [node for node in root.allSubChildren(True, True) if node.userData(record.KEY) is not None]
    held = sum(not is_shut(node) for node in marked)
    shut = len(marked) - held
    history = usd_history.nodes(hou)
    stamped = held or history or root.userData(record.SCENE_KEY) is not None
    locked = "%s inside locked assets %s, and I can't reach %s there." % (
        _count(shut, "record"), *(("stays", "it") if shut == 1 else ("stay", "them"))) if shut else ""
    if not stamped and not notes.ours and not reasons:
        if notes.edited:
            return _plan_edited({**values, "edited": notes.edited, "left": notes.left})
        return "", {}, "\n\n".join(p for p in (locked or "SYNAPSE has no records of its changes in this scene.", _decided(hou), _stays(notes.left, "Check these:")) if p)
    text = ["Remove SYNAPSE's records from this scene? %s%s, and it is one undo step." % (
                "%s %s them. " % (_count(held, "node"), "holds" if held == 1 else "hold") if held
                else "Only the scene itself holds one. " if stamped else "",
                "Only the text of the setups named below changes" if reasons else "No setting changes")]
    if history:
        text.append("The node that writes the history into the USD goes too. USD files written before keep their notes:\n%s"
                    % _rows(["- %s" % n.path() for n in history]))
    if notes.ours:
        text.append("These sticky notes of SYNAPSE's hold words of a request. The words go, the note stays:\n%s"
                    % _rows([_note(n) for n in notes.ours]))
    if reasons:
        text.append("These shot setups hold a reason in their code, often the words of a request, and write it into the USD. It becomes "
                    "SYNAPSE's own text. The stage cooks again, and USD files written before keep the words:\n%s" % _rows(
                        ["- %s: \u201c%s\u201d" % (safe(r.path, 200), safe(r.words, 400)) for r in reasons]))
    if notes.edited:
        text.append("%s SYNAPSE's words and somebody's edits. %s now, and I'll ask about %s after this." % (
            _count(len(notes.edited), "more sticky note") + (" holds" if len(notes.edited) == 1 else " hold"),
            *(("It stays as it is", "it") if len(notes.edited) == 1 else ("They stay as they are", "them"))))
    text += [locked, _decided(hou), _stays(notes.left, "Check these:")]
    if stamped:
        text.append("After that, \u201cWho touched this?\u201d and \u201cTake back\u201d no longer know what SYNAPSE set here. "
                    "Copies of the file saved before keep their records, and so does the private log on this computer.")
    else:
        text.append("Copies of the file saved before keep the words.")
    return "\n\n".join(p for p in text if p), values, ""


def _decided(hou) -> str:
    """The notes that saved decisions left on their nodes. They hold a node path, and stripping leaves them."""
    from synapse.server import decided_nodes
    marked = len(decided_nodes.marked(hou))
    return "%s a note for a saved decision, with the node's path at that time. This doesn't remove %s." % (
        _count(marked, "node") + (" holds" if marked == 1 else " hold"), "it" if marked == 1 else "them") if marked else ""


def _plan_edited(values):
    notes = values["edited"]
    return "\n\n".join(p for p in (
        "Also take the words of a request out of %s that %s changed after SYNAPSE wrote %s, or that I can't tell who wrote? "
        "It is one undo step." % (_count(len(notes), "sticky note"), *(("was", "it") if len(notes) == 1 else ("were", "them"))),
        _rows([_note(n) for n in notes]), _stays(values.get("left"), "Check these:")) if p), values, ""


def _note(note) -> str:
    from synapse.touched.read import safe
    if not note.text:
        return "- %s: the note is gone, its network still keeps the words" % safe(note.path, 200)
    return "- %s: \u201c%s\u201d becomes %s" % (
        safe(note.path, 200), safe(note.text, 400), "\u201c%s\u201d" % safe(note.then, 400) if note.then.strip() else "empty")


def _strip(values, hou) -> str:
    from synapse.touched import request_notes, strip
    if values.get("edited"):
        done, left = request_notes.cut(hou, values["edited"])
        said = "Took the words out of %s, as one undo step. Save the scene to keep it that way." % _count(
            len(done), "sticky note") if done else "No sticky note was changed."
        return "\n\n".join(p for p in (said, _stays(left)) if p)
    got = strip.strip(hou)
    said = "Removed SYNAPSE's records from %s, as one undo step. Save the scene to keep it that way." % _count(
        len(got["cleared"]), "place") if got["cleared"] else "No records were removed."
    return "\n\n".join(p for p in (said, _stays(got["left"], "Check these:")) if p)


def edited(values: Dict[str, Any], hou: Any) -> Dict[str, Any]:
    """What to ask next once a strip is done: the notes that need a yes of their own. Read before the strip,
    which also clears the copies that tell SYNAPSE's words from the artist's."""
    from synapse.touched import request_notes
    if values.get("edited"):
        return {}
    notes = request_notes.find(hou).edited
    return {"edited": notes} if notes else {}


# -- the history in the USD, and SYNAPSE's own layer -------------------------------------------------

def _plan_history(values, hou):
    from synapse.core.errors import SynapseUserError
    from synapse.touched import usd_history
    try:
        after = usd_history.spot(hou)
    except SynapseUserError as exc:
        return "", {}, str(exc)
    if after.userData(usd_history.KEY) is not None:
        return "", {}, "%s is already there, after everything it can note." % after.path()
    return ("Keep the history of SYNAPSE's changes in the USD files of this scene? It leaves with every file you write from here.\n\n"
            "For each USD setting that still holds what SYNAPSE set, the file notes the number before and after, the day, and "
            "\u201clocal model\u201d or \u201ccloud model\u201d. No words of a request, no names of people or computers, no paths. "
            "It is a note, not proof: anybody can edit a USD file.\n\nThis adds one node, SYNAPSE_HISTORY, after %s, and covers the "
            "lights, cameras and other prims set above it." % after.path()), {**values, "after": after.path()}, ""


def _keep_history(values, hou) -> str:
    from synapse.touched import usd_history
    return _tried(lambda: "%s writes the history into the USD now. It is one undo step. Nodes you add after it aren't covered: "
                          "send /usd-history again to move it to the end.%s" % (
                              usd_history.keep(hou, values["after"]).path(), _unchecked(hou)), hou)


def _unchecked(hou) -> str:
    from synapse.touched import inline
    return " Houdini is in Manual mode, so I haven't checked that it cooks." if inline.manual(hou) else ""


def _stop_history(values, hou) -> str:
    from synapse.touched import usd_history
    there = len(usd_history.nodes(hou))
    if not there:
        return "No history goes into the USD from this scene."
    left = usd_history.stop(hou)
    gone = there - len(usd_history.nodes(hou))
    said = "The history node is gone, as one undo step. USD files written before keep their notes." if gone else ""
    return "\n\n".join(p for p in (said, _stays(left, "Check these:")) if p)


def _plan_layer(values, hou):
    from synapse.core.errors import SynapseUserError
    from synapse.touched import layer
    try:
        after = layer.spot(hou)
    except SynapseUserError as exc:
        return "", {}, str(exc)
    return ("Keep what SYNAPSE adds to the stage from now on, such as lights, materials and render settings, on a USD layer of its "
            "own in this scene? You can then switch it off as one.\n\nThis adds two Configure Layer nodes and a Switch, SYNAPSE_LAYER, after %s. What SYNAPSE adds "
            "right after the switch goes in between. A USD export writes it as a file of its own, %s.\n\nWhat SYNAPSE sets on your own "
            "nodes isn't on that layer. /take-back is for those." % (after.path(), layer.FILE)), {**values, "after": after.path()}, ""


def _start_layer(values, hou) -> str:
    from synapse.touched import layer
    return _tried(lambda: "%s is there, as one undo step. /own-layer off leaves SYNAPSE's new work out of the picture, and "
                          "/own-layer on brings it back.%s" % (layer.start(hou, values["after"]).path(), _unchecked(hou)), hou)


def _layer_on(values, hou) -> str:
    from synapse.touched import layer
    return _tried(lambda: "SYNAPSE's work is in the picture again: %s." % ", ".join(s.path() for s in layer.flip(hou, True)), hou)


def _layer_off(values, hou) -> str:
    from synapse.touched import layer

    def off():
        ours, others = [], []
        switches = layer.flip(hou, False)
        for switch in switches:
            made, unknown = layer.inside(switch)
            ours += made
            others += unknown
        rest = layer.elsewhere(hou)
        return "\n\n".join(p for p in (
            "SYNAPSE's layer is off: %s %s out of the picture. The scene file remembers this, so a render from it leaves %s out too. "
            "/own-layer on brings %s back." % (_count(len(ours) + len(others), "node"), *(
                ("is", "it", "it") if len(ours) + len(others) == 1 else ("are", "them", "them"))),
            (ours or others) and _dark(switches, hou) and "No light is left in the scene now. Karma then lights it with a light of "
            "its own, so the picture can be brighter than with the layer on.",
            others and "Also off, with no record that SYNAPSE made %s:\n%s" % (
                "it" if len(others) == 1 else "them", _rows(["- %s" % path for path in others])),
            rest and "Still in the scene, with SYNAPSE's records on them:\n%s" % _rows(["- %s" % path for path in rest]),
            "I can't list what scripts changed.") if p)
    return _tried(off, hou)


def _dark(switches, hou) -> bool:
    from synapse.touched import layer
    try:
        return any(layer.dark(hou, switch) for switch in switches)
    except Exception:  # noqa: BLE001 -- the layer is off all the same
        _log.debug("the lights left could not be read", exc_info=True)
        return False


def _tried(work, hou) -> str:
    from synapse.core.errors import SynapseUserError
    failed = getattr(hou, "Error", SynapseUserError)
    try:
        return work()
    except SynapseUserError as exc:
        return str(exc)
    except failed as exc:
        return "Houdini refused it, so it isn't done: %s" % exc


def saved_as(scene, hou) -> str:
    """The layer's file is named after the scene, so Save As changes it. ``scene``: the file's path until now. At
    BeforeSave Houdini already gives the new one, so the caller keeps it from before."""
    from synapse.touched import layer
    try:
        was, now = (layer.files(hou, scene), layer.files(hou)) if scene and scene != hou.hipFile.path() else ([], [])
    except Exception:  # noqa: BLE001 -- a save must never fail over this
        _log.debug("SYNAPSE's layer file could not be read", exc_info=True)
        return ""
    if now == was:
        return ""
    return ("The scene has a new name, so a USD export now writes SYNAPSE's layer to %s. It was %s before. That file stays as it is, "
            "and a stage that loads it doesn't follow the new scene." % (", ".join(now), ", ".join(was)))


def from_worker(made, receipt: bool = False, before=None) -> str:
    """``after_turn``, for a caller that isn't on the main thread. Raises when Houdini is too busy to answer."""
    import hou

    from synapse.server.main_thread import run_on_main
    return run_on_main(lambda: after_turn(made, hou, receipt, before), record_stall=False, label="own_layer")


def after_turn(made, hou, receipt: bool = False, before=None) -> str:
    """New work goes on SYNAPSE's layer, when the artist asked for one. "" when there is nothing to say.
    ``receipt``: the scene was already read for one, so what moved after it is said. ``before``: the scene from before
    the turn (``scene_recipes.reader.NetSnapshot``), which shows the new nodes that no tool reported."""
    from synapse.scene_recipes.reader import scene_path
    from synapse.touched import layer
    if not layer.switches(hou):
        return ""

    def move():
        if layer.off(hou):
            return "SYNAPSE's layer is off in this scene, also for a render. /own-layer on brings it back."
        moved, out = layer.gather(hou, list(made))
        known = {row.ident for row in before.nodes.values()} if before is not None and before.complete \
            and before.scene == scene_path(hou) else None
        strange = layer.strangers(hou, list(made), known) if known is not None else []
        shown = hou.node(moved[0]).parent().displayNode() if moved and receipt else None
        return "\n\n".join(p for p in (
            shown is not None and "After that check, SYNAPSE put %s on its own layer, as one more undo step. The display flag is on "
            "%s now. On the layer:\n%s" % (_count(len(moved), "node"), shown.path(), _rows(["- %s" % path for path in moved])),
            out and "Not on SYNAPSE's layer, because %s not straight after its switch, another node names one by its path, or a node "
            "there works on what the one above changed:\n%s" % (
                "it is" if len(out) == 1 else "they are", _rows(["- %s" % path for path in out])),
            strange and "New since you sent this, and not on SYNAPSE's layer, because no tool reported making %s. /own-layer off "
            "leaves %s in the scene:\n%s" % (*(("it", "it") if len(strange) == 1 else ("them", "them")),
                                             _rows(["- %s" % path for path in strange]))) if p)
    return _tried(move, hou)


# -- words ----------------------------------------------------------------------------------------

def _count(n: int, thing: str) -> str:
    return "%d %s%s" % (n, thing, "" if n == 1 else "s")


def _rows(rows) -> str:
    more = len(rows) - _MOST
    return "\n".join([*rows[:_MOST], *(["- and %d more" % more] if more > 0 else [])])


def _stays(left, title: str = "These stay as they are:") -> str:
    return "%s\n%s" % (title, _rows(["- %s: %s" % row for row in left])) if left else ""
