"""
Synapse Solaris Graph Builder Handler Mixin

Builds arbitrary DAG topologies in Solaris LOP networks — merge nodes,
sublayer stacks, parallel streams. Complements assemble_chain (linear only).
"""

import contextlib
from collections import defaultdict, deque
from typing import AbstractSet, Dict, List, Any, Optional, Tuple
import logging
import re

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

from ..core.aliases import resolve_param, resolve_param_with_default
from ..core.errors import NodeNotFoundError, HoudiniUnavailableError, SynapseUserError
from ..core.layout_direction import current_direction
from ..scene_recipes.appending import RENDER_ENDS as _RENDER_ENDS
from .solaris_graph_templates import expand_template, TEMPLATES
from .handler_helpers import (
    _compute_dag_positions, _free_origin,
    _apply_section_boxes,
)
from .solaris_graph_plan import resolve_plan, observed_inputs, observed_display
from . import ui_hands
# Rank table is the single source of truth for both wiring order (assemble) and
# the M10 section bands here -- imported, never duplicated. Sibling data import,
# no cycle (assemble -> handler_helpers, graph -> handler_helpers + assemble).
from .handlers_solaris_assemble import (
    _SOLARIS_NODE_ORDER, _UNRANKED_RANK, _next_free_input,
)

logger = logging.getLogger(__name__)


# ── Recognition (B5) ─────────────────────────────────────────────────────
# The live creation path performed ZERO node-type validation: every recognition
# authority SYNAPSE owns was unreachable from the code an artist actually hits
# (grep known_absent|lop_knowledge|node_type_exists over server/ was empty).
# A single bad type therefore surfaced as a bare hou.OperationFailed raised
# mid-build, rolling back every other node in the graph -- while the catalog
# already held the exact remediation for it.


def _absent_type_remediation(type_name: str) -> Optional[str]:
    """The catalog's fix-it string for a known-absent LOP type, if any.

    Never raises: a missing/corrupt catalog degrades to None and the caller
    still rejects the type, just without the extra guidance.
    """
    try:
        from ..core.lop_knowledge import load_lop_catalog
        catalog = load_lop_catalog(strict=False)
        if not isinstance(catalog, dict):
            return None
        content = catalog.get("content")
        if not isinstance(content, dict):
            return None
        entry = (content.get("known_absent") or {}).get(type_name)
        if isinstance(entry, dict):
            return entry.get("remediation")
    except Exception:  # noqa: BLE001 -- guidance is best-effort, never fatal
        return None
    return None


def _validate_node_types(parent_node, node_map: Dict[str, Dict]) -> List[str]:
    """Reject unknown node types BEFORE the undo group opens.

    Collects every bad type in one pass so the caller sees all of them at once
    rather than discovering them one failed build at a time -- the same posture
    GraphValidator's symbol phase already takes on the /mcp path.

    TYPEALIAS (12-06): a near-miss name ('lop_camera', 'light_dome') is
    rewritten in ``node_map`` to the real type when a fixed rewrite exists in
    this category. Returns one note per rewrite for the result's warnings.
    """
    try:
        category = parent_node.childTypeCategory()
    except Exception:  # noqa: BLE001 -- unknown container: skip, never false-reject
        return []

    from ..core.type_alias import no_such_type_hint, resolution_note, resolve

    def _exists(candidate: str) -> bool:
        return hou.nodeType(category, candidate) is not None

    notes: List[str] = []
    bad: List[str] = []
    catalog = None
    for spec in node_map.values():
        if spec.get("existing"):
            continue  # resolved live, not created -- no type to validate
        type_name = spec.get("type")
        if not type_name or not isinstance(type_name, str):
            continue
        try:
            exists = hou.nodeType(category, type_name) is not None
        except Exception:  # noqa: BLE001
            continue
        if exists:
            continue
        resolved = resolve(type_name, _exists, category=category)
        if resolved is not None:
            spec["type"] = resolved
            notes.append(resolution_note(type_name, resolved))
            continue
        remediation = (_absent_type_remediation(type_name)
                       or _wrong_network(parent_node, category, type_name)
                       or no_such_type_hint(type_name, category))
        if not remediation:
            # TYPEHINT (10/1): name the closest real types, so one failed
            # guess becomes one correct retry instead of a run of guesses.
            try:
                from ..core.type_suggest import live_catalog, suggest
                if catalog is None:
                    catalog = live_catalog(category)
                near = suggest(type_name, catalog)
                if near:
                    remediation = "closest real types: " + ", ".join(near)
            except Exception as exc:  # noqa: BLE001 -- guidance is best-effort
                logger.debug("build_graph: type hint unavailable: %s", exc)
        bad.append("'%s'%s" % (type_name,
                               (" -- " + remediation) if remediation else ""))

    if bad:
        raise SynapseUserError(
            "unknown %s node type(s): %s"
            % (category.name(), "; ".join(sorted(set(bad)))),
            # The panel worker may not call synapse_scout (fail-closed allowlist);
            # pointing there sent the 10/1 bench into denied calls.
            suggestion=("Nothing was created. Use one of the closest real types "
                        "exactly, or look up the artist's words with "
                        "synapse_knowledge_lookup, then re-run."),
        )
    return notes


def _wrong_network(parent_node, category, type_name: str) -> Optional[str]:
    """A shader or SOP type asked for in a LOP network: the sentence naming
    the container it belongs in (locked_hda.wrong_network_hint), or None."""
    try:
        from .locked_hda import wrong_network_hint
        cat_name = category.name()
        categories = hou.nodeTypeCategories()

        def _exists(name, candidate):
            cat = category if name == cat_name else categories.get(name)
            return cat is not None and hou.nodeType(cat, candidate) is not None

        return wrong_network_hint(type_name, cat_name, parent_node.path(), _exists)
    except Exception as exc:  # noqa: BLE001 -- guidance is best-effort
        logger.debug("build_graph: network hint unavailable: %s", exc)
        return None


def _miss_hint(node, parm_name: str, value) -> Dict[str, Any]:
    """Similar names (with labels), menu tokens, or the LOP a value names,
    for one parms_missed entry (server/parm_miss.py). Never raises."""
    try:
        from .parm_miss import miss_hint
        category = node.type().category()

        def _lop_exists(type_name):
            return hou.nodeType(category, type_name) is not None

        return miss_hint(node, parm_name, value, _lop_exists)
    except Exception as exc:  # noqa: BLE001 -- guidance is best-effort
        logger.debug("build_graph: miss hint unavailable: %s", exc)
        return {}


#: What a move and a turn are called in words, where the node calls them t and r.
_MOVE_AND_TURN = {"position": "t", "translate": "t", "translation": "t", "rotate": "r", "rotation": "r"}


def _set_parm(node, parm_name: str, value) -> Tuple[bool, bool]:
    """Set ``parm_name`` on ``node``, resolving USD punycode + tuples.

    Returns ``(landed, changed)``. ``landed`` is True if the value actually
    landed; ``changed`` is True only if the post-set value DIFFERED from the
    parm's prior value. Comparing the post-set eval to the prior eval (rather
    than the raw incoming value) is coercion-proof: an int written to a float
    parm reports changed only when it genuinely moved the parm. The literal
    name is tried first so an exact match always wins; only then the punycode
    encoding, then the tuple form. Anything still unset is the caller's to
    report -- never silently dropped (M4). ``changed`` only matters for a
    reused node -- it is what turns a full-reuse rebuild from 'unchanged' into
    'updated' when a parm value actually moved.
    """
    from ..core.vector_value import as_list, bracketed
    value = as_list(value)
    in_words = _MOVE_AND_TURN.get(parm_name.lower()) if len(
        value if isinstance(value, (list, tuple)) else bracketed(value) or ()) == 3 else None
    for candidate in (parm_name, _punycode_encoded(parm_name), in_words):
        if not candidate:
            continue
        p = node.parm(candidate)
        if p is not None:
            try:
                prior = p.eval()
                p.set(value)
                return True, (p.eval() != prior)
            except Exception:  # noqa: BLE001 -- wrong type/shape: report it
                return False, False
        tup = node.parmTuple(candidate)
        if tup is not None:
            try:
                prior = tuple(tup.eval())
                tup.set(bracketed(value) or value)
                return True, (tuple(tup.eval()) != prior)
            except Exception:  # noqa: BLE001
                return False, False
    return False, False


def _punycode_encoded(alias: str) -> Optional[str]:
    """The punycode-encoded LOP parm name for a friendly USD alias, or None."""
    try:
        from ..core.usd_punycode import encoded
        return encoded(alias)
    except Exception:  # noqa: BLE001 -- resolution is best-effort
        return None


def _ensure_node(parent_node, node_type: str, node_name: str) -> Tuple[Any, bool]:
    """Create ``node_name`` under ``parent_node``, or reuse it if it already
    matches. Returns ``(node, created)``.

    B4: this was a raw ``createNode``. Houdini auto-uniquifies a colliding name,
    so running an identical build twice produced a SECOND complete network drawn
    on top of the first (OUTPUT -> OUTPUT1) and moved the display flag to it,
    reporting status='created' with no warnings. Build -> look -> rebuild is the
    core artist loop, which made the tool unsafe to point at a populated shot.

    Reuse requires the TYPE to match as well as the name -- guards.ensure_node
    matches on name alone, which would silently hand back a `null` when a
    `merge` was asked for. A name collision across types is a real conflict and
    is raised rather than papered over.
    """
    existing = parent_node.node(node_name)
    if existing is None:
        try:
            return parent_node.createNode(node_type, node_name), True
        except Exception as exc:
            from . import locked_hda
            if locked_hda.is_locked_asset_error(exc):
                raise locked_hda.enrich_locked_error(parent_node, exc) from exc
            raise

    existing_base = existing.type().name().split("::")[0]
    wanted_base = node_type.split("::")[0]
    if existing_base == wanted_base:
        return existing, False

    raise SynapseUserError(
        "'%s' already exists at %s as a '%s', but the graph asks for a '%s'"
        % (node_name, existing.path(), existing_base, wanted_base),
        suggestion=("Rename the node in the graph, or delete the existing one "
                    "first. Nothing was created."),
    )


