"""
Synapse Node Handler Mixin

Extracted from handlers.py -- contains node creation, deletion, connection,
and network explanation handlers for the SynapseHandler class.
"""

import contextlib
import os
import re
from collections import deque
from typing import Any, Dict, List, Set, Tuple

try:
    import hou
    HOU_AVAILABLE = True
except ImportError:
    HOU_AVAILABLE = False

import logging

from ..core.created_nodes import warn_partial
from ..touched import capture
from ..core.aliases import resolve_param, resolve_param_with_default
from ..core.mtlx_types import MTLX_STANDARD_SURFACE
from ..core.errors import NodeNotFoundError, HoudiniUnavailableError, SynapseUserError
from ..core import request_scope
from .handler_helpers import _HOUDINI_UNAVAILABLE, undo_receipt
from . import deep_hands, locked_hda, wiring
from .node_placement import place_node, placed_here, replace_after_connect

_log = logging.getLogger(__name__)


def _suggest_children(parent_path: str) -> str:
    """List children of a parent path for error enrichment."""
    try:
        parent = hou.node(parent_path)
        if parent and parent.children():
            names = [c.name() for c in parent.children()[:10]]
            return " Children at that path: " + ", ".join(names)
    except Exception:
        pass
    return ""


def _invalid_type_hint(parent_node, node_type: str):
    """The nearest-real-types sentence for a type that is not in
    ``parent_node``'s child category, or None if the catalogue is unreadable."""
    try:
        from ..core.type_alias import no_such_type_hint
        from ..core.type_suggest import live_hint
        category = parent_node.childTypeCategory()
        # NOSUCHLOP (12-07): 'geo', 'stagein', 'rect' on /stage get one fixed
        # "use X" sentence instead of a closest-spelling list.
        return (no_such_type_hint(str(node_type), category)
                or live_hint(str(node_type), category))
    except Exception as exc:  # noqa: BLE001 -- guidance is best-effort; the raw error stands
        _log.debug("create_node: type hint unavailable: %s", exc)
        return None


def _wrong_network_hint(parent_node, node_type: str):
    """The sentence naming the network ``node_type`` belongs in (a shader in
    /stage -> a materiallibrary; a SOP in /stage -> a sopcreate's
    sopnet/create), or None. Only asked after Houdini rejected the type."""
    try:
        category = parent_node.childTypeCategory()
        cat_name = category.name()
        categories = hou.nodeTypeCategories()

        def _exists(name, type_name):
            cat = category if name == cat_name else categories.get(name)
            return cat is not None and hou.nodeType(cat, type_name) is not None

        return locked_hda.wrong_network_hint(
            str(node_type), cat_name, parent_node.path(), _exists)
    except Exception as exc:  # noqa: BLE001 -- guidance is best-effort
        _log.debug("create_node: network hint unavailable: %s", exc)
        return None


def _resolve_type_alias(parent_node, node_type: str):
    """A real type for a near-miss name in ``parent_node``'s child category,
    or None. Only called after Houdini rejected ``node_type``."""
    try:
        from ..core.type_alias import resolve
        category = parent_node.childTypeCategory()
        return resolve(str(node_type),
                       lambda candidate: hou.nodeType(category, candidate) is not None,
                       category=category)
    except Exception as exc:  # noqa: BLE001 -- repair is best-effort; the hint path stands
        _log.debug("create_node: type alias unavailable: %s", exc)
        return None


def _check_request_scope(payload: Dict, node, action: str) -> None:
    """When ``payload`` carries a panel request record (core/request_scope.py),
    refuse unless that record is still open and covers the RESOLVED
    ``node.path()``. A call without a record is not checked here."""
    if not isinstance(payload, dict) or request_scope.SCOPE_ARG not in payload:
        return
    scope = request_scope.for_token(payload.get(request_scope.SCOPE_ARG))
    resolved = node.path()
    if scope is None:
        raise SynapseUserError(
            "Nothing was done to %s: the request that sent this %s has ended."
            % (resolved, action),
            suggestion="Ask again in a new request.")
    if not scope.covers(resolved):
        raise SynapseUserError(
            "%s is not on this request's record of created nodes, so SYNAPSE will not %s it. "
            "Nothing was changed; the artist can %s it in Houdini."
            % (resolved, action, action))


def _wire_refused(source, target, index) -> str:
    """Put in front of Houdini's "Invalid input": the two nodes and the likely cause."""
    text = "Couldn't wire %s into input %d of %s." % (source.path(), index, target.path())
    try:
        here, there = source.parent().path(), target.parent().path()
        most = target.type().maxNumInputs()
        if isinstance(here, str) and isinstance(there, str) and here != there:
            text += " They are in different networks (%s and %s): a wire joins two nodes in one network." % (here, there)
        elif isinstance(most, int) and index >= most:
            text += (" %s takes no inputs." % target.path() if most == 0 else
                     " %s has inputs 0 to %d." % (target.path(), most - 1))
    except Exception as err:  # noqa: BLE001 -- the cause is extra; the refusal stands
        _log.debug("connect: cause unreadable: %s", err)
    return text + " Nothing was wired."


