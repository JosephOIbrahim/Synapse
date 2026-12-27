"""handlers_light_role.py -- ``synapse_light_by_role``.

One build from one line. The artist names the subject and states the rule;
SYNAPSE lights the subject by role in the LOP network:

  * SET LIGHTS light the stage and skip the subject,
  * HERO LIGHTS light only the subject,
  * a FILL dome lights everything, and one ``light_links`` node writes the
    link collections and is read back on the cooked stage,
  * a RENDER tail (Karma settings, OUTPUT) closes the chain.

Each role gets its own network box, top to bottom in the order a lighter
thinks in, and a sticky note in the FILL + LINKS box says what the links do.
The artist's own sentence is not written in the scene: it can name a client,
and the scene travels. The layout follows the house lighting standard: one
cascaded chain, one box per role,
names that carry role and purpose, light prims under Scopes at
/lights/set, /lights/hero and /lights/fill.

What the caller passes: the subject (a prim name or path) and the rule, in
the artist's words. No code, no node names, no light positions. The lights
are created at their defaults; dialling the look stays the lighter's job.

Take-back. Everything sits in one undo group. A build whose links do not read
back as the rule says (computed membership on the cooked stage, not just the
authored targets) is taken back out by hand before the error is raised, the
same way handlers_apex does, and nothing is stored. Only a build that read
back, and only when the artist's sentence says which lights skip or light only
a thing (prompts/light_rule.py), is recorded as a decision, with the rule as
its reason, so a later "why" gets that sentence back. A second call finds its own boxes and
changes nothing.

Symbol provenance: ``createNode``/``setInput``/``setPosition``/``position``/
``setDisplayFlag``/``inputs``/``parentNetworkBox``/``createNetworkBox``/
``networkBoxes``/``createStickyNote``/``stickyNotes``/``StickyNote.setText``/
``setSize``/``NetworkBox.addItem``/``setComment``/``setColor``/
``fitAroundContents``/``destroy``/``undos.group``/``LopNode.stage``/``cook``
are on the committed h22_symbol_table.json (22.0.400); ``light::2.0``
parameters ``primpath``, ``lighttype`` and ``parentprimtype`` were probed on
hython 22.0.400 (2026-12-05).
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple

try:
    import hou  # type: ignore

    HOU_AVAILABLE = True
except ImportError:  # pragma: no cover -- the no-hou test environment
    hou = None  # type: ignore[assignment]
    HOU_AVAILABLE = False

from ..core.errors import (HoudiniUnavailableError, NodeNotFoundError, SynapseError,
                           SynapseUserError)
from ..core.parm_code import parm_code
from ..core.layout_direction import current_direction
from ..prompts.light_rule import saved_already, stated
from .handler_helpers import undo_receipt

UNDO_LABEL = "SYNAPSE: light by role"
STICKY_NAME = "SYNAPSE_light_rule"
LINKS_NODE = "light_links"

# (node name, prim path) per role. Names carry role and purpose.
SET_LIGHTS: Tuple[Tuple[str, str], ...] = (
    ("set_window_key", "/lights/set/window_key"),
    ("set_muslin_bounce", "/lights/set/muslin_bounce"),
    ("set_shoulder_bounce", "/lights/set/shoulder_bounce"),
    ("set_backdrop_wash", "/lights/set/backdrop_wash"),
)
HERO_LIGHTS: Tuple[Tuple[str, str], ...] = (
    ("hero_window_key", "/lights/hero/window_key"),
    ("hero_muslin_bounce", "/lights/hero/muslin_bounce"),
    ("hero_shoulder_bounce", "/lights/hero/shoulder_bounce"),
)
FILL = ("fill_dome", "/lights/fill/dome")

# (box name, label, colour). The same five colours in every shot.
BOXES = (
    ("SCENE", "SCENE", (0.30, 0.30, 0.30)),
    ("SET_LIGHTS", "SET LIGHTS · stage", (0.26, 0.36, 0.46)),
    ("HERO_LIGHTS", "HERO LIGHTS · {subject}", (0.50, 0.38, 0.22)),
    ("FILL_AND_LINKS", "FILL + LINKS", (0.28, 0.42, 0.32)),
    ("RENDER", "RENDER · KARMA", (0.42, 0.28, 0.40)),
)

MAX_RULE = 240
_PRIM_PATH = re.compile(r"(/[A-Za-z_][A-Za-z0-9_]*)+")
_PRIM_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Prims the subject search never picks: the lights this tool makes and the
# render prims.
_NOT_A_SUBJECT = ("/lights", "/Render", "/HoudiniLayerInfo")
_ROW = 1.0       # vertical step between nodes in one box
_GAP = 1.4       # extra step between boxes
_COLUMN, _COLUMN_GAP = 3.5, 5.0   # the same two steps when the rig runs left to right


def validate(payload: Dict[str, Any]) -> Dict[str, Any]:
    """Check the caller's two fields. Transport schemas are not the authority."""
    allowed = {"subject", "rule", "parent", "node"}
    if not isinstance(payload, dict) or set(payload) - allowed:
        raise SynapseUserError("Pass only subject, rule, parent and node")
    subject = payload.get("subject")
    if not isinstance(subject, str) or not subject.strip():
        raise SynapseUserError("Name the subject to light, for example TEAPOT")
    subject = subject.strip()
    if not (_PRIM_NAME.fullmatch(subject) or _PRIM_PATH.fullmatch(subject)):
        raise SynapseUserError(
            "The subject must be a prim name (TEAPOT) or a prim path (/TEAPOT)")
    rule = payload.get("rule")
    if (not isinstance(rule, str) or not rule.strip() or len(rule) > MAX_RULE
            or any(ord(c) < 32 for c in rule)):
        raise SynapseUserError(
            f"Pass the rule as the artist's sentence, 1 to {MAX_RULE} characters")
    parent = payload.get("parent") or "/stage"
    if not isinstance(parent, str) or not _PRIM_PATH.fullmatch(parent):
        raise SynapseUserError("parent must be a LOP network path such as /stage")
    node = payload.get("node") or None  # "" reads as not given, like parent
    if node is not None and (not isinstance(node, str) or not node.startswith("/")):
        raise SynapseUserError("node must be an absolute node path")
    return {"subject": subject, "rule": rule.strip(), "parent": parent, "node": node}