def _resolve_existing_node(parent_node, spec: Dict) -> Any:
    """Resolve a node marked ``existing: true`` to the live node it names.

    An existing spec references a node the artist already built -- build_graph
    wires INTO it (e.g. append an asset to a merge) but never creates, moves,
    stamps, or sections it. Resolution is by ``path`` (absolute, or relative to
    ``parent_node``) or by ``name`` (a child of ``parent_node``). Absence is a
    hard, clear failure -- wiring a graph against a node that is not there is
    never what the artist meant.
    """
    path = spec.get("path")
    name = spec.get("name")
    node = None
    if path:
        node = (hou.node(path) if str(path).startswith("/")
                else parent_node.node(path))
    elif name:
        node = parent_node.node(name)
    if node is None:
        ref = path or name or spec.get("id")
        raise SynapseUserError(
            "existing node '%s' was not found under %s"
            % (ref, parent_node.path()),
            suggestion=("Mark a node 'existing' only if it is already in the "
                        "network. Check the name/path, or replace 'existing' "
                        "with a 'type' to create it. Nothing was changed."),
        )
    return node


def _look_up_live(parent_path, refs, scope=None) -> Dict[str, bool]:
    """Whether ``existing: true`` would resolve each of ``refs`` under the
    parent. Read-only, on the main thread. A reference is left out when the
    answer is unknown: no parent, a locked parent this call may not use, or a
    node in another network (resolve_plan refuses those). Never raises: it
    only words a refusal, and must not replace it."""
    if not refs:
        return {}
    from . import locked_hda
    from .main_thread import run_on_main

    def _on_main():
        parent = hou.node(parent_path)
        if parent is None:
            return {}
        parent = locked_hda.plan_parent(parent, scope=scope).node
        found = {}
        for ref in refs:
            node = hou.node(ref) if ref.startswith("/") else parent.node(ref)
            if node is None:
                found[ref] = False
            elif node.parent() == parent:
                found[ref] = True
        return found

    try:
        return run_on_main(_on_main, record_stall=False,
                           label="solaris_graph:look_up_live")
    except Exception as exc:  # noqa: BLE001 -- unchecked: the refusal claims nothing
        logger.debug("build_graph: live nodes not checked: %s", exc)
        return {}




def _render_end(parent, shown):
    """(the node before, then the render nodes that end the chain on display, last first), or None.
    A null at the very end is passed only when a render node is above it."""
    end, node, seen = None, shown, []
    while node is not None and node.parent() == parent and node.path() not in seen:
        seen.append(node.path())
        kind = node.type().name().split("::")[0]
        inputs = observed_inputs(node)
        if kind not in _RENDER_ENDS and (kind != "null" or end is not None) or set(inputs) != {0}:
            break
        above = hou.node(inputs[0][0])
        if above is None or above.parent() != parent or inputs[0][1] != 0:
            break
        if kind in _RENDER_ENDS:
            end = (above.path(), *seen)
        node = above
    return end


def _look_around(parent_path, targets, types, scope=None) -> Dict[str, Any]:
    """What ``graph_reading.place`` asks about a /stage network. Read-only, on the main thread.
    {} when it can't be read, and the graph is then built or refused as it was sent."""
    from . import locked_hda
    from ..core.type_alias import resolve
    from .main_thread import run_on_main

    def _on_main():
        parent = hou.node(parent_path)
        if parent is None:
            return {}
        parent = locked_hda.plan_parent(parent, scope=scope).node
        if parent.childTypeCategory().name() != "Lop":
            return {}
        held = {}
        for path in targets:
            node = hou.node(path)
            if node is not None and node.parent() == parent and (
                    node.type().maxNumInputs() == 1 or node.type().name().split("::")[0] in _RENDER_ENDS):
                sources = [node_.path() for node_ in node.inputs() if node_ is not None and node_.parent() == parent]
                if len(sources) == 1 and observed_inputs(node).get(0) == (sources[0], 0):
                    held[path] = sources[0]
        shown = parent.displayNode()
        chain, end = [], None
        if shown is not None and shown.parent() == parent:
            chain = [shown.path()] + [node.path() for node in shown.inputAncestors(include_ref_inputs=False)]
            end = _render_end(parent, shown)
        if shown is not None and (shown.parent() != parent or shown.type().maxNumOutputs() < 1):
            shown = None
        takes = {}
        for name in types:
            node_type = hou.preferredNodeType("Lop/" + name, parent)
            if node_type is None:           # 'lop_light' is repaired further on, so read it that way here too
                real = resolve(name, lambda kind: hou.nodeType(parent.childTypeCategory(), kind) is not None, category="Lop")
                node_type = hou.preferredNodeType("Lop/" + real, parent) if real else None
            takes[name] = node_type is not None and node_type.maxNumInputs() > 0
        return {"held": held, "shown": shown.path() if shown is not None else None, "takes": takes,
                "chain": chain, "end": end, "names": [node.path() for node in parent.children()]}

    try:
        return run_on_main(_on_main, record_stall=False, label="solaris_graph:look_around")
    except Exception as exc:  # noqa: BLE001 -- unread: the graph stands as it was sent
        logger.debug("build_graph: the network was not read: %s", exc)
        return {}



# ── On-camera polish (G1 badge check, G2 framing) ────────────────────────
# A build that "succeeds" with a red error badge on one of its new nodes reads
# as a failure on camera, and nothing in the build path looked: node.errors()
# only reports the LAST cook, and inside the update-mode sandwich (or hython)
# the new nodes have not cooked yet. So the check cooks first, then reads.


def _cook_and_collect_badges(nodes) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]]]:
    """Cook ``nodes`` (sinks first) and return ``(errors, warnings)``.

    Each entry is ``(node_path, message)``. Only LOP nodes are cooked -- a
    ``usdrender_rop`` under /stage is a RopNode, and cooking a ROP RENDERS, so
    ROPs (and any non-LOP) are read without cooking. ``hou.OperationFailed``
    from ``cook()`` is the expected error signal, not a failure of the check;
    the message is read back from ``errors()``. Never raises.
    """
    errors: List[Tuple[str, str]] = []
    warnings: List[Tuple[str, str]] = []
    lop_cls = getattr(hou, "LopNode", None)
    for node in nodes:
        if lop_cls is not None and isinstance(node, lop_cls):
            try:
                node.cook(force=False)
            except Exception as exc:  # noqa: BLE001 -- OperationFailed == the node errored
                logger.debug("build_graph: badge cook raised (read back below): %s", exc)
    for node in nodes:
        try:
            path = node.path()
            node_errors = tuple(node.errors() or ())
            node_warnings = tuple(node.warnings() or ())
        except Exception as exc:  # noqa: BLE001 -- a node we cannot read cannot be badged
            logger.debug("build_graph: badge read skipped: %s", exc)
            continue
        errors.extend((path, str(msg)) for msg in node_errors)
        warnings.extend((path, str(msg)) for msg in node_warnings)
    return errors, warnings


def _inherited_error_nodes(created_nodes, created_paths) -> Dict[str, str]:
    """Created nodes whose error comes from an erroring EXISTING upstream node.

    ``created_nodes`` in topological order. A LOP under an erroring input
    reports its own "Invalid source ..." error (probed on 22.0.400), so
    without this a new light wired under a broken pythonscript LOP would be
    rolled back and blamed. Returns ``{created_path: external_source_path}``.
    A node downstream of a created node with its OWN error is not excused.
    """
    inherited: Dict[str, str] = {}
    for node in created_nodes:
        try:
            if not node.errors():
                continue
            path = node.path()
            for source in node.inputs():
                if source is None or not source.errors():
                    continue
                src = source.path()
                if src not in created_paths:
                    inherited[path] = src
                    break
                if src in inherited:
                    inherited[path] = inherited[src]
                    break
        except Exception as exc:  # noqa: BLE001 -- unknown stays fatal
            logger.debug("build_graph: inherited-error check skipped: %s", exc)
    return inherited


class _BadgeFailure(SynapseUserError):
    """New nodes showed an error badge. Raised inside the build's undo group;
    the handler's ``except`` words the error, because only there is it known
    whether the build was really taken back out (see ``_badge_failure_error``)."""


def _badge_failure_error(detail: str, rolled_back: bool, undo_enabled: Optional[bool]) -> SynapseUserError:
    """Describe the actual build result without suggesting an automatic Undo."""
    retry = ("fix the parameter/input named above and re-run, or pass badge_check:false "
             "to keep the nodes despite the error.")
    if rolled_back:
        return SynapseUserError("build rolled back -- " + detail,
                                suggestion="Nothing was left in the network. F" + retry[1:])
    if undo_enabled:
        where = ("Its nodes may still be in the network. The build may share an Undo "
                 "group with other edits. Check the scene and Houdini's next Undo "
                 "step first. Undo could also affect other changes")
    elif undo_enabled is False:
        where = "Its nodes are still in the network, and undo is off, so remove them by hand"
    else:
        where = ("Its nodes may remain. SYNAPSE could not verify whether Undo is enabled. "
                 "Check the scene and the next step in Houdini")
    from ..core.created_nodes import warn_partial
    error = SynapseUserError("build failed and was NOT rolled back -- " + detail,
                             suggestion="%s. Then %s" % (where, retry))
    warn_partial(error)
    return error


_FRAME_PAD = (0.8, 0.6)      # network units around the framed context
_FRAME_TRANSITION = 0.25     # seconds; a short animated move reads calmer on camera


def _context_bounds(nodes):
    """hou.BoundingRect around ``nodes`` plus their immediate upstream and
    downstream neighbours, padded; None when nothing can be measured."""
    try:
        seen, items = set(), []
        for node in list(nodes) + [n for node in nodes
                                   for n in tuple(node.inputs()) + tuple(node.outputs())]:
            if node is None or node.path() in seen:
                continue
            seen.add(node.path())
            items.append(node)
        xs0, ys0, xs1, ys1 = [], [], [], []
        for node in items:
            pos, size = node.position(), node.size()
            xs0.append(pos[0])
            ys0.append(pos[1])
            xs1.append(pos[0] + size[0])
            ys1.append(pos[1] + size[1])
        if not items:
            return None
        rect = hou.BoundingRect(min(xs0), min(ys0), max(xs1), max(ys1))
        rect.expand(_FRAME_PAD)
        return rect
    except Exception as exc:  # noqa: BLE001 -- fall back to homeToSelection
        logger.debug("build_graph: context bounds unavailable: %s", exc)
        return None


def _box(rect):
    """(xmin, ymin, xmax, ymax) of a hou.BoundingRect."""
    lo, hi = rect.min(), rect.max()
    return lo[0], lo[1], hi[0], hi[1]