#: Cameras and lights of /obj. The stage's renderer doesn't see them unless they are imported.
_OBJECT_VIEW = re.compile(r"(?:cam|vrcam|stereocam\w*|hlight|envlight|ambient|indirectlight|distantlight)(?:::.*)?\Z")


def _keep_to_the_stage(parent_node, node_type: str, scope) -> None:
    """Refuse a camera or light in /obj, once, when the scene is on /stage and the artist didn't say /obj.

    A local model reaches for /obj by habit, and then the render looks through another camera."""
    if scope is None or not scope.stage_first or parent_node.path().split("/")[1] != "obj" or not _OBJECT_VIEW.match(node_type):
        return
    stage = hou.node("/stage")
    if stage is None or parent_node.childTypeCategory().name() != "Object" or stage.displayNode() is None:
        return
    scope.stage_first = False
    camera = "cam" in node_type
    raise SynapseUserError(
        "Nothing was made: this scene is rendered from /stage, and a %s in /obj isn't in that picture." % ("camera" if camera else "light"),
        suggestion="Make it on the stage with synapse_place_%s." % ("camera" if camera else "light"))


class NodeHandlerMixin:
    """Mixin providing node creation, deletion, and connection handlers."""

    def _handle_create_node(self, payload: Dict) -> Dict:
        """Handle create_node command."""
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()

        parent = resolve_param(payload, "parent")
        node_type = resolve_param(payload, "type")
        name = resolve_param(payload, "name", required=False)
        contents = resolve_param(payload, "contents", required=False)

        from .main_thread import run_on_main

        def _on_main():
            parent_node, why = deep_hands.lookup(hou, parent)
            if parent_node is None:
                hint = _suggest_children(os.path.dirname(parent))
                raise deep_hands.missing(parent, why, suggestion=hint.strip() if hint else "")
            if contents:
                return self._collapse(payload, parent_node, node_type, name, contents)

            # A locked asset as the parent: build in its editable network, or
            # unlock it (inside the undo group below), or refuse with the
            # editable networks named -- before anything is created.
            plan = locked_hda.plan_parent(
                parent_node, scope=request_scope.from_payload(payload))
            parent_node = plan.node
            _keep_to_the_stage(parent_node, str(node_type), request_scope.from_payload(payload))

            # W5-UNDO: wrap every mutation in ONE undo group so a single artist
            # Ctrl+Z reverses the whole create (the node plus any materiallibrary
            # MaterialX scaffold). Grouping only — NOT rollback: an exception
            # mid-block leaves the partial network for the artist to undo
            # deliberately. Matches the handlers_cops/_usd/_material/batch/execute
            # inline-wrap pattern; the non-mutating parent lookup stays outside.
            # A failure before anything is created re-locks an asset this
            # call unlocked (locked_hda.ParentPlan.relock_on_failure).
            with hou.undos.group("synapse_node_create"),                     plan.relock_on_failure() as relock:
                plan.apply()
                created_type = node_type
                try:
                    if name:
                        new_node = parent_node.createNode(created_type, name)
                    else:
                        new_node = parent_node.createNode(created_type)
                except Exception as exc:
                    if locked_hda.is_locked_asset_error(exc):
                        raise locked_hda.enrich_locked_error(parent_node, exc) from exc
                    # TYPEHINT (10/1): a bare "Invalid node type name" let the
                    # model guess fifteen spellings in a row. Answer with the
                    # closest real types in this network's category instead.
                    if "invalid node type" not in str(exc).lower():
                        raise
                    # TYPEALIAS (12-06): a near miss such as 'lop_camera' or
                    # 'usd_cam' is repaired here instead of costing a model round.
                    resolved = _resolve_type_alias(parent_node, created_type)
                    if resolved is None:
                        hint = (_wrong_network_hint(parent_node, created_type)
                                or _invalid_type_hint(parent_node, created_type))
                        if hint is None:
                            raise
                        raise ValueError(hint) from exc
                    created_type = resolved
                    if name:
                        new_node = parent_node.createNode(created_type, name)
                    else:
                        new_node = parent_node.createNode(created_type)

                relock.touched()   # a node now exists inside: never re-lock
                scope, placed = request_scope.from_payload(payload), {}
                try:
                    if (scope is not None and scope.any_place and not scope.created()
                            and wiring.is_the_one_asked_for(created_type, scope.asked_for)):
                        placed = wiring.into_view(new_node)
                    place_node(new_node)
                except Exception as exc:
                    warn_partial(exc, "%s was made." % new_node.path())
                    raise

                result = {
                    "path": new_node.path(),
                    "type": created_type,
                    "name": new_node.name(),
                }
                if plan.changed:
                    result["parent_resolution"] = plan.receipt()
                if created_type != node_type:
                    from ..core.type_alias import resolution_note
                    result["type_requested"] = node_type
                    result["note"] = resolution_note(node_type, created_type)

                if created_type == "materiallibrary":
                    # Nothing is put inside: an extra shader would be a material
                    # nobody asked for on the artist's stage.
                    result["contents"] = (
                        "Empty. For a material, create a %s node in it, named as the material."
                        % MTLX_STANDARD_SURFACE)

                # Track node in session (logging handled by generic executor in handle())
                bridge = self._get_bridge()  # type: ignore[attr-defined]
                if bridge and self._session_id:  # type: ignore[attr-defined]
                    session = bridge.get_session(self._session_id)  # type: ignore[attr-defined]
                    if session:
                        session.nodes_created.append(new_node.path())

                capture.made(new_node, "create_node", hou)

            from ..sims import mpm_device
            device = mpm_device.note_for([new_node], hou)
            if device:
                result["simulation_warning"] = device
            from .light_kind import note
            light = note(new_node)
            if light:
                result["light_is"] = light
            result.update(placed or wiring.not_in_view(new_node))
            # TRUST-2: the receipt names the group above; it never opens one.
            result.update(undo_receipt("synapse_node_create"))
            return result

        return run_on_main(_on_main, label="node:_handle_create_node")

    def _collapse(self, payload: Dict, parent_node, node_type, name, contents) -> Dict:
        """create_node with ``contents``: put existing nodes in a new subnet."""
        from . import collapse
        if str(node_type).split("::")[0] != "subnet":
            raise ValueError("Nothing was changed. contents only works with type 'subnet', not %r."
                             % node_type)
        nodes = collapse.resolve(hou.node, parent_node, contents, hou.selectedNodes)
        collapse.refuse_materials(nodes)
        home = nodes[0].parent()
        scope = request_scope.from_payload(payload)
        if name:
            # A taken name would be changed by Houdini. A name this request used
            # before is refused too: the delete rule goes by path, and this
            # subnet holds the artist's nodes.
            path = "%s/%s" % (home.path().rstrip("/"), name)
            if home.node(name) is not None or (scope is not None and scope.covers(path)):
                raise ValueError("Nothing was changed. The name %r is taken in %s; pick another."
                                 % (name, home.path()))
        plan = locked_hda.plan_parent(home, allow_redirect=False, scope=scope)
        with hou.undos.group("synapse_collapse_to_subnet"), plan.relock_on_failure() as relock:
            plan.apply()
            relock.touched()
            result = collapse.collapse(nodes, name, hou.node)
        result.update(undo_receipt("synapse_collapse_to_subnet"))
        return result

    def _handle_delete_node(self, payload: Dict) -> Dict:
        """Handle delete_node command."""
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()

        node_path = resolve_param(payload, "node")

        from .main_thread import run_on_main

        def _on_main():
            node = deep_hands.need(hou, node_path)
            # The panel worker's delete carries its request record: the node
            # Houdini resolved must be one that request created.
            _check_request_scope(payload, node, "delete")

            node_name = node.name()
            # W5-UNDO: one undo group around the destroy so a single Ctrl+Z
            # restores it. Grouping only, not rollback (see create handler).
            with hou.undos.group("synapse_node_delete"):
                node.destroy()

            return {"deleted": node_path, "name": node_name,
                    **undo_receipt("synapse_node_delete")}

        return run_on_main(_on_main, label="node:_handle_delete_node")

    def _handle_connect_nodes(self, payload: Dict) -> Dict:
        """Handle connect_nodes command."""
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()

        source_path = resolve_param(payload, "source")
        target_path = resolve_param(payload, "target")
        source_output = resolve_param_with_default(payload, "source_output", 0)
        target_input = resolve_param_with_default(payload, "target_input", 0)

        from .main_thread import run_on_main

        def _on_main():
            notes: List[str] = []
            source_node, source_why = deep_hands.lookup(hou, source_path)
            target_node, target_why = deep_hands.lookup(hou, target_path)
            # A node built through a SOP Create redirect lives in its editable
            # network; a model may still name it one level up.
            if source_node is None:
                source_node, note = locked_hda.resolve_moved_path(hou, source_path)
                if note:
                    notes.append(note)
            if target_node is None:
                target_node, note = locked_hda.resolve_moved_path(hou, target_path)
                if note:
                    notes.append(note)

            if source_node is None:
                raise deep_hands.missing(source_path, source_why)
            if target_node is None:
                raise deep_hands.missing(target_path, target_why)

            # The wire is authored in the target's network. Inside a locked
            # asset that network needs an unlock (or the refusal says why not).
            plan = None
            network = None
            try:
                network = target_node.parent()
            except Exception:  # noqa: BLE001 -- root-level node: no network to check
                network = None
            if network is not None:
                plan = locked_hda.plan_parent(
                    network, allow_redirect=False,
                    scope=request_scope.from_payload(payload))

            # W5-UNDO: one undo group around the wire so a single Ctrl+Z removes
            # it. Grouping only, not rollback (see create handler).
            with hou.undos.group("synapse_node_connect"),                     (plan.relock_on_failure() if plan is not None
                     else contextlib.nullcontext()):
                index = wiring.input_index(target_node, target_input)
                out_index = wiring.output_index(source_node, source_output)
                replaced = wiring.source_at(target_node, index)
                on_display = wiring.watch(target_node)
                scope = request_scope.from_payload(payload)
                ours = (lambda n: scope.covers(n.path())) if scope is not None else placed_here
                kept = wiring.scene_kept(source_node, target_node, index, ours)
                if plan is not None:
                    plan.apply()
                before = wiring.input_paths(target_node)
                try:
                    target_node.setInput(index, source_node, out_index)
                except Exception as exc:
                    # setInput failed: nothing was wired, so an asset this
                    # call unlocked is re-locked on the way out.
                    if locked_hda.is_locked_asset_error(exc):
                        raise locked_hda.enrich_locked_error(target_node, exc) from exc
                    exc.synapse_cause = _wire_refused(source_node, target_node, index)
                    raise
                index = wiring.kept_at(source_node, target_node, index, before)
                if kept:
                    kept[0].setInput(0, kept[1], kept[2])
                replace_after_connect(source_node, target_node,
                                      scope.covers if scope is not None else None)
                display = wiring.follow(on_display, target_node, ours)

            result = {
                "source": source_path,
                "target": target_path,
                "source_output": out_index,
                "target_input": index,
                **wiring.input_facts(target_node, index),
                **({"replaced": replaced}
                   if replaced not in (None, source_node.path()) and not kept else {}),
                **({"kept": "%s fed this input, and nothing fed %s, so it was wired into %s: it still reaches %s."
                            % (kept[1].path(), kept[0].path(), kept[0].path(), target_node.path())} if kept else {}),
                **display,
                **undo_receipt("synapse_node_connect"),
            }
            upstream = getattr(source_node, "inputAncestors", None)
            inserted = callable(upstream) and result.get("replaced") in [n.path() for n in upstream()]
            if "replaced" in result and "target_input" not in payload and not inserted:
                # The caller named no input. Say what that cost.
                result["warning"] = (
                    "No target_input was given, so input %d was used, and it was taken: %s no longer feeds %s "
                    "there. To keep both, wire each into its own input." % (index, replaced, target_path))
            elif resolve_param(payload, "target_input", required=False) is None:
                unnamed = wiring.unnamed_input_note(target_node)
                if unnamed:
                    result["warning"] = unnamed
            if notes or (plan is not None and plan.changed):
                wired_in = network.path() if network is not None else ""
                resolution = {"source_used": source_node.path(),
                              "target_used": target_node.path(),
                              "network": wired_in,
                              "notes": notes}
                if plan is not None and plan.unlock is not None:
                    resolution["unlocked"] = plan.unlock.path()
                    notes.append(plan.note)
                result["parent_resolution"] = resolution
            return result

        return run_on_main(_on_main, label="node:_handle_connect_nodes")

    def _handle_set_flags(self, payload: Dict) -> Dict:
        """Set node flags: display, render, bypass, template.

        Reached through set_parm's ``flags`` argument ({"display": true, ...})
        so the short tool roster needs no extra tool. Every flag is written in
        ONE undo group and read back; a flag the node does not have (a LOP has
        no render flag) is refused before anything is written."""
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()

        node_path = resolve_param(payload, "node")
        flags = payload.get("flags")
        if not isinstance(flags, dict) or not flags:
            raise ValueError(
                "flags must be an object such as {\"display\": true}; "
                "names: " + ", ".join(sorted(_FLAG_METHODS)))
        unknown = sorted(k for k in flags if k not in _FLAG_METHODS)
        if unknown:
            raise ValueError(
                "Unknown flag(s): %s. Use: %s. Nothing was written."
                % (", ".join(unknown), ", ".join(sorted(_FLAG_METHODS))))
        bad = sorted(k for k, v in flags.items() if not isinstance(v, bool))
        if bad:
            raise ValueError("Flag values must be true or false: %s. Nothing "
                             "was written." % ", ".join(bad))

        from .main_thread import run_on_main

        def _on_main():
            node = deep_hands.need(hou, node_path)
            access = {name: _flag_access(node, name) for name in flags}
            missing = sorted(name for name, acc in access.items() if acc is None)
            if missing:
                raise ValueError(
                    "%s has no writable %s flag. Nothing was written."
                    % (node_path, " or ".join(missing)))
            scope, gone = request_scope.from_payload(payload), {}
            if flags.get("display") is True and scope is not None and scope.covers(node.path()):
                hidden = None if scope.view_may_move else wiring.hides(node)
                if hidden:
                    raise SynapseUserError(hidden)
                gone = wiring.no_longer_shown(node)
            with hou.undos.group("synapse_set_flags"):
                for name in sorted(flags):
                    try:
                        access[name][0](flags[name])
                    except Exception as exc:
                        error = exc
                        if locked_hda.is_locked_asset_error(exc):
                            error = locked_hda.enrich_locked_error(node, exc)
                            error.__cause__ = exc
                        if name != min(flags):      # an earlier flag took
                            warn_partial(error)
                        raise error
            observed = {name: bool(access[name][1]()) for name in sorted(flags)}
            result = {"node": node.path(), "flags": observed, **gone,
                      **undo_receipt("synapse_set_flags")}
            mismatch = sorted(n for n in observed if observed[n] != flags[n])
            if mismatch:
                result["mismatch"] = mismatch
            return result

        return run_on_main(_on_main, label="node:_handle_set_flags")

    def _handle_network_explain(self, payload: Dict) -> Dict:
        """Walk a Houdini node network and produce a structured explanation.

        Traverses children in data-flow order, detects common workflow
        patterns, identifies non-default parameters, and optionally suggests
        parameters to promote for HDA interfaces.

        Locked-HDA internals (Solaris compound LOPs like componentoutput
        carry 90+ machinery nodes) are not descended into by default; the
        compound node is annotated with is_locked_hda / internal_node_count /
        edit_entry_points instead. Pass include_locked_internals=True to
        traverse inside them.
        """
        if not HOU_AVAILABLE:
            raise HoudiniUnavailableError()

        root_path = resolve_param(payload, "node")
        depth = resolve_param_with_default(payload, "depth", 2)
        depth = min(int(depth), 5)
        detail_level = resolve_param_with_default(payload, "detail_level", "standard")
        include_parameters = resolve_param_with_default(payload, "include_parameters", True)
        include_expressions = resolve_param_with_default(payload, "include_expressions", False)
        include_locked_internals = resolve_param_with_default(
            payload, "include_locked_internals", False
        )
        output_format = resolve_param_with_default(payload, "format", "structured")

        from .main_thread import run_on_main

        def _on_main():
            root = deep_hands.need(hou, root_path)

            # Collect all nodes with depth-limited traversal
            all_nodes = _collect_nodes(
                root, depth, descend_locked=include_locked_internals
            )

            if not all_nodes:
                return {
                    "status": "ok",
                    "overview": f"Network at {root_path} is empty -- no child nodes found.",
                    "node_count": 0,
                    "data_flow": [],
                    "patterns_detected": [],
                    "complexity": "simple",
                    "suggested_hda_interface": [],
                }

            # Build adjacency and topological sort
            sorted_nodes = _topo_sort(all_nodes)

            # Build per-node info
            data_flow: List[Dict[str, Any]] = []
            type_names: Set[str] = set()
            hda_suggestions: List[Dict[str, Any]] = []

            for n in sorted_nodes:
                type_name = n.type().name()
                type_label = n.type().description()
                type_names.add(type_name)

                inputs_from: List[str] = []
                for inp in n.inputs():
                    if inp is not None:
                        inputs_from.append(inp.name())
                outputs_to: List[str] = []
                for out in n.outputs():
                    if out is not None:
                        outputs_to.append(out.name())

                entry: Dict[str, Any] = {
                    "node": n.name(),
                    "path": n.path(),
                    "type": type_name,
                    "type_label": type_label,
                    "role": _infer_role(type_name, type_label),
                    "inputs_from": sorted(inputs_from),
                    "outputs_to": sorted(outputs_to),
                }

                if _is_locked_hda(n):
                    entry["is_locked_hda"] = True
                    try:
                        entry["internal_node_count"] = len(n.allSubChildren())
                    except Exception:
                        pass
                    entry_points: List[str] = []
                    for rel in _COMPOUND_ENTRY_POINTS.get(type_name, ()):
                        try:
                            sub = n.node(rel)
                        except Exception:
                            sub = None
                        if sub is not None:
                            entry_points.append(sub.path())
                    if entry_points:
                        entry["edit_entry_points"] = entry_points

                if include_parameters and detail_level != "summary":
                    key_params, expressions = _get_non_default_params(
                        n, include_expressions
                    )
                    entry["key_params"] = key_params
                    if include_expressions and expressions:
                        entry["expressions"] = expressions

                    # Suggest interesting parms for HDA interface
                    for parm_name, parm_val in sorted(key_params.items()):
                        hda_suggestions.append({
                            "node": n.name(),
                            "parm": parm_name,
                            "label": parm_name.replace("_", " ").title(),
                            "reason": f"Non-default value ({parm_val})",
                        })

                if detail_level == "detailed":
                    entry["input_count"] = len(inputs_from)
                    entry["output_count"] = len(outputs_to)
                    # Check for subnets
                    try:
                        children = n.children()
                        if children:
                            entry["has_children"] = True
                            entry["child_count"] = len(children)
                    except Exception:
                        pass

                data_flow.append(entry)

            # Pattern detection
            patterns = _detect_patterns(type_names)

            # Complexity rating
            node_count = len(all_nodes)
            has_subnets = any(
                e.get("has_children") for e in data_flow
            )
            if node_count <= 5 and not has_subnets:
                complexity = "simple"
            elif node_count <= 15:
                complexity = "moderate"
            else:
                complexity = "complex"

            # Generate overview text
            overview = _generate_overview(
                root_path, data_flow, patterns, node_count
            )

            result: Dict[str, Any] = {
                "status": "ok",
                "overview": overview,
                "node_count": node_count,
                "data_flow": data_flow,
                "patterns_detected": sorted(patterns),
                "complexity": complexity,
                "suggested_hda_interface": hda_suggestions,
            }

            # Format conversion
            if output_format == "prose":
                return _format_prose(result)
            elif output_format == "help_card":
                return _format_help_card(result)

            return result

        return run_on_main(_on_main, label="node:_handle_network_explain")