def resolve_subject(subject: str, prim_paths: List[str]) -> str:
    """The subject's prim path from the stage's prim paths.

    A path must exist. A name matches a prim of that name (case-insensitive),
    shallowest first; two matches at the same depth are refused as ambiguous.
    """
    found = set(prim_paths)
    if subject.startswith("/"):
        if subject not in found:
            raise SynapseUserError(f"There is no prim at {subject} on the stage")
        return subject
    wanted = subject.lower()
    hits = [p for p in prim_paths
            if p.rsplit("/", 1)[-1].lower() == wanted
            and not any(p == x or p.startswith(x + "/") for x in _NOT_A_SUBJECT)]
    if not hits:
        raise SynapseUserError(
            f"No prim named {subject} is on the stage. Pass its prim path instead")
    depth = min(p.count("/") for p in hits)
    best = sorted(p for p in hits if p.count("/") == depth)
    if len(best) > 1:
        raise SynapseUserError(
            f"More than one prim is named {subject}: {', '.join(best[:4])}. Pass the path")
    return best[0]


def links_code(subject_path: str) -> str:
    """The light_links node's code. The subject is a prim path, carried as data
    (parm_code): Houdini expands the parm before Python runs it."""
    if not _PRIM_PATH.fullmatch(subject_path):
        raise SynapseUserError("The subject path holds characters a prim path cannot")
    set_paths = [p for _, p in SET_LIGHTS]
    hero_paths = [p for _, p in HERO_LIGHTS]
    return parm_code("\n".join([
        "from pxr import Sdf, UsdLux",
        "stage = hou.pwd().editableStage()",
        "SUBJECT = Sdf.Path(ARGS['subject'])",
        "for path in ARGS['set_lights']:",
        "    links = UsdLux.LightAPI(stage.GetPrimAtPath(path)).GetLightLinkCollectionAPI()",
        "    links.CreateIncludeRootAttr(True)",
        "    links.GetExcludesRel().SetTargets([SUBJECT])",
        "for path in ARGS['hero_lights']:",
        "    links = UsdLux.LightAPI(stage.GetPrimAtPath(path)).GetLightLinkCollectionAPI()",
        "    links.CreateIncludeRootAttr(False)",
        "    links.GetIncludesRel().SetTargets([SUBJECT])",
    ]), {"subject": subject_path, "set_lights": set_paths, "hero_lights": hero_paths},
        preamble="# Written by SYNAPSE (light by role). Set lights skip the subject;\n"
                 "# hero lights light only the subject; the fill dome lights everything.")