def _pane_shaped(want, view):
    """A box with the pane's own shape, centred on ``want`` and holding all of it.

    ``want`` and ``view`` are (xmin, ymin, xmax, ymax). It keeps the pane's
    current zoom when ``want`` fits, and zooms out just enough when it does not.
    Pure, no hou.

    Why: NetworkEditor.setVisibleBounds reliably moves the view only when the
    rectangle it is given has the pane's aspect. Probed live on 22.0.400 with
    chained builds: the raw padded context box left the new node off-screen in
    5 of 6 builds while the build reported ``framed``; the pane-shaped box
    moved the view and showed the node in 6 of 6, at gaps of 2.4 and 9 units.
    """
    vw, vh = view[2] - view[0], view[3] - view[1]
    ww, wh = want[2] - want[0], want[3] - want[1]
    if vw <= 0 or vh <= 0:
        return want
    scale = max(1.0, ww / vw, wh / vh)
    w, h = vw * scale, vh * scale
    cx, cy = (want[0] + want[2]) / 2.0, (want[1] + want[3]) / 2.0
    return cx - w / 2.0, cy - h / 2.0, cx + w / 2.0, cy + h / 2.0


def _frame_rect(editor, bounds):
    """The rectangle to hand ``editor.setVisibleBounds``: ``bounds`` reshaped to
    the editor's own aspect, or ``bounds`` itself when the view is unreadable."""
    try:
        return hou.BoundingRect(*_pane_shaped(_box(bounds), _box(editor.visibleBounds())))
    except Exception as exc:  # noqa: BLE001 -- unreadable view: ask for the raw box
        logger.debug("build_graph: editor view unreadable: %s", exc)
        return bounds


def _display_may_move(display_hou, display_before, display_known) -> bool:
    """A build moves the display flag only when nothing was displayed, or when
    its display node sits downstream of the node that was displayed -- it
    extends the chain the artist is looking at. It never takes the flag to a
    node that the displayed chain does not reach (an unconnected node, a side
    branch), and never when the displayed node could not be read.
    """
    if not display_known:
        return False
    if display_before is None:
        return True
    try:
        if display_hou.path() == display_before:
            return True
        return any(node.path() == display_before for node in display_hou.inputAncestors())
    except Exception as exc:  # noqa: BLE001 -- unreadable: leave the flag alone
        logger.debug("build_graph: display chain unreadable: %s", exc)
        return False


def _display_kept_reason(moved_or_not_ours, display_before, display_known):
    """Why the build left the display flag where it was; None when it did not."""
    if moved_or_not_ours:
        return None
    if not display_known:
        return "the display flag was left alone: the displayed node could not be read"
    return ("the display flag stayed on %s: the new node is not downstream of it"
            % display_before)


def _frame_if_untouched(parent_node, nodes, current):
    """Frame the new nodes only when the artist's hands are off the network.

    Returns ``(framed, reason)``. ``reason`` is None when framed, else the
    plain-words cause. SYNAPSE never moves the artist's selection or view out
    from under them: selection, current node and view must still be exactly
    what SYNAPSE last saw (``ui_hands``), or the build leaves all three alone.
    """
    try:
        if not nodes:
            return False, "nothing new to frame"
        if not hou.isUIAvailable():
            return False, "no Houdini window"
        untouched, reason = ui_hands.artist_untouched()
        if not untouched:
            return False, reason
        framed = _frame_new_nodes(parent_node, nodes, current)
        # Whatever that left (it selects before it frames, so a failed framing
        # can still have moved the selection) is the state SYNAPSE last saw;
        # the view is re-read once the animated move has ended.
        # The current node is recorded as the one SYNAPSE set: the editor
        # reports the old one until the event loop turns (ui_hands.mark_seen).
        # Only when framing completed: _frame_new_nodes returns True only after
        # setCurrent ran. A raise before it leaves the read-back standing.
        set_current = None
        if framed and current is not None:
            try:
                set_current = current.path()
            except Exception as exc:  # noqa: BLE001 -- the read-back then stands
                logger.debug("build_graph: current node path unreadable: %s", exc)
        ui_hands.schedule_settle(ui_hands.mark_seen(set_current), _FRAME_TRANSITION)
        if framed:
            return True, None
        return False, "no Network Editor showing this network could be framed"
    except Exception as exc:  # noqa: BLE001 -- cosmetic, never fatal
        logger.debug("build_graph: framing skipped: %s", exc)
        return False, "the selection and view could not be read"


def _frame_new_nodes(parent_node, nodes, current) -> bool:
    """Best-effort: select ``nodes`` in every Network Editor showing
    ``parent_node``, make ``current`` the current node, and frame them.
    Call it only through :func:`_frame_if_untouched`.

    Returns True only when at least one editor was framed. A no-op returning
    False when there is no UI (hython), no ``hou.ui``, no editor on this
    network, or anything at all raises -- framing is cosmetic and must never
    fail or roll back a build.
    """
    try:
        if not nodes or not hou.isUIAvailable():
            return False
        ui = getattr(hou, "ui", None)
        if ui is None:
            return False
        parent_path = parent_node.path()
        editors = []
        for tab in ui.paneTabs():
            if not isinstance(tab, hou.NetworkEditor):
                continue
            try:
                pwd = tab.pwd()
            except Exception as exc:  # noqa: BLE001
                logger.debug("build_graph: editor pwd unreadable: %s", exc)
                continue
            if pwd is not None and pwd.path() == parent_path:
                editors.append(tab)
        if not editors:
            return False
        # R1: HOM setSelected pushes its own "Change Selection" undo entry
        # (probed on 22.0.400). Framing must not leave one on top of the
        # build -- Ctrl+Z would hit the selection first and the panel's REVERT
        # would refuse. Selection is cosmetic, so it is made outside undo.
        undos = getattr(hou, "undos", None)
        disabler = getattr(undos, "disabler", None)
        with (disabler() if callable(disabler) else contextlib.nullcontext()):
            for index, node in enumerate(nodes):
                node.setSelected(True, clear_all_selected=(index == 0))
            if current is not None:
                current.setCurrent(True, clear_all_selected=False)
        # P4: frame the new nodes TOGETHER WITH their immediate upstream and
        # downstream neighbours, so the chain reads in context (homeToSelection
        # alone was too tight on camera). setVisibleBounds animates the move,
        # but only follows a rectangle with the editor's own shape
        # (_pane_shaped); homeToSelection is the fallback.
        bounds = _context_bounds(nodes)
        framed = False
        for editor in editors:
            try:
                if bounds is not None:
                    editor.setVisibleBounds(_frame_rect(editor, bounds),
                                            transition_time=_FRAME_TRANSITION)
                else:
                    editor.homeToSelection()
                framed = True
            except Exception as exc:  # noqa: BLE001
                logger.debug("build_graph: framing an editor failed: %s", exc)
                continue
        return framed
    except Exception as exc:  # noqa: BLE001 -- cosmetic, never fatal
        logger.debug("build_graph: framing skipped: %s", exc)
        return False


_SPLICE_SIDE_GAP = 3.0   # network units right of the column beside the splice
_SPLICE_ROW = 1.0        # first inserted node sits one row below the displaced one


def _splice_origin(anchor_pos, local_positions, others) -> Tuple[float, float]:
    """Layout origin placing a spliced-in block in a side column next to the
    displaced node ``anchor_pos``: its top row one row below the anchor, its
    left edge ``_SPLICE_SIDE_GAP`` right of every other node that shares those
    rows. Pure (positions in, offset out); ``others`` excludes the new nodes.
    """
    xs = [p[0] for p in local_positions.values()]
    ys = [p[1] for p in local_positions.values()]
    top_y = anchor_pos[1] - _SPLICE_ROW
    bottom_y = top_y - (max(ys) - min(ys))
    band = [p[0] for p in others if bottom_y - _SPLICE_ROW <= p[1] <= anchor_pos[1] + _SPLICE_ROW]
    left_x = max(band + [anchor_pos[0]]) + _SPLICE_SIDE_GAP
    return left_x - min(xs), top_y - max(ys)


_INLINE_BAND = 1.75      # half-width of "the same column" (HORIZONTAL_SPACING / 2)
_INLINE_ROW = 1.2        # row pitch when A -> B gives none to copy (VERTICAL_SPACING)


def _downstream_positions(target, exclude_paths) -> Dict[str, Tuple[float, float]]:
    """``target`` and every node reachable downstream from it (live outputs),
    excluding ``exclude_paths`` (this build's new nodes). Path -> position."""
    found: Dict[str, Tuple[float, float]] = {}
    pending = [target]
    while pending:
        node = pending.pop()
        try:
            path = node.path()
            if path in found or path in exclude_paths:
                continue
            pos = node.position()
            found[path] = (pos[0], pos[1])
            pending.extend(n for n in node.outputs() if n is not None)
        except Exception as exc:  # noqa: BLE001 -- unreadable node: leave it where it is
            logger.debug("build_graph: downstream walk skipped a node: %s", exc)
    return found


# R2 (10/1 12:22 take): at the artist's 0.894 row pitch the inserted lights'
# labels overlapped, and dusk_key's sat under look_fade_10's three-line
# comment. Text is NOT measured through hou; a conservative, tested rule adds
# room below any node that draws text under its tile:
#   * a displayed comment (DisplayComment flag set) counts its lines, each
#     source line wrapped at _LABEL_WRAP characters (look_fade_10's 107-char
#     comment -> 3 lines, the 3 it drew on camera);
#   * a node with a `primpath` parm (lights, cameras) draws its prim path as
#     one more line.
# Each line adds _LABEL_LINE network units (about one node tile height, 0.28).
_LABEL_LINE = 0.28
_LABEL_WRAP = 40