# =============================================================================
# Network Explain Helpers
# =============================================================================

# Workflow pattern signatures — lightweight matching on node type names
_NETWORK_PATTERNS: Dict[str, Dict[str, Any]] = {
    "scatter_workflow": {
        "signature": {"scatter", "copytopoints"},
        "description": "Distributes copies of geometry across a surface",
    },
    "simulation_setup": {
        "signature": {"dopnet", "solver"},
        "description": "Dynamic simulation network",
    },
    "terrain_generation": {
        "signature": {"heightfield_noise", "heightfield_erode"},
        "description": "Procedural terrain with erosion",
    },
    "usd_stage_assembly": {
        "signature": {"sublayer", "merge"},
        "description": "USD/Solaris stage construction",
    },
    "deformation_chain": {
        "signature": {"mountain", "bend", "twist"},
        "description": "Geometry deformation pipeline",
    },
    "material_assignment": {
        "signature": {"materiallibrary", "assignmaterial"},
        "description": "Material creation and assignment",
    },
    "vdb_workflow": {
        "signature": {"vdbfrompolygons", "vdbsmooth"},
        "description": "Volume/VDB processing pipeline",
    },
    "particle_system": {
        "signature": {"popnet", "popsolver"},
        "description": "Particle simulation system",
    },
}