def check_links(stage, subject_path: str, witness: Optional[str]) -> List[str]:
    """What the cooked stage says, by computed membership. Empty list = the rule holds.

    ``witness`` is a prim outside the subject (a set piece); with none, only
    the subject side is checked.
    """
    from pxr import UsdLux  # type: ignore

    problems = []

    def included(light_path, prim_path):
        prim = stage.GetPrimAtPath(light_path)
        if not prim or not prim.IsValid():
            problems.append(f"{light_path} is not on the stage")
            return None
        query = UsdLux.LightAPI(prim).GetLightLinkCollectionAPI().ComputeMembershipQuery()
        return query.IsPathIncluded(prim_path)

    for _, path in SET_LIGHTS:
        if included(path, subject_path) is not False:
            problems.append(f"{path} still lights {subject_path}")
        if witness and included(path, witness) is False:
            problems.append(f"{path} does not light {witness}")
    for _, path in HERO_LIGHTS:
        if included(path, subject_path) is not True:
            problems.append(f"{path} does not light {subject_path}")
        if witness and included(path, witness) is not False:
            problems.append(f"{path} still lights {witness}")
    return problems


def decision_text(subject_name: str) -> str:
    return (f"Light {subject_name} by role: set lights skip {subject_name}, "
            f"hero lights light only {subject_name}")


#: Why a rig was built and no decision saved.
NO_RULE = ("No decision was saved: the artist did not say which lights skip or light only "
           "the subject, or took it back since. Don't say one was saved.")


def links_text(subject_name: str) -> str:
    return f"Set lights skip {subject_name}; hero lights light only {subject_name}"


def _scene_chain(start) -> List[Any]:
    """The attach node and the nodes above it in the same network, top first."""
    chain, node, parent = [], start, start.parent()
    while node is not None and node.parent() == parent and node not in chain:
        chain.append(node)
        inputs = [n for n in node.inputs() if n is not None]
        node = inputs[0] if inputs else None
    return list(reversed(chain))


def _take_back(native, items, start):
    """Destroy what a failed build made, newest first, and restore the display."""
    gone = (native.ObjectWasDeleted, native.OperationFailed)
    for item in items:
        if item is None:
            continue
        try:
            item.destroy()
        except gone:
            pass
    try:
        start.setDisplayFlag(True)
    except gone:
        pass