def _label_lines(comment, shows_comment, has_primpath) -> int:
    """Text lines a node draws below its tile, by the rule above. Pure."""
    lines = 0
    if shows_comment and comment:
        for part in str(comment).splitlines() or [""]:
            lines += max(1, -(-len(part) // _LABEL_WRAP))
    if has_primpath:
        lines += 1
    return lines


def _node_label_lines(node) -> int:
    """_label_lines for a live hou node; 0 when anything is unreadable."""
    try:
        return _label_lines(node.comment(),
                            node.isGenericFlagSet(hou.nodeFlag.DisplayComment),
                            node.parm("primpath") is not None)
    except Exception as exc:  # noqa: BLE001 -- spacing degrades to the plain pitch
        logger.debug("build_graph: label lines unreadable: %s", exc)
        return 0


def _inline_splice_layout(anchor_pos, target_pos, local_positions, downstream,
                          anchor_lines=0, node_lines=None):
    """P3 inline splice: place the new rows in A's column directly below A and
    push only B's downstream chain (same column band, below A) down by the
    room they need. Pure. Returns ``(positions, shifts)`` -- ``positions``
    {nid: (x, y)}, ``shifts`` [(path, dx, dy)] -- or None when A -> B is not a
    vertical step (the caller then falls back to the side column).

    The row pitch copies the artist's own A -> B spacing so the column keeps its
    rhythm; a B that already sits low enough is not moved at all. R2: the gap
    below A grows by ``anchor_lines`` label lines, and the gap below each new
    row by the most label lines any node in that row draws (``node_lines``).
    """
    gap = anchor_pos[1] - target_pos[1]
    if gap <= 0.3 or abs(target_pos[0] - anchor_pos[0]) > _INLINE_BAND:
        return None
    node_lines = node_lines or {}
    pitch = gap if gap <= 1.5 * _INLINE_ROW else _INLINE_ROW
    rows = sorted({round(p[1], 6) for p in local_positions.values()}, reverse=True)
    row_lines = [max([node_lines.get(nid, 0) for nid, p in local_positions.items()
                      if round(p[1], 6) == y] + [0]) for y in rows]
    row_y, y = [], anchor_pos[1] - (pitch + _LABEL_LINE * anchor_lines)
    for lines in row_lines:
        row_y.append(y)
        y -= pitch + _LABEL_LINE * lines
    row_of = {ry: index for index, ry in enumerate(rows)}
    top_row_xs = [p[0] for p in local_positions.values() if round(p[1], 6) == rows[0]]
    base_x = min(top_row_xs)
    positions = {
        nid: (anchor_pos[0] + (x - base_x), row_y[row_of[round(py, 6)]])
        for nid, (x, py) in local_positions.items()}
    need_y = y   # one labelled row below the last new row
    dy = min(0.0, need_y - target_pos[1])
    shifts = []
    if dy < 0.0:
        for path, (x, y) in sorted(downstream.items()):
            if abs(x - anchor_pos[0]) <= _INLINE_BAND and y < anchor_pos[1]:
                shifts.append((path, 0.0, dy))
    return positions, shifts


# ── Validation (pure Python, no hou) ─────────────────────────────────────


_NOT_BUILT = "Nothing was built. Fix each problem named above, then send the whole graph again"


def _live_refs(nodes, connections) -> List[str]:
    """The node references whose existence changes what a refusal may say: the
    path of a spec with no type, and wire ends no spec lists."""
    if not isinstance(nodes, list) or not isinstance(connections, list):
        return []
    specs = [n for n in nodes if isinstance(n, dict)]
    refs = [n.get("path") or n.get("name") or n.get("id") for n in specs
            if not n.get("existing") and not n.get("type")]
    listed = {n["id"] for n in specs if isinstance(n.get("id"), str)}
    ends = [c.get(end) for c in connections if isinstance(c, dict) for end in ("from", "to")]
    refs += [e for e in ends if isinstance(e, str) and e not in listed and "/" not in e]
    return list(dict.fromkeys(r for r in refs if isinstance(r, str) and r))


def _needs_type_error(spec, live) -> str:
    """The refusal for a spec with no type; it names a live node, or says there
    is none, only when ``live`` holds the answer."""
    path = spec.get("path")
    exists = live.get(path) if isinstance(path, str) else None
    name = spec.get("name") or spec["id"]
    if not path and isinstance(name, str) and live.get(name):
        return ("Node '%s' needs a node type. A live node has that name; to wire it, send "
                '{"id": "%s", "existing": true, "name": "%s"}; to make a new one, give '
                "another name and a type" % (spec["id"], spec["id"], name))
    if exists:
        return ("Node '%s' needs a node type, or existing: true to reference the "
                "live node at %s" % (spec["id"], path))
    if exists is False:
        return ("Node '%s' needs a node type (for example type: \"light\"). There is "
                "no node at %s, so existing: true will not work" % (spec["id"], path))
    return ("Node '%s' needs a node type, or existing: true with the name or path of "
            "a node that is already in the network" % spec["id"])


def _name_the_step(exc, step):
    """Houdini's own errors ("The attempted operation failed.") and a bare
    Python slip name no node. Say which node the build was on. An error that
    already explains itself is returned as it came."""
    try:
        houdini = isinstance(exc, hou.Error)
    except (AttributeError, TypeError):   # no hou, or a stand-in without Error
        houdini = False
    if not houdini and not isinstance(exc, (AttributeError, TypeError, KeyError, IndexError)):
        return exc
    try:
        detail = exc.instanceMessage() if houdini else str(exc)
    except Exception as unreadable:  # noqa: BLE001 -- the wording is a bonus
        logger.debug("Houdini's message could not be read: %s", unreadable)
        detail = str(exc)
    return SynapseUserError("The build stopped while %s: %s"
                            % (step, detail or type(exc).__name__))


def _unknown_end_error(end, ref, live) -> str:
    text = f"Connection references unknown {end} id: '{ref}'"
    if live.get(ref):
        text += (". A live node has that name; to wire it, add "
                 '{"id": "%s", "existing": true, "name": "%s"} to nodes' % (ref, ref))
    return text


def _node_without_id(spec, position) -> str:
    """Name a node entry that has no usable id by its place and what it holds."""
    if not isinstance(spec, dict):
        return ("Node %d in the list is %s, not an object. Send it as "
                '{"id": "name", "type": "node type"}' % (position, _short(spec)))
    known = ", ".join("%s %s" % (key, _short(spec[key]))
                      for key in ("name", "type", "path") if spec.get(key))
    return ('Node %d in the list%s needs an "id": a short text name the connections can use'
            % (position, " (%s)" % known if known else ""))


def _short(value) -> str:
    return repr(value)[:60]


def _wire_name(conn, position) -> str:
    return "Connection %d (%s -> %s)" % (
        position, *(_short(conn[end]) if end in conn else "nothing" for end in ("from", "to")))


def _shape_errors(nodes, connections) -> List[str]:
    """What is wrong with the lists themselves, before anything reads an entry."""
    for name, value in (("nodes", nodes), ("connections", connections)):
        if not isinstance(value, list):
            return ["nodes and connections must be lists; %s is %s" % (name, _short(value))]
    return [_node_without_id(spec, position) for position, spec in enumerate(nodes, 1)
            if not isinstance(spec, dict)]


def validate_graph(
    nodes: List[Dict[str, Any]],
    connections: List[Dict[str, Any]],
    display_node: Optional[str] = None,
    live: Optional[Dict[str, bool]] = None,
) -> Tuple[bool, List[str], List[str]]:
    """Validate a graph specification.

    ``live`` maps a node reference to whether ``existing: true`` would resolve
    it (``_look_up_live``). It changes the wording only, never the verdict. A
    reference it does not hold was not checked, and the errors then say
    nothing about the scene.

    Returns:
        (valid, errors, warnings) — valid is True if no errors.
    """
    errors: List[str] = []
    warnings: List[str] = []
    live = live or {}

    if display_node is not None and not isinstance(display_node, str):
        return False, ["display_node must be a string node id or None"], warnings

    errors = _shape_errors(nodes, connections)
    if errors:
        return False, errors, warnings
    if not nodes:
        return (not connections), (["Connections require graph nodes"] if connections else []), warnings
    names = set()
    for position, spec in enumerate(nodes, 1):
        if not isinstance(spec.get("id"), str) or not spec["id"]:
            errors.append(_node_without_id(spec, position))
            continue
        if "existing" in spec and not isinstance(spec["existing"], bool):
            # One error, not two: a bad existing flag must not also read as
            # "needs a node type" (live step 3b, 2026-12-09).
            errors.append("Node '%s': existing must be true or false (a boolean)" % spec["id"])
            continue
        if not spec.get("existing"):
            if "parms" in spec and not isinstance(spec["parms"], dict):
                errors.append('Node \'%s\': parms must be an object such as {"tx": 1}, not %s'
                              % (spec["id"], _short(spec["parms"])))
            if not isinstance(spec.get("type"), str) or not spec["type"]:
                errors.append(_needs_type_error(spec, live))
            name = spec.get("name") or spec["id"]
            if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name):
                errors.append("Node '%s' needs a Houdini name using letters, numbers, and underscores" % spec["id"])
            elif name in names:
                errors.append("Duplicate node name: '%s'" % name)
            names.add(name if isinstance(name, str) else spec["id"])
    if errors:
        return False, errors, warnings

    # Check duplicate IDs
    node_ids = [n["id"] for n in nodes]
    seen = set()
    for nid in node_ids:
        if nid in seen:
            errors.append(f"Duplicate node id: '{nid}'")
        seen.add(nid)

    node_id_set = set(node_ids)

    # Existing-node specs must name the live node they reference. Caught here
    # (pure, before any hou) so a typo fails loud instead of at wiring time.
    for n in nodes:
        if n.get("existing") and not (n.get("name") or n.get("path")):
            errors.append(
                f"Existing node '{n['id']}' must give a 'name' or 'path' to "
                "resolve the live node"
            )

    # Check connection references
    claimed_slots = set()
    existing_ids = {n["id"] for n in nodes if n.get("existing")}
    for position, conn in enumerate(connections, 1):
        if not isinstance(conn, dict):
            errors.append('Connection %d is %s, not an object. Send it as '
                          '{"from": "node id", "to": "node id"}' % (position, _short(conn)))
            continue
        wire = _wire_name(conn, position)
        missing = [end for end in ("from", "to") if not conn.get(end)]
        if missing:
            errors.append("%s is missing %s: give the node id" % (
                wire, " and ".join('"%s"' % end for end in missing)))
            continue
        from_id = conn.get("from", "")
        to_id = conn.get("to", "")
        if not isinstance(from_id, str) or not isinstance(to_id, str):
            errors.append("%s: from and to must be node ids in quotes" % wire)
            continue
        if from_id not in node_id_set:
            errors.append(_unknown_end_error("source", from_id, live))
        if to_id not in node_id_set:
            errors.append(_unknown_end_error("target", to_id, live))
        if from_id == to_id and from_id:
            errors.append(f"Self-loop on node '{from_id}'")
        for field in ("input", "output"):
            if field in conn and (type(conn[field]) is not int or conn[field] < 0):
                errors.append("%s: %s must be a whole number from 0, not %s"
                              % (wire, field, _short(conn[field])))
        if "insert" in conn and not isinstance(conn["insert"], bool):
            errors.append("%s: insert must be a boolean" % wire)
        if "replace" in conn and not isinstance(conn["replace"], bool):
            errors.append("%s: replace must be a boolean" % wire)
        if conn.get("replace") is True and conn.get("insert") is True:
            errors.append("Connection %s -> %s: use insert or replace, not both"
                          % (from_id, to_id))
        if type(conn.get("input", 0)) is int and ("input" in conn or to_id not in existing_ids):
            slot = (to_id, conn.get("input", 0))
            if slot in claimed_slots:
                errors.append("Multiple connections claim '%s' input %d" % slot)
            claimed_slots.add(slot)

    # Check display_node reference
    if display_node is not None and display_node not in node_id_set:
        errors.append(f"display_node '{display_node}' not found in node ids")

    # Check for cycles (Kahn's algorithm)
    if not errors:
        cycle_error = _detect_cycle(node_id_set, connections)
        if cycle_error:
            errors.append(cycle_error)

    # Check for merge input gaps
    if not errors:
        gap_warnings = _check_merge_input_gaps(connections, existing_ids)
        warnings.extend(gap_warnings)

    return len(errors) == 0, errors, warnings


def _detect_cycle(node_ids: set, connections: List[Dict[str, Any]]) -> Optional[str]:
    """Detect cycles using Kahn's topological sort. Returns error string or None."""
    in_degree = defaultdict(int)
    adjacency = defaultdict(list)

    for nid in node_ids:
        in_degree[nid] = 0

    for conn in connections:
        from_id = conn["from"]
        to_id = conn["to"]
        adjacency[from_id].append(to_id)
        in_degree[to_id] += 1

    queue = deque(nid for nid in node_ids if in_degree[nid] == 0)
    visited = 0

    while queue:
        node = queue.popleft()
        visited += 1
        for neighbor in adjacency[node]:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                queue.append(neighbor)

    if visited != len(node_ids):
        # What is left with an upstream inside the loop; drop what only hangs below it.
        left = {nid for nid in node_ids if in_degree[nid] > 0}
        while True:
            tail = {nid for nid in left if not left.intersection(adjacency[nid])}
            if not tail:
                break
            left -= tail
        return ("Graph contains a cycle through %s — Solaris DAGs must be acyclic, so remove "
                "one of the wires between them" % ", ".join("'%s'" % nid for nid in sorted(left)))
    return None


def _check_merge_input_gaps(connections: List[Dict[str, Any]],
                            existing_ids: AbstractSet[str] = frozenset()) -> List[str]:
    """Warn if a target node has input indices with gaps (e.g. 0 and 2 but not 1).

    Only the indices this request fixes are compared. A missing ``input`` on a
    NEW node is input 0, as in resolve_plan. A missing ``input`` on an existing
    node (``existing_ids``) is an append: resolve_plan gives it the lowest live
    input that is neither occupied nor explicitly reserved, so it never opens a
    gap, and where it lands depends on live inputs this pure check cannot see.
    Such wires are left out. Reading them as 0 warned "indices [0, 0]" for two
    appends the planner wires to 0 and 1. The live check for unordered inputs
    is solaris_graph_plan._check_unordered_gaps.
    """
    warnings = []
    target_inputs: Dict[str, List[int]] = defaultdict(list)

    for conn in connections:
        to_id = conn["to"]
        if "input" not in conn and to_id in existing_ids:
            continue  # an append into a live node: the planner picks its input
        input_idx = conn.get("input", 0)
        target_inputs[to_id].append(input_idx)

    for nid, inputs in target_inputs.items():
        if len(inputs) > 1:
            sorted_inputs = sorted(inputs)
            if any(right != left + 1 for left, right in zip(sorted_inputs, sorted_inputs[1:])):
                warnings.append(
                    f"Node '{nid}' has input gap: indices {sorted_inputs} "
                    f"(expected contiguous indices from {sorted_inputs[0]} to {sorted_inputs[-1]})"
                )

    return warnings


def topo_sort(
    node_ids: set,
    connections: List[Dict[str, Any]],
) -> List[str]:
    """Topological sort via Kahn's algorithm. Returns ordered node IDs.

    Deterministic: ties broken alphabetically.
    """
    in_degree = {nid: 0 for nid in node_ids}
    adjacency = defaultdict(list)

    for conn in connections:
        adjacency[conn["from"]].append(conn["to"])
        in_degree[conn["to"]] += 1

    # Use sorted() for deterministic ordering among equal in-degree nodes
    queue = sorted([nid for nid in node_ids if in_degree[nid] == 0])
    result = []

    while queue:
        node = queue.pop(0)
        result.append(node)
        neighbors = sorted(adjacency[node])
        for neighbor in neighbors:
            in_degree[neighbor] -= 1
            if in_degree[neighbor] == 0:
                # Insert in sorted position
                queue.append(neighbor)
        queue.sort()

    return result


def _find_terminal_nodes(
    node_ids: set,
    connections: List[Dict[str, Any]],
) -> List[str]:
    """Find nodes with no outgoing connections (sink nodes)."""
    has_outgoing = {conn["from"] for conn in connections}
    return sorted(nid for nid in node_ids if nid not in has_outgoing)


# Base LOP types where the input INDEX determines USD opinion/layer strength.
# Mirrors handlers_usd._ORDER_DEPENDENT_TYPES — kept local (not imported) to
# avoid pulling the heavy USD handler module into the graph builder's import
# chain. ``switch``/``null``/``output`` are explicitly order-INDEPENDENT.
_ORDER_DEPENDENT_BASE = frozenset({"merge", "sublayer", "graft", "layerbreak"})
_ORDER_INDEPENDENT_BASE = frozenset({"switch", "switchif", "null", "output"})


def detect_order_ambiguities(
    nodes: List[Dict[str, Any]],
    connections: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Surface (never silently reorder) order-dependent merge/sublayer targets.

    FIX 2 / CLAUDE.md §11.12 "never trust LLM boundary flags": for order-
    dependent LOPs (merge / sublayer / graft / layerbreak) the input INDEX
    decides USD opinion strength — and on the Solaris merge & sublayer LOPs the
    HIGHER input index is the STRONGER opinion (the opposite of raw USD
    subLayerPaths). build_graph wires ``conn['input']`` verbatim from the
    caller/LLM, so a flipped index silently inverts which layer wins.

    We can't know the artist's intended strength, so we must NOT auto-correct
    (a forced reorder can be just as wrong). Instead we DETECT every multi-input
    order-dependent node and SURFACE it for review.

    Returns a deterministic ``list[dict]`` with the same shape as
    ``solaris_validate_ordering`` issues: ``node`` (id), ``node_type``,
    ``input_count``, ``current_order`` (source ids ordered by input index),
    ``suggested_fix``.
    """
    type_by_id = {n["id"]: str(n.get("type", "")) for n in nodes}
    inbound: Dict[str, List[Tuple[int, str]]] = defaultdict(list)
    for conn in connections:
        inbound[conn["to"]].append((conn.get("input", 0), conn["from"]))

    findings: List[Dict[str, Any]] = []
    for to_id, pairs in inbound.items():
        if len(pairs) < 2:
            continue
        base = type_by_id.get(to_id, "").split("::")[0].lower()
        if base in _ORDER_INDEPENDENT_BASE:
            continue
        is_order_dependent = (
            base in _ORDER_DEPENDENT_BASE
            or base.startswith("merge")
            or base.startswith("sublayer")
        )
        if not is_order_dependent:
            continue

        current_order = [fid for _idx, fid in sorted(pairs, key=lambda p: p[0])]
        if "sublayer" in base:
            fix = (
                "Verify sublayer order matches intended opinion strength -- on "
                "the Solaris sublayer LOP the HIGHER input index is the STRONGER "
                "opinion (opposite of raw USD subLayerPaths)"
            )
        else:
            fix = (
                "Verify merge order matches intended layer strength -- on the "
                "Solaris merge LOP the HIGHER input index wins; check geometry, "
                "materials and lights are in the expected order"
            )
        findings.append({
            "node": to_id,
            "node_type": type_by_id.get(to_id, ""),
            "input_count": len(pairs),
            "current_order": current_order,
            "suggested_fix": fix,
        })

    findings.sort(key=lambda f: f["node"])
    return findings


# ── Handler Mixin ────────────────────────────────────────────────────────


class SolarisGraphMixin:
    """Mixin providing the solaris_build_graph handler."""

    def _handle_solaris_build_graph(self, payload: Dict) -> Dict:
        """Build a Solaris LOP network with arbitrary DAG topology.

        Supports merge nodes, sublayer stacks, parallel streams,
        and pre-built templates.

        Args:
            payload: Dict with keys:
                - parent: LOP network path (default: "/stage")
                - nodes: list of {id, type, name?, parms?}
                - connections: list of {from, to, input?, output?}
                - display_node: node id for display flag (auto-detects if omitted)
                - template: template name (optional)
                - template_params: params for template expansion (optional)
                - dry_run: preview without creating (default: false)
                - badge_check: fail on error badges on new nodes (default: true).
                  Warnings are reported. A failed build can leave partial edits.
                - frame: select + center the Network Editor on the new nodes
                  when a UI is present (default: true); never fails a build
                - sections: draw the section boxes for this build (default:
                  true). The pass first sweeps every box in the display node's
                  namespace, so a caller that splices in ONE node (the camera
                  path's trail) passes false: nothing to draw, and the boxes
                  earlier builds drew stay. Not in the tool schema.

        Returns:
            {
                "status": "created" | "preview",
                "nodes_created": [{id, path}, ...],
                "connections_made": [{from, to, input}, ...],
                "display_node": path,
                "topology": "dag" | "linear" | "single",
                "merge_points": [path, ...],
                "badges": {enabled, checked, warnings, errors_on_reused},
                "framed": bool,
                "frame_skipped": str | None,  # why the network was left alone
                "display_kept": str | None,   # why the display flag stayed put
                "warnings": [str, ...],
                "dry_run": bool
            }
        """
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()

        # 5.106: SYNAPSE builds these recipes and writes the receipt itself. Off
        # unless SYNAPSE_SCENE_RECIPES is set, and then only for the artist's own pick.
        from ..scene_recipes import surface as scene_recipes
        if scene_recipes.enabled() and scene_recipes.admitted(payload):
            from ..scene_recipes.turn import run_call
            answered = run_call(hou, self, scene_recipes.BUILD_TOOL, payload)
            if answered is not None:
                return answered

        if "recipe" in payload:
            from ..routing.solaris_recipes import scatter_request
            from .main_thread import run_on_main, _SLOW_TIMEOUT
            from ..core.request_scope import SCOPE_ARG as _SCOPE_ARG
            extra = set(payload) - {"recipe", "parent", "dry_run", _SCOPE_ARG}
            if extra:
                raise SynapseUserError("Recipe parameters are fixed; remove overrides: "
                                       + ", ".join(sorted(extra)))
            if not isinstance(payload.get("dry_run", False), bool):
                raise SynapseUserError("dry_run must be a boolean")

            def _recipe_on_main():
                try:
                    resolved = scatter_request(hou, {
                        "recipe": payload["recipe"], "parent": payload.get("parent", "/stage"),
                        "recipe_action": "resolve" if payload.get("dry_run", False) else "build"})
                except ValueError as error:
                    raise SynapseUserError(str(error)) from error
                if not resolved["build_allowed"] or payload.get("dry_run", False):
                    return resolved
                # Resolution and application share the same main-thread turn.
                # Never apply a graph supplied back by the model.
                built = dict(resolved["payload"])
                built.pop(_SCOPE_ARG, None)
                if _SCOPE_ARG in payload:   # the caller's request record
                    built[_SCOPE_ARG] = payload[_SCOPE_ARG]
                result = self._handle_solaris_build_graph(built)
                result["recipe_resolution"] = {k: v for k, v in resolved.items() if k != "payload"}
                return result

            return run_on_main(_recipe_on_main, timeout=_SLOW_TIMEOUT,
                               label="solaris_graph:scatter_recipe")

        if payload.get("template") == "copernicus_lookdev":
            from .solaris_lookdev import validate_request, build_lookdev
            from .main_thread import run_on_main, _SLOW_TIMEOUT
            try:
                settings = validate_request({"layout": current_direction(), **payload})
            except ValueError as error:
                raise SynapseUserError(str(error)) from error
            return run_on_main(lambda: build_lookdev(hou, settings), timeout=_SLOW_TIMEOUT,
                               label="solaris_graph:copernicus_lookdev")

        parent_path = resolve_param_with_default(payload, "parent", "/stage")
        raw_nodes = payload.get("nodes", [])
        raw_connections = payload.get("connections", [])
        display_node_id = payload.get("display_node", None)
        template_name = payload.get("template", None)
        template_params = payload.get("template_params", {})
        dry_run = payload.get("dry_run", False)
        if not isinstance(dry_run, bool):
            raise SynapseUserError("dry_run must be a boolean")
        orientation = payload.get("layout", current_direction())
        relayout = payload.get("relayout", False)
        if orientation not in ("vertical", "horizontal"):
            raise SynapseUserError("layout must be 'vertical' or 'horizontal'")
        if not isinstance(relayout, bool):
            raise SynapseUserError("relayout must be a boolean")
        badge_check = payload.get("badge_check", True)
        frame = payload.get("frame", True)
        if not isinstance(badge_check, bool):
            raise SynapseUserError("badge_check must be a boolean")
        if not isinstance(frame, bool):
            raise SynapseUserError("frame must be a boolean")
        splice_layout = payload.get("splice_layout", "inline")
        if splice_layout not in ("inline", "side"):
            raise SynapseUserError("splice_layout must be 'inline' or 'side'")
        draw_sections = payload.get("sections", True)
        if not isinstance(draw_sections, bool):
            raise SynapseUserError("sections must be a boolean")
        from . import graph_reading, locked_hda
        from ..core.request_scope import from_payload as _scope_of

        # What the call plainly meant, in the form the build takes (graph_reading).
        read_notes: List[str] = []
        if not template_name:
            raw_nodes, raw_connections, display_node_id, read_notes = graph_reading.read(
                raw_nodes, raw_connections, display_node_id, parent_path,
                lambda refs: _look_up_live(parent_path, refs, _scope_of(payload)),
                getattr(_scope_of(payload), "asked_for", None))
            raw_nodes, raw_connections, placed = graph_reading.place(
                raw_nodes, raw_connections, display_node_id, parent_path,
                lambda targets, types: _look_around(parent_path, targets, types, _scope_of(payload)),
                getattr(_scope_of(payload), "any_place", False))
            read_notes += placed

        # ── Template expansion ──
        if template_name:
            shape = _shape_errors(raw_nodes or [], raw_connections or [])
            if shape:
                raise SynapseUserError("Invalid graph: " + "; ".join(shape),
                                       suggestion=_NOT_BUILT)
            if template_params is not None and not isinstance(template_params, dict):
                raise SynapseUserError("template_params must be an object, not %s"
                                       % _short(template_params), suggestion=_NOT_BUILT)
            try:
                template_result = expand_template(
                    template_name,
                    params=template_params,
                    overlay_nodes=raw_nodes if raw_nodes else None,
                    overlay_connections=raw_connections if raw_connections else None,
                )
            except (KeyError, TypeError) as error:
                raise SynapseUserError(
                    "Template '%s' could not use its template_params or the nodes and "
                    "connections sent with it: %s" % (template_name, error),
                    suggestion=_NOT_BUILT) from error
            raw_nodes = template_result["nodes"]
            raw_connections = template_result["connections"]
            if display_node_id is None:
                display_node_id = template_result.get("display_node")

        # ── Validation ──
        from ..routing.solaris_recipes import (
            enforce_scatter_parameters, is_recipe_scatter, scatter_fixed_parameters)
        shape = _shape_errors(raw_nodes, raw_connections)
        if shape:
            raise SynapseUserError("Invalid graph: " + "; ".join(shape),
                                   suggestion=_NOT_BUILT)
        try:
            raw_nodes, scatter_corrections = enforce_scatter_parameters(raw_nodes)
        except ValueError as error:
            raise SynapseUserError(str(error)) from error
        fixed_scatter = scatter_fixed_parameters()
        valid, errors, warnings = validate_graph(raw_nodes, raw_connections, display_node_id)
        if not valid:
            from ..core.request_scope import from_payload
            live = _look_up_live(parent_path, _live_refs(raw_nodes, raw_connections),
                                 from_payload(payload))
            if live:
                _, errors, _ = validate_graph(raw_nodes, raw_connections,
                                              display_node_id, live)
            raise SynapseUserError(
                f"Invalid graph: {'; '.join(errors)}",
                suggestion=_NOT_BUILT,
            )
        warnings.extend(read_notes)

        if not raw_nodes and not dry_run:
            # Round 3 (12-12): build_graph({}) reported "created" with nothing
            # built. A build with nothing in it -- no nodes given, or a template
            # that expanded to none -- is refused, never a success. Checked here,
            # after the nodes and display_node checks, so a malformed request
            # keeps its own error. A dry run creates nothing and claims nothing,
            # so an empty one still answers "preview".
            if template_name:
                raise SynapseUserError(
                    "Nothing to build: the template '%s' expanded to no nodes. Nothing "
                    "was created." % template_name)
            raise SynapseUserError(
                "Nothing to build: give 'nodes' (a list of {id, type, ...}) or a "
                "'template'. Nothing was created.")
        if not raw_nodes:
            return {
                "status": "preview",
                "nodes_created": [],
                "connections_made": [],
                "display_node": None,
                "topology": "single",
                "merge_points": [],
                "warnings": warnings,
                "dry_run": dry_run,
            }

        # ── Topo sort ──
        node_id_set = {n["id"] for n in raw_nodes}
        sorted_ids = topo_sort(node_id_set, raw_connections)
        node_map = {n["id"]: n for n in raw_nodes}

        # ── Auto-detect display node ──
        if display_node_id is None:
            terminals = _find_terminal_nodes(node_id_set, raw_connections)
            display_node_id = terminals[0] if terminals else sorted_ids[-1]

        # ── Classify topology ──
        if len(raw_nodes) == 1:
            topology = "single"
        elif any(conn.get("input", 0) > 0 for conn in raw_connections):
            topology = "dag"
        else:
            # Check fan-out
            from_counts = defaultdict(int)
            for conn in raw_connections:
                from_counts[conn["from"]] += 1
            topology = "dag" if any(c > 1 for c in from_counts.values()) else "linear"

        # ── Identify merge points (nodes with multiple inputs) ──
        input_counts = defaultdict(int)
        for conn in raw_connections:
            input_counts[conn["to"]] += 1
        merge_ids = [nid for nid, count in input_counts.items() if count > 1]

        # ── FIX 2: detect-and-surface order-dependent input ambiguities ──
        # We honour the caller's explicit input indices (forcing a reorder can
        # be just as wrong as trusting one), but we refuse to accept them
        # silently for merge/sublayer-style LOPs where index = opinion
        # strength. Surface every such node so the caller reviews the order.
        ambiguous_merges = detect_order_ambiguities(raw_nodes, raw_connections)
        for f in ambiguous_merges:
            warnings.append(
                f"Order-dependent merge target '{f['node']}' "
                f"({f['node_type']}) has {f['input_count']} inputs in order "
                f"{f['current_order']} -- {f['suggested_fix']}"
            )

        # ── Execute on main thread ──
        # Use _SLOW_TIMEOUT: Solaris network builds with Karma nodes
        # involve GPU context init and USD stage authoring that routinely
        # exceed the default 10s timeout, triggering the stall-detection
        # death spiral (timeout → ghost callback → duplicate nodes → crash).
        from .main_thread import run_on_main, _SLOW_TIMEOUT

        def _on_main():
            parent_node = hou.node(parent_path)
            if parent_node is None:
                raise NodeNotFoundError(
                    parent_path,
                    suggestion="Check that the LOP network path exists",
                )
            holds = getattr(parent_node, "childTypeCategory", None)
            if callable(holds) and holds() is None:
                network = parent_node.parent()
                raise SynapseUserError(
                    "%s is a node, not a network, so nothing can be built inside it" % parent_node.path(),
                    suggestion='Send parent: "%s". To build after %s, give a connection from it. Nothing was built.'
                    % (network.path() if network is not None else "/stage", parent_node.path()))
            # A locked asset as the parent: build in its editable network, or
            # unlock it inside the undo group, or refuse before anything runs.
            from ..core.request_scope import from_payload as _caller_scope
            parent_plan = locked_hda.plan_parent(
                parent_node, scope=_caller_scope(payload))
            parent_node = parent_plan.node
            if parent_plan.changed:
                warnings.append(parent_plan.note if not dry_run else
                                "dry run: " + parent_plan.note.replace("unlocked ", "would unlock ", 1))

            id_to_hou = {}
            existing_nids: set = set()   # ids resolved live, never mutated
            nodes_created = []
            nodes_reused = []
            parms_missed = []
            noop_parms = []   # STAGE-NOOP: written parms the node's mode ignores
            orphaned = []     # replace:true: old upstream nodes left feeding nothing
            parms_changed = False
            connections_changed = False   # did any wire actually move this build?
            connections_made = []
            display_allowed = True

            # B5: reject unknown types BEFORE opening the undo group, so a bad
            # type costs nothing instead of rolling back a whole graph.
            warnings.extend(_validate_node_types(parent_node, node_map) or [])
            plan = resolve_plan(parent_node, node_map, sorted_ids, raw_connections,
                                hou, _resolve_existing_node)
            display_before, display_known = observed_display(parent_node)
            planned_links = [{key: link[key] for key in ("from", "to", "input", "output")}
                             for link in plan["connections"]]
            if dry_run:
                return {
                    "status": "preview", "dry_run": True,
                    "nodes_created": [{"id": nid, "path": plan["paths"][nid]} for nid in sorted_ids
                                      if plan["bindings"][nid] is None],
                    "nodes_reused": [{"id": nid, "path": plan["paths"][nid]} for nid in sorted_ids
                                     if plan["bindings"][nid] is not None],
                    "connections_made": planned_links, "planned_connections": planned_links,
                    "display_node": display_before,
                    "display_observed": display_known,
                    "requested_display_node": plan["paths"][display_node_id],
                    "topology": topology, "merge_points": [plan["paths"][nid] for nid in merge_ids],
                    "ambiguous_merges": ambiguous_merges, "warnings": warnings,
                    "scatter_parameter_corrections": scatter_corrections,
                    "layout": {"requested": orientation, "applied": False, "relayout": relayout},
                    **({"parent_resolution": parent_plan.receipt(dry_run=True)}
                       if parent_plan.changed else {}),
                }
            moved = []
            shifted = []   # existing nodes an inline splice moved, with offsets
            splice_applied = None   # "inline" | "side" when a splice was placed
            badge_report = {"enabled": badge_check, "checked": False,
                            "warnings": [], "errors_on_reused": [], "inherited_errors": []}
            from ..core.created_nodes import warn_partial
            step = "opening the network"
            try:
                undo_enabled = hou.undos.areEnabled()
            except Exception:
                undo_enabled = None

            try:
                with hou.undos.group("SYNAPSE: build_graph"):
                    # Keep the unlock in the same group for manual review.
                    parent_plan.apply()
                    # F1 freeze-relief: update-mode sandwich INSIDE the
                    # undo group (the probed nesting) — collapses the
                    # per-create/per-parm auto-cook flood across create,
                    # parm-set, wiring, layout, and display-flag phases.
                    # Flag-off/headless = identical behavior to today.
                    from .update_mode import cook_sandwich
                    with cook_sandwich(
                            label="solaris_build_graph") as _sandwich:
                        # Heuristic collapsed-cook estimate for the A/B
                        # histogram: one auto-cook per spec node plus the
                        # display-flag cook. A stated upper bound, not a
                        # measured count.
                        _sandwich.note_estimate(len(node_map) + 1)

                        # 1. Create all nodes in topo order
                        for nid in sorted_ids:
                            spec = node_map[nid]
                            if spec.get("existing"):
                                # Resolve the artist's live node -- never create,
                                # and exclude it from stamp/layout/section below.
                                node = _resolve_existing_node(parent_node, spec)
                                id_to_hou[nid] = node
                                existing_nids.add(nid)
                                continue
                            node_type = spec["type"]
                            node_name = spec.get("name", nid) or nid
                            step = "creating node '%s' (type '%s')" % (nid, node_type)
                            node, created = _ensure_node(
                                parent_node, node_type, node_name)
                            id_to_hou[nid] = node
                            entry = {"id": nid, "path": node.path()}
                            if created:
                                nodes_created.append(entry)
                            else:
                                nodes_reused.append(entry)

                        # 2. Set parameters (new nodes only -- an existing node's
                        # parms are the artist's; build_graph never touches them).
                        for nid in sorted_ids:
                            if nid in existing_nids:
                                continue
                            spec = node_map[nid]
                            parms = spec.get("parms", {})
                            node = id_to_hou[nid]
                            step = "setting parameters on node '%s'" % nid
                            for parm_name, parm_value in parms.items():
                                # M4: this was a bare `if p is not None` -- an
                                # unresolvable name was dropped and success still
                                # returned, so a light rig reported as dialed in
                                # sat at its defaults. USD light parms carry
                                # punycode-encoded names on the LOP interface
                                # (`intensity` -> `xn__inputsintensity_i0a`), which
                                # is exactly the case that silently vanished.
                                # Resolve, then parmTuple, then REPORT the miss.
                                landed, changed = _set_parm(node, parm_name, parm_value)
                                is_fixed_scatter = (
                                    is_recipe_scatter(spec) and parm_name in fixed_scatter)
                                if is_fixed_scatter:
                                    parameter = node.parm(parm_name)
                                    if (not landed or parameter is None
                                            or parameter.eval() != fixed_scatter[parm_name]):
                                        raise SynapseUserError("Fixed Scatter parameter did not verify: "
                                                               + node.path() + ":" + parm_name)
                                if landed:
                                    if changed:
                                        parms_changed = True
                                    continue
                                parms_missed.append(dict({
                                    "node": node.path(),
                                    "parm": parm_name,
                                    "value": repr(parm_value)[:80],
                                }, **_miss_hint(node, parm_name, parm_value)))

                        # STAGE-NOOP: a parm the node's current mode ignores
                        # (disable-when / hide-when) took the value and does
                        # nothing. Observe only; never fails the build.
                        from .stage_noop import INACTIVE_NOTE, inactive_parms
                        for nid in sorted_ids:
                            if nid in existing_nids:
                                continue
                            names = list((node_map[nid].get("parms") or {}).keys())
                            for entry in inactive_parms(id_to_hou[nid], names):
                                noop_parms.append(dict(entry, node=id_to_hou[nid].path()))
                                warnings.append("%s: %s" % (
                                    id_to_hou[nid].path(),
                                    INACTIVE_NOTE % (entry["parm"], entry["state"])))

                        # Read fixed literals again after ALL writes, so later
                        # parameters/aliases cannot quietly undo the recipe.
                        for nid in sorted_ids:
                            spec = node_map[nid]
                            if nid in existing_nids or not is_recipe_scatter(spec):
                                continue
                            node = id_to_hou[nid]
                            for name, value in fixed_scatter.items():
                                parameter = node.parm(name)
                                if parameter is None or parameter.eval() != value:
                                    raise SynapseUserError("Fixed Scatter parameter did not verify: "
                                                           + node.path() + ":" + name)

                        # 3. Apply the resolved plan, then read every wire back.
                        # Unordered ports compact gaps as they are wired. Fill
                        # lower slots first, independent of request-list order.
                        for link in sorted(plan["connections"], key=lambda link: (link["to"], link["input"])):
                            source = id_to_hou[link["from_id"]]
                            target = id_to_hou[link["to_id"]]
                            desired = (source.path(), link["output"])
                            step = "connecting '%s' to input %d of '%s'" % (
                                link["from_id"], link["input"], link["to_id"])
                            prior = observed_inputs(target).get(link["input"])
                            if prior != desired:
                                target.setInput(link["input"], source, link["output"])
                                connections_changed = True
                        for link in plan["connections"]:
                            target = id_to_hou[link["to_id"]]
                            actual = observed_inputs(target).get(link["input"])
                            desired = (id_to_hou[link["from_id"]].path(), link["output"])
                            if actual != desired:
                                raise SynapseUserError(
                                    "Connection readback did not match %s input %d" % (target.path(), link["input"]),
                                    suggestion="Inspect the network; no verified connection is claimed.")
                            connections_made.append({"from": actual[0], "to": target.path(),
                                                     "input": link["input"], "output": actual[1]})
                        # replace:true: name each old upstream that now feeds nothing.
                        for link in plan["connections"]:
                            old = link.get("replaced")
                            old_node = hou.node(old) if old else None
                            if old_node is not None and not old_node.outputs() \
                                    and old not in orphaned:
                                orphaned.append(old)
                                warnings.append("%s now feeds nothing (replace:true rewired %s input %d)"
                                                % (old, link["to"], link["input"]))

                        step = "laying out and displaying the new nodes"
                        # Preserve the artist's comments and positions on reused nodes.
                        created_ids = {entry["id"] for entry in nodes_created}
                        managed = {nid: node for nid, node in id_to_hou.items() if nid not in existing_nids}
                        for nid in created_ids:
                            node = id_to_hou[nid]
                            node.setComment("SYNAPSE: build_graph")
                            node.setGenericFlag(hou.nodeFlag.DisplayComment, True)

                        # 5. New nodes get a free area. Explicit relayout anchors to
                        # this graph's first reused node, never to another network.
                        movable = managed if relayout else {nid: managed[nid] for nid in created_ids}
                        moving_ids = [nid for nid in sorted_ids if nid in movable]
                        layout_links = [{"from": link["from_id"], "to": link["to_id"], "input": link["input"]}
                                        for link in plan["connections"]]
                        local_positions = _compute_dag_positions(moving_ids, layout_links,
                                                                 orientation=orientation)
                        anchors = [nid for nid in moving_ids if nid not in created_ids]
                        splice_link = next((link for link in plan["connections"]
                                            if link.get("displaced")), None)
                        splice_anchor = hou.node(splice_link["displaced"]) if splice_link else None
                        explicit = None   # nid -> (x, y) when a layout places nodes itself
                        if (not anchors and splice_anchor is not None and local_positions
                                and splice_layout == "inline" and orientation == "vertical"):
                            # P3 inline: the new nodes go in A's column directly
                            # below A; only B's downstream chain (same column
                            # band) moves down to make room. Nothing else moves.
                            splice_target = hou.node(splice_link["to"])
                            new_paths = {node.path() for node in movable.values()}
                            downstream = _downstream_positions(splice_target, new_paths)
                            # R2: room for the text drawn under A and under each
                            # new node (comments + prim path), by _label_lines.
                            inline = _inline_splice_layout(
                                splice_anchor.position(), splice_target.position(),
                                local_positions, downstream,
                                anchor_lines=_node_label_lines(splice_anchor),
                                node_lines={nid: _node_label_lines(movable[nid])
                                            for nid in local_positions})
                            if inline is not None:
                                explicit, shift_plan = inline
                                for path, dx, dy in shift_plan:
                                    node = hou.node(path)
                                    pos = node.position()
                                    node.setPosition(hou.Vector2(pos[0] + dx, pos[1] + dy))
                                    shifted.append({"node": path, "dx": round(dx, 6), "dy": round(dy, 6)})
                        if explicit is not None:
                            ox, oy = 0.0, 0.0
                            splice_applied = "inline"
                        elif anchors:
                            anchor = anchors[0]
                            current, desired = movable[anchor].position(), local_positions[anchor]
                            ox, oy = current[0] - desired[0], current[1] - desired[1]
                        elif splice_anchor is not None and local_positions:
                            # Inserted between existing A -> B: a side column
                            # beside A, not the bottom of the network (whose
                            # wires would run back up behind the whole chain).
                            new_paths = {node.path() for node in movable.values()}
                            others = [child.position() for child in parent_node.children()
                                      if child.path() not in new_paths]
                            ox, oy = _splice_origin(splice_anchor.position(), local_positions, others)
                            splice_applied = "side"
                        else:
                            ox, oy = _free_origin(parent_node, {node.path() for node in movable.values()})
                            # Horizontal roots can extend above the origin; keep
                            # their entire bounding range below existing content.
                            if local_positions:
                                oy -= max(position[1] for position in local_positions.values())
                        for nid, (x, y) in local_positions.items():
                            node = movable[nid]
                            before = node.position()
                            desired = explicit[nid] if explicit is not None else (ox + x, oy + y)
                            if any(abs(before[i] - desired[i]) > 1e-7 for i in (0, 1)):
                                node.setPosition(hou.Vector2(*desired))
                                moved.append(node.path())

                        # Cosmetic sections follow the actual flow axis. A no-op
                        # preserves existing boxes, including the artist's sizing.
                        sections = []
                        if draw_sections and (created_ids or moved):
                            node_ranks = {nid: _SOLARIS_NODE_ORDER.get(
                                str(node_map[nid]["type"]).split("::")[0].lower(), _UNRANKED_RANK)
                                for nid in managed}
                            sections = _apply_section_boxes(parent_node, managed, node_ranks,
                                namespace=id_to_hou[display_node_id].name(), orientation=orientation)
                        elif managed:
                            try:
                                members = set(managed.values())
                                sections = [box.name() for box in parent_node.networkBoxes()
                                            if box.name().startswith("synapse_sec_")
                                            and any(node in members for node in box.nodes())]
                            except Exception:
                                pass

                        # 6. Display flag AFTER layout — now the cook triggered
                        # by setDisplayFlag runs on a fully-laid-out, wired
                        # network with no concurrent layout evaluation.
                        display_hou = id_to_hou[display_node_id]
                        # Never move the display flag onto an existing (artist-owned)
                        # node -- it may already sit upstream of its own downstream
                        # chain (merge -> rendersettings -> rop), and stealing the
                        # flag would blank the viewport/export the artist set up.
                        # Nor onto a node the displayed chain does not reach:
                        # an unconnected or side-branch node would blank the
                        # viewport the artist is looking at.
                        display_allowed = _display_may_move(
                            display_hou, display_before, display_known)
                        if (display_node_id not in existing_nids
                                and display_allowed
                                and hasattr(display_hou, "setDisplayFlag")):
                            try:
                                display_hou.setDisplayFlag(True)
                            except AttributeError:
                                pass  # RopNode — no display flag

                    # G1 badge check after the update mode is restored. Only new
                    # errors fail the operation. Leave shared state for inspection.
                    if badge_check:
                        created_set = {entry["id"] for entry in nodes_created}
                        check_ids = [nid for nid in reversed(sorted_ids)
                                     if nid not in existing_nids]
                        badge_errors, badge_warnings = _cook_and_collect_badges(
                            [id_to_hou[nid] for nid in check_ids])
                        created_paths = {id_to_hou[nid].path() for nid in created_set}
                        # An error inherited from an erroring EXISTING upstream
                        # node is the artist's, not this build's: keep the build
                        # and say where the error comes from.
                        inherited = _inherited_error_nodes(
                            [id_to_hou[nid] for nid in sorted_ids if nid in created_set],
                            created_paths)
                        for p, src in sorted(inherited.items()):
                            badge_report["inherited_errors"].append({"node": p, "from": src})
                            warnings.append("%s inherits an upstream error from %s; build kept"
                                            % (p, src))
                        fatal = [(p, m) for p, m in badge_errors
                                 if p in created_paths and p not in inherited]
                        for p, m in badge_errors:
                            if p not in created_paths:
                                badge_report["errors_on_reused"].append(
                                    {"node": p, "message": m})
                                warnings.append("reused node %s has an error: %s" % (p, m))
                        for p, m in badge_warnings:
                            badge_report["warnings"].append({"node": p, "message": m})
                            warnings.append("%s: %s" % (p, m))
                        if fatal:
                            raise _BadgeFailure(
                                "%d new node(s) showed an error badge after cooking: %s"
                                % (len({p for p, _ in fatal}),
                                   "; ".join("%s: %s" % (p, m) for p, m in fatal)))
                        badge_report["checked"] = True

                    from ..sims import mpm_device
                    device = mpm_device.note_for([id_to_hou[entry["id"]] for entry in nodes_created], hou)
                    if device:
                        warnings.append(device)
                    from .light_kind import note
                    warnings.extend(filter(None, (note(id_to_hou[entry["id"]]) for entry in nodes_created)))

                    # Later layout/display/cook callbacks can change a wire.
                    # Build the success receipt from the final observed sockets,
                    # while a failure still follows the existing undo boundary.
                    connections_made.clear()
                    for link in plan["connections"]:
                        target = id_to_hou[link["to_id"]]
                        try:
                            actual = observed_inputs(target).get(link["input"])
                            desired = (id_to_hou[link["from_id"]].path(), link["output"])
                        except SynapseUserError:
                            raise
                        except Exception as error:
                            raise SynapseUserError(
                                "Cannot verify final connection on %s input %d"
                                % (target.path(), link["input"]),
                                suggestion="Inspect the network; no verified connection is claimed.") from error
                        if actual != desired:
                            raise SynapseUserError(
                                "Final connection readback did not match %s input %d"
                                % (target.path(), link["input"]),
                                suggestion="Inspect the network; no verified connection is claimed.")
                        connections_made.append({"from": actual[0], "to": target.path(),
                                                 "input": link["input"], "output": actual[1]})

            except Exception as build_exc:
                if isinstance(build_exc, _BadgeFailure):
                    raise _badge_failure_error(str(build_exc), False, undo_enabled) from None
                named = _name_the_step(build_exc, step)
                warn_partial(named, "Inspect the partial graph, including any reused nodes.")
                if named is build_exc:
                    raise
                raise named from build_exc

            # B4: a rebuild that reused everything is not a "created" -- saying
            # so is the same lie the duplicate network told, pointed the other
            # way. The status names what actually happened.
            # 'created' when new nodes were made; 'updated' when only pre-existing
            # nodes (reused-by-name or artist-owned 'existing') were touched but
            # a parm or a wire actually moved; 'unchanged' when a rebuild was a
            # genuine no-op. A build that only references existing nodes (an
            # extend that appends nothing new) must never read 'created'.
            display_after, display_after_known = observed_display(parent_node)
            display_changed = (display_before != display_after) if display_known and display_after_known else False
            _touched = (parms_changed or connections_changed or bool(moved) or bool(shifted)
                        or display_changed)
            if nodes_created:
                status = "updated" if nodes_reused else "created"
            elif nodes_reused or existing_nids:
                status = "updated" if _touched else "unchanged"
            else:
                status = "created"
            # Mutate rather than rebind: `warnings` is the enclosing function's
            # list (bound at validate_graph), and rebinding it here would make
            # it local to _on_main and break every earlier read.
            if nodes_reused:
                warnings.append(
                    "reused %d existing node(s) by name+type instead of "
                    "duplicating them" % len(nodes_reused))
            if parms_missed:
                warnings.append(
                    "%d parameter(s) could not be set and were NOT applied (%s) -- "
                    "see parms_missed" % (len(parms_missed), ", ".join(
                        "%s on %s" % (m["parm"], m["node"]) for m in parms_missed[:4])
                        + (", ..." if len(parms_missed) > 4 else "")))

            # G2: frame the network editor on what this build made. After the
            # undo group has closed (selection is not undoable, and a framing
            # failure must never roll back a good build). No-op in hython.
            framed = False
            frame_skipped = "nothing new to frame" if frame else "frame was false"
            if frame and (nodes_created or moved):
                frame_ids = [nid for nid in sorted_ids if nid not in existing_nids
                             and (nid in created_ids or id_to_hou[nid].path() in moved)]
                current = (display_hou if display_node_id not in existing_nids
                           else (id_to_hou[frame_ids[-1]] if frame_ids else None))
                framed, frame_skipped = _frame_if_untouched(
                    parent_node, [id_to_hou[nid] for nid in frame_ids], current)

            unseen = graph_reading.left_out(hou.node(display_after) if display_after else None,
                                            [id_to_hou[made["id"]] for made in nodes_created])
            return {
                "status": status,
                **({"not_in_the_picture": unseen} if unseen else {}),
                "nodes_created": nodes_created,
                "nodes_reused": nodes_reused,
                "existing_nodes": [
                    {"id": nid, "path": id_to_hou[nid].path()}
                    for nid in sorted(existing_nids)
                ],
                "sections": sections,
                "parms_missed": parms_missed,
                "scatter_parameter_corrections": scatter_corrections,
                "connections_made": connections_made,
                "display_node": display_after,
                "display_observed": display_after_known,
                "requested_display_node": display_hou.path(),
                "layout": {"requested": orientation, "applied": bool(movable), "moved": moved,
                           # existing nodes an inline splice moved, with exact offsets
                           "splice_layout": splice_applied,
                           "shifted": shifted,
                           "preserved": [node.path() for nid, node in id_to_hou.items()
                                         if nid not in movable
                                         and node.path() not in {s["node"] for s in shifted}]},
                "verification": {"connections": "verified", "parameters": "partial" if parms_missed else "applied"},
                "topology": topology,
                "merge_points": [id_to_hou[mid].path() for mid in merge_ids],
                "ambiguous_merges": ambiguous_merges,
                "badges": badge_report,
                "framed": framed,
                # why the build left the artist's selection and view alone
                "frame_skipped": None if framed else frame_skipped,
                "display_kept": _display_kept_reason(
                    display_node_id in existing_nids or display_allowed,
                    display_before, display_known),
                "warnings": warnings,
                "dry_run": False,
                **({"parent_resolution": parent_plan.receipt()}
                   if parent_plan.changed else {}),
                **({"noop_parms": noop_parms} if noop_parms else {}),
                **({"orphaned_upstream": orphaned} if orphaned else {}),
            }

        return run_on_main(_on_main, timeout=_SLOW_TIMEOUT, label="solaris_graph:_handle_solaris_build_graph")