# set_parm's ``flags`` argument: flag name -> (hou.nodeFlag member, the
# per-class setter, the per-class reader). The generic pair
# (setGenericFlag / isGenericFlagSet, gated by isFlagWritable) is on
# hou.OpNode in the 22.0.400 symbol table; the per-class methods are not
# (hou.OpNode.setDisplayFlag / .bypass are absent; SopNode, LopNode, TopNode
# carry them), so they are only the fallback.
_FLAG_METHODS: Dict[str, Tuple[str, str, str]] = {
    "display": ("Display", "setDisplayFlag", "isDisplayFlagSet"),
    "render": ("Render", "setRenderFlag", "isRenderFlagSet"),
    "bypass": ("Bypass", "bypass", "isBypassed"),
    "template": ("Template", "setTemplateFlag", "isTemplateFlagSet"),
}


def _flag_access(node, name: str):
    """``(set(value), read())`` for flag ``name`` on ``node``, or None when the
    node has no writable flag of that name."""
    member, setter_name, reader_name = _FLAG_METHODS[name]
    flag = getattr(getattr(hou, "nodeFlag", None), member, None)
    writable = getattr(node, "isFlagWritable", None)
    generic_set = getattr(node, "setGenericFlag", None)
    generic_get = getattr(node, "isGenericFlagSet", None)
    if flag is not None and callable(writable) and callable(generic_set)             and callable(generic_get):
        try:
            if writable(flag) is True:
                return (lambda value: generic_set(flag, value),
                        lambda: generic_get(flag))
        except Exception as exc:  # noqa: BLE001 -- fall back to the class methods
            _log.debug("set_flags: generic flag check failed: %s", exc)
    setter = getattr(node, setter_name, None)
    reader = getattr(node, reader_name, None)
    if callable(setter) and callable(reader):
        return setter, reader
    return None