def build(native, settings: Dict[str, Any]) -> Dict[str, Any]:
    """Main thread only. Build, link, read back, box, sticky; take back on failure."""
    parent = native.node(settings["parent"])
    if parent is None:
        raise NodeNotFoundError(settings["parent"])
    if parent.childTypeCategory() != native.lopNodeTypeCategory():
        raise SynapseUserError(f"{parent.path()} is not a LOP network")
    existing_boxes = {b.name() for b in parent.networkBoxes()}
    if {name for name, _, _ in BOXES} & existing_boxes or parent.node(LINKS_NODE):
        names = {name for name, _, _ in BOXES}
        return {"status": "unchanged", "parent": parent.path(),
                "existing_boxes": [b.comment() for b in parent.networkBoxes()
                                   if b.name() in names],
                "message": ("This network already has a light-by-role rig; nothing "
                            "was changed and this request was not applied. "
                            "existing_boxes says what the rig there was built for.")}
    start = native.node(settings["node"]) if settings["node"] else parent.displayNode()
    if start is None:
        raise SynapseUserError(
            "Nothing to light: the network has no display node. Pass node")
    if start.parent() != parent:
        raise SynapseUserError("node must sit directly in the target network")
    taken = [n for n, _ in SET_LIGHTS + HERO_LIGHTS] + [FILL[0], LINKS_NODE,
                                                         "karma_settings", "OUTPUT"]
    clash = [n for n in taken if parent.node(n) is not None]
    if clash:
        raise SynapseUserError(
            f"Nodes named {', '.join(clash)} already exist here; nothing was changed")

    stage = start.stage()
    if stage is None:
        raise SynapseUserError(f"{start.path()} has no stage to read; display it first")
    prims = [str(p.GetPath()) for p in stage.Traverse()]
    subject_path = resolve_subject(settings["subject"], prims)
    # The rig writes its lights at fixed prim paths. Lights already at those
    # paths (an upstream or referenced rig) would be authored over.
    ours = [path for _, path in SET_LIGHTS + HERO_LIGHTS] + [FILL[1]]
    there = sorted(set(ours) & set(prims))
    if there:
        raise SynapseUserError(
            f"The stage already has prims at {', '.join(there)}; nothing was changed")
    subject_name = subject_path.rsplit("/", 1)[-1]
    # A set piece to check the set side against: any drawable prim outside
    # the subject. With none, only the subject side can be checked.
    from pxr import UsdGeom  # type: ignore
    witness = next((p for p in prims
                    if stage.GetPrimAtPath(p).IsA(UsdGeom.Gprim)
                    and not (p == subject_path or p.startswith(subject_path + "/"))
                    and not any(p.startswith(x + "/") for x in _NOT_A_SUBJECT)), None)

    scene_nodes = _scene_chain(start)
    created: List[Any] = []
    boxes: List[Any] = []
    sticky = None
    x, y = start.position()[0], start.position()[1]

    horizontal = current_direction() == "horizontal"

    def step(row, column):
        nonlocal x, y
        if horizontal:
            x += column
        else:
            y -= row

    def make(node, prev, parms=None):
        created.append(node)
        node.setInput(0, prev)
        step(_ROW, _COLUMN)
        node.setPosition(native.Vector2(x, y))
        for key, value in (parms or {}).items():
            node.parm(key).set(value)
        return node

    built = False
    try:
        with native.undos.group(UNDO_LABEL):
            tail = start
            roles = {"SCENE": scene_nodes, "SET_LIGHTS": [], "HERO_LIGHTS": [],
                     "FILL_AND_LINKS": [], "RENDER": []}
            step(_GAP - _ROW, _COLUMN_GAP - _COLUMN)
            for name, path in SET_LIGHTS:
                tail = make(parent.createNode("light::2.0", name), tail, {
                    "primpath": path, "lighttype": "UsdLuxRectLight",
                    "parentprimtype": "UsdGeomScope"})
                roles["SET_LIGHTS"].append(tail)
            step(_GAP - _ROW, _COLUMN_GAP - _COLUMN)
            for name, path in HERO_LIGHTS:
                tail = make(parent.createNode("light::2.0", name), tail, {
                    "primpath": path, "lighttype": "UsdLuxRectLight",
                    "parentprimtype": "UsdGeomScope"})
                roles["HERO_LIGHTS"].append(tail)
            step(_GAP - _ROW, _COLUMN_GAP - _COLUMN)
            tail = make(parent.createNode("domelight::3.0", FILL[0]), tail, {
                "primpath": FILL[1], "parentprimtype": "UsdGeomScope"})
            roles["FILL_AND_LINKS"].append(tail)
            tail = make(parent.createNode("pythonscript", LINKS_NODE), tail,
                        {"python": links_code(subject_path)})
            tail.setComment(links_text(subject_name))
            links_node = tail
            roles["FILL_AND_LINKS"].append(tail)
            step(_GAP - _ROW, _COLUMN_GAP - _COLUMN)
            tail = make(parent.createNode("karmarendersettings", "karma_settings"), tail)
            roles["RENDER"].append(tail)
            tail = make(parent.createNode("null", "OUTPUT"), tail)
            roles["RENDER"].append(tail)
            tail.setDisplayFlag(True)

            links_node.cook(force=True)
            errors = links_node.errors()
            if errors:
                raise SynapseUserError("The light links did not cook: " + "; ".join(errors))
            problems = check_links(links_node.stage(), subject_path, witness)
            if problems:
                raise SynapseUserError("The light links did not read back: " + "; ".join(problems[:4]))

            sticky = parent.createStickyNote(STICKY_NAME)
            sticky.setText(links_text(subject_name))
            sticky.setSize(native.Vector2(5.0, 1.4))
            lx, ly = links_node.position()
            # Beside the links node; under its box's row when that runs sideways.
            sticky.setPosition(native.Vector2(*((lx - _COLUMN, ly - 2.2) if horizontal
                                                else (lx + 2.5, ly - 0.4))))
            for box_name, label, colour in BOXES:
                members = roles[box_name]
                if not members or any(n.parentNetworkBox() is not None for n in members):
                    continue  # an artist box already holds the scene nodes: leave it
                box = parent.createNetworkBox(box_name)
                boxes.append(box)
                box.setComment(label.format(subject=subject_name))
                box.setColor(native.Color(colour))
                for node in members:
                    box.addItem(node)
                if box_name == "FILL_AND_LINKS":
                    box.addItem(sticky)
                box.fitAroundContents()
        built = True
    finally:
        if not built:
            # Take back by hand: under the panel bridge's outer group this
            # group has not reached the undo stack yet. The original error
            # keeps propagating; a take-back step that fails is skipped.
            _take_back(native, [sticky] + boxes + list(reversed(created)), start)

    return {
        "status": "built",
        "parent": parent.path(),
        "subject": subject_path,
        "boxes": [b.comment() for b in boxes],
        "set_lights": [n for n, _ in SET_LIGHTS],
        "hero_lights": [n for n, _ in HERO_LIGHTS],
        "fill": FILL[0],
        # Worded so a model reading the result does not take the set prim for
        # the link target: the links point at the subject; set_prim_tested is
        # only the other prim the read-back used to show the difference.
        "links": {
            "node": LINKS_NODE,
            "verified": True,
            "set_lights_skip": subject_path,
            "hero_lights_light_only": subject_path,
            "set_prim_tested": witness,
            "set_side_checked": witness is not None,
            "note": (("The links are correct and need no follow-up. "
                      "set_prim_tested is a set prim used to confirm that set "
                      "lights still light the set and hero lights do not.")
                     if witness is not None else
                     ("The links on the subject were read back and are correct. "
                      "No other drawable prim is on the stage, so nothing was "
                      "there to test the set side against.")),
        },
        "sticky": links_text(subject_name),
        "render_settings": "karma_settings",
        "display": f"{parent.path()}/OUTPUT",
        "nodes_created": len(created),
        **undo_receipt(UNDO_LABEL, rolls_back_on_failure=True),
    }