# One source of truth for locked assets lives in locked_hda.py; these names
# stay importable from here (network_explain and its tests use them).
_COMPOUND_ENTRY_POINTS = locked_hda.COMPOUND_ENTRY_POINTS
_is_locked_hda = locked_hda.is_locked_hda


def _collect_nodes(root, max_depth: int, descend_locked: bool = False) -> list:
    """Collect child nodes up to max_depth levels deep.

    Locked-HDA nodes are collected but their internals are not descended
    into unless descend_locked=True -- the caller annotates them with their
    sanctioned edit entry points instead (_COMPOUND_ENTRY_POINTS).
    """
    result: list = []
    queue: deque = deque()
    # (node, current_depth)
    for child in root.children():
        queue.append((child, 1))
    while queue:
        node, d = queue.popleft()
        result.append(node)
        if d < max_depth:
            if not descend_locked and _is_locked_hda(node):
                continue
            try:
                for child in node.children():
                    queue.append((child, d + 1))
            except Exception:
                pass
    return result


def _topo_sort(nodes: list) -> list:
    """Topological sort of nodes by input connections.

    Nodes with no inputs come first (sources), then downstream consumers.
    Falls back to name-sorted order for nodes at the same depth.
    """
    node_set = set(id(n) for n in nodes)
    # Map id -> node for quick lookup
    id_to_node: Dict[int, Any] = {id(n): n for n in nodes}
    # in-degree per node (only counting edges within our node set)
    in_degree: Dict[int, int] = {id(n): 0 for n in nodes}
    # adjacency: id -> list of downstream ids
    adj: Dict[int, List[int]] = {id(n): [] for n in nodes}

    for n in nodes:
        for inp in n.inputs():
            if inp is not None and id(inp) in node_set:
                in_degree[id(n)] += 1
                adj[id(inp)].append(id(n))

    # Kahn's algorithm with deterministic tie-breaking by name
    queue: list = sorted(
        [n for n in nodes if in_degree[id(n)] == 0],
        key=lambda n: n.name(),
    )
    result: list = []
    while queue:
        node = queue.pop(0)
        result.append(node)
        for nid in sorted(adj[id(node)], key=lambda x: id_to_node[x].name()):
            in_degree[nid] -= 1
            if in_degree[nid] == 0:
                queue.append(id_to_node[nid])
        # Keep queue sorted for determinism
        queue.sort(key=lambda n: n.name())

    # Append any remaining nodes (cycles) sorted by name
    remaining = [n for n in nodes if n not in result]
    remaining.sort(key=lambda n: n.name())
    result.extend(remaining)

    return result


def _get_non_default_params(
    node, include_expressions: bool
) -> Tuple[Dict[str, Any], Dict[str, str]]:
    """Return (non_default_params, expressions) for a node.

    Compares each parameter's current value to its template default.
    """
    key_params: Dict[str, Any] = {}
    expressions: Dict[str, str] = {}

    try:
        parms = node.parms()
    except Exception:
        return key_params, expressions

    for parm in parms:
        try:
            template = parm.parmTemplate()
            # Skip invisible/folder parms
            parm_type_name = template.type().name() if hasattr(template.type(), 'name') else str(template.type())
            if "Folder" in parm_type_name or "Separator" in parm_type_name:
                continue

            # C1-F3: `parm.eval()` SEGFAULTS hython 22.0.368 (rc=139) on Solaris
            # material-assignment LOPs - reproducibly, on karma_user_guide.hip,
            # the largest scene SideFX ships. It dies evaluating matspecpath1 /
            # bindname1, where eval() resolves a path against the composed stage.
            #
            # A try/except cannot help: a segfault takes the process, it does not
            # raise. The evaluation itself has to be avoided.
            #
            # rawValue() returns the AUTHORED string without evaluating
            # expressions or resolving paths (verified on hou.Parm, 22.0.368,
            # with a negative control). For this function's purpose - "what did
            # the artist change from default" - the authored value is arguably
            # the more correct answer, and expressions are already reported
            # separately below via include_expressions.
            if "String" in parm_type_name:
                current = parm.rawValue()
            else:
                current = parm.eval()
            defaults = template.defaultValue()

            # defaultValue() returns a tuple for most types
            if isinstance(defaults, tuple) and len(defaults) > 0:
                default_val = defaults[0]
            else:
                default_val = defaults

            if current != default_val:
                key_params[parm.name()] = current

            if include_expressions:
                try:
                    expr = parm.expression()
                    if expr:
                        expressions[parm.name()] = expr
                except Exception:
                    pass
        except Exception:
            continue

    return key_params, expressions