class LightRoleHandlerMixin:
    def _handle_light_by_role(self, payload: Dict) -> Dict:
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()
        settings = validate(payload)
        from .main_thread import run_on_main, _SLOW_TIMEOUT

        result = run_on_main(lambda: build(hou, settings), timeout=_SLOW_TIMEOUT,
                             label="light_by_role:build")
        if result.get("status") != "built":
            return result
        if not stated(settings["rule"]):
            result["decision"] = {"recorded": False, "reason": NO_RULE}
            return result
        # Store last, and only for a build that read back: Ctrl+Z does not
        # take a memory back, and a reason stored for a failed rig would let
        # recall answer for something that is not there.
        name = result["subject"].rsplit("/", 1)[-1]
        try:
            # The panel may have saved the artist's sentence before this call. That one record stays
            # the only one: with two, "forget that decision" would leave the other standing.
            standing = self._memory_on_main(  # type: ignore[attr-defined]
                lambda bridge: bridge.handle_decisions_standing({}))
            same = saved_already(settings["rule"], standing.get("decisions"), decision_text(name))
            if same is not None:
                result["decision"] = {"recorded": True, "already": True, "id": same["id"]}
                return result
            stored = self._handle_memory_decide({  # type: ignore[attr-defined]
                "decision": decision_text(name),
                "reasoning": settings["rule"],
                "scope": "scene",
                "find_targets": False,
            })
            result["decision"] = {"recorded": bool(stored.get("recorded")),
                                  "id": stored.get("id")}
        except (SynapseError, RuntimeError, OSError, ValueError, TypeError, KeyError) as exc:  # the build stands; say what did not
            result["decision"] = {"recorded": False,
                                  "error": f"The lights were built but the rule was not stored: {exc}"}
        return result