def _infer_role(type_name: str, type_label: str) -> str:
    """Generate a brief role description from node type info."""
    # Use the human-readable label as a base
    if type_label:
        return f"Creates {type_label.lower()} output"
    return f"Processes data ({type_name})"


def _detect_patterns(type_names: Set[str]) -> List[str]:
    """Detect workflow patterns from the set of node type names."""
    detected: List[str] = []
    lower_names = {t.lower() for t in type_names}
    for pattern_name, info in sorted(_NETWORK_PATTERNS.items()):
        sig = info["signature"]
        if sig.issubset(lower_names):
            detected.append(pattern_name)
    return detected


def _generate_overview(
    root_path: str,
    data_flow: List[Dict[str, Any]],
    patterns: List[str],
    node_count: int,
) -> str:
    """Generate a human-readable overview of the network."""
    parts: List[str] = []
    parts.append(f"Network at {root_path} contains {node_count} node(s).")

    if patterns:
        descs = []
        for p in patterns:
            info = _NETWORK_PATTERNS.get(p)
            if info:
                descs.append(info["description"].lower())
        if descs:
            parts.append("Detected patterns: " + ", ".join(descs) + ".")

    # Describe data flow briefly
    if data_flow:
        sources = [e["node"] for e in data_flow if not e.get("inputs_from")]
        sinks = [e["node"] for e in data_flow if not e.get("outputs_to")]
        if sources:
            parts.append("Sources: " + ", ".join(sources) + ".")
        if sinks:
            parts.append("Outputs: " + ", ".join(sinks) + ".")

    return " ".join(parts)


def _format_prose(result: Dict[str, Any]) -> Dict[str, Any]:
    """Convert structured result to prose format."""
    lines: List[str] = [result["overview"], ""]

    for entry in result["data_flow"]:
        line = f"{entry['node']} ({entry['type_label']})"
        if entry.get("inputs_from"):
            line += f" takes input from {', '.join(entry['inputs_from'])}"
        if entry.get("outputs_to"):
            line += f" and feeds into {', '.join(entry['outputs_to'])}"
        line += "."
        if entry.get("key_params"):
            params_str = ", ".join(
                f"{k}={v}" for k, v in sorted(entry["key_params"].items())
            )
            line += f" Key settings: {params_str}."
        lines.append(line)

    if result["patterns_detected"]:
        lines.append("")
        lines.append(
            "This network uses: "
            + ", ".join(result["patterns_detected"])
            + "."
        )

    return {
        "status": "ok",
        "format": "prose",
        "text": "\n".join(lines),
        "node_count": result["node_count"],
        "patterns_detected": result["patterns_detected"],
        "complexity": result["complexity"],
    }


def _format_help_card(result: Dict[str, Any]) -> Dict[str, Any]:
    """Convert structured result to Houdini wiki markup for HDA help."""
    lines: List[str] = [
        "= Network Overview =",
        "",
        result["overview"],
        "",
        "== Data Flow ==",
        "",
    ]

    for entry in result["data_flow"]:
        lines.append(f"::{entry['node']}:")
        lines.append(f"    Type: {entry['type_label']} (`{entry['type']}`)")
        if entry.get("inputs_from"):
            lines.append(f"    Inputs: {', '.join(entry['inputs_from'])}")
        if entry.get("outputs_to"):
            lines.append(f"    Outputs: {', '.join(entry['outputs_to'])}")
        if entry.get("key_params"):
            for k, v in sorted(entry["key_params"].items()):
                lines.append(f"    - `{k}`: {v}")
        lines.append("")

    if result["patterns_detected"]:
        lines.append("== Detected Patterns ==")
        lines.append("")
        for p in result["patterns_detected"]:
            info = _NETWORK_PATTERNS.get(p, {})
            lines.append(f"* *{p}*: {info.get('description', '')}")
        lines.append("")

    if result["suggested_hda_interface"]:
        lines.append("== Suggested HDA Parameters ==")
        lines.append("")
        for s in result["suggested_hda_interface"]:
            lines.append(f"* `{s['node']}/{s['parm']}` -- {s['reason']}")
        lines.append("")

    return {
        "status": "ok",
        "format": "help_card",
        "text": "\n".join(lines),
        "node_count": result["node_count"],
        "patterns_detected": result["patterns_detected"],
        "complexity": result["complexity"],
    }
