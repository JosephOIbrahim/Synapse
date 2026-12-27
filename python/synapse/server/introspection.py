"""
Synapse Scene Introspection

Shared infrastructure for the three inspect tools:
  - inspect_selection  (Phase 1.1)
  - inspect_scene      (Phase 1.2)
  - inspect_node_detail (Phase 1.3)

Runs inside Houdini — assumes ``hou`` is importable.
"""

import json
import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

try:
    import hou
except ImportError:
    hou = None  # type: ignore[assignment]

try:
    from .parm_authored import raw_string
    from .parm_write import choice
except ImportError:  # loaded by file path, outside the package (tests do)
    from synapse.server.parm_authored import raw_string
    from synapse.server.parm_write import choice

try:
    from . import apex_graph as _apex_graph
except ImportError:  # loaded by file path, outside the package (tests do)
    from synapse.server import apex_graph as _apex_graph

try:
    from . import locked_hda as _locked_hda
except ImportError:  # loaded by file path, outside the package (tests do)
    from synapse.server import locked_hda as _locked_hda

try:
    from . import deep_look as _deep_look, deep_path as _deep_path, lost_files as _lost_files, shader_read as _shader_read
except ImportError:  # loaded by file path, outside the package (tests do)
    from synapse.server import deep_look as _deep_look, deep_path as _deep_path, lost_files as _lost_files, shader_read as _shader_read


# C1-F10: a hard ceiling on input-graph traversal depth. The depth argument is
# agent-supplied and was clamped nowhere, over what was 2^depth growth. The
# sibling network_explain clamps at 5; this matches it deliberately rather than
# picking a new number.
DEPTH_CAP = 5

# R-020 (OBSERVER-4): inspect_scene's walk was bounded only by max_depth — one
# dict per node with no ceiling — so a wide/deep manager returned an unbounded
# payload (the C1 measurement walked 25,850 nodes). The ceilings below bound
# what is RETURNED; past them the walk keeps COUNTING (integers only), so
# overview.node_count/contexts stay true on a degraded read and the omission is
# stamped (truncated / omitted_count / node_ceiling) instead of a capped tree
# being presented as the whole scene.
SCENE_NODE_CAP = 5_000          # records materialised into network_tree
SCENE_TOKEN_BUDGET = 200_000    # len(json.dumps(payload)) // 4 ceiling
SCENE_VISIT_CAP = 100_000       # nodes touched by the count-only walk
SCENE_ISSUE_CAP = 200           # issues records returned
SCENE_NOTE_CAP = 200            # sticky-note records returned

# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def _node_basic(node) -> Dict[str, Any]:
    """Identity, own category, and separately observed child category.

    The child category is advisory: the category the node type reports, not a
    creation permission.
    """
    from synapse.server.selection_snapshot import child_category_fact
    return {
        "path": node.path(),
        "name": node.name(),
        "type": node.type().name(),
        "category": node.type().category().name(),
        "child_category": child_category_fact(node),
    }


def _modified_parms(node) -> Dict[str, Any]:
    """Return parms whose current value differs from the default.

    Compares the read value against ``parm.parmTemplate().defaultValue()``.
    Tuple parms (e.g. translate) are returned as lists.
    """
    changed: Dict[str, Any] = {}
    for parm in node.parms():
        try:
            tmpl = parm.parmTemplate()
            defaults = tmpl.defaultValue()
            # hou.Parm read — NOT Python's eval()
            val = parm.eval()  # noqa: S307

            # defaultValue() returns a tuple for scalars too — unwrap
            if isinstance(defaults, tuple) and len(defaults) == 1:
                default = defaults[0]
            else:
                default = defaults

            if val != default:
                changed[parm.name()] = val
        except Exception:
            # Skip unreadable / locked / expression-only parms
            pass
    return changed


def _connections(node) -> Dict[str, list]:
    """Input and output connections with node paths and indices."""
    inputs = []
    for i, inp in enumerate(node.inputs()):
        if inp is not None:
            inputs.append({"path": inp.path(), "index": i})

    outputs = []
    for conn in node.outputConnections():
        outputs.append({
            "path": conn.outputNode().path(),
            "input_index": conn.inputIndex(),
            "output_index": conn.outputIndex(),
        })
    return {"inputs": inputs, "outputs": outputs}


_LARGE_GEO_THRESHOLD = 1_000_000  # Skip attribute sampling above this

# Per-element value readers on hou.Geometry, keyed by (attribute class, numeric
# data type, is array). hou.Attrib has no value accessor of its own for numeric
# data; these are the Geometry methods Houdini 22.0.400 has (live assay,
# cto-20261007 assay_lx.log:95-103). The non-array forms return one flat tuple
# (size-3 P over N points is 3N floats); the *List* forms return one tuple per
# element. Detail attributes have no detail*AttribValues: they read through
# geo.attribValue(name).
_VALUE_READERS = {
    ("point", "Float", False): "pointFloatAttribValues",
    ("point", "Int", False): "pointIntAttribValues",
    ("point", "Float", True): "pointFloatListAttribValues",
    ("point", "Int", True): "pointIntListAttribValues",
    ("prim", "Float", False): "primFloatAttribValues",
    ("prim", "Int", False): "primIntAttribValues",
    ("prim", "Float", True): "primFloatListAttribValues",
    ("prim", "Int", True): "primIntListAttribValues",
    ("vertex", "Float", False): "vertexFloatAttribValues",
    ("vertex", "Int", False): "vertexIntAttribValues",
    ("vertex", "Float", True): "vertexFloatListAttribValues",
    ("vertex", "Int", True): "vertexIntListAttribValues",
}

# R-019 (OBSERVER-3): the primitive-type census visits every prim to tally
# hou.Prim.type(). On a multi-million-prim mesh that is a main-thread stall
# with no progress, no cancel and no ceiling. The cap bounds the walk; the
# result carries an explicit ``dropped`` count so a partial census can never
# read as a complete one.
_PRIM_CENSUS_CAP = 100_000
_CENSUS_PROGRESS_EVERY = 10_000


class _NullLongOperation:
    """No-op stand-in when long_operation cannot be imported (standalone tests)."""

    def step(self, *_args, **_kwargs):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False


def _long_operation(title):
    """long_operation(title), or a no-op when the module is unavailable.

    The same defensive import the inspect_scene walk uses: this module is
    loaded by file path in tests, where a bare relative import raises
    "attempted relative import with no known parent package".
    """
    try:
        from .long_operation import long_operation
    except ImportError:
        try:
            from synapse.server.long_operation import long_operation
        except ImportError:
            return _NullLongOperation()
    return long_operation(title)


def _intrinsic_count(geo: Any, name: str) -> Optional[int]:
    """An element count from ``hou.Geometry.intrinsicValue``, or None.

    ``pointcount`` / ``primitivecount`` are O(1) reads on the cooked
    geometry. ``len(geo.points())`` instead materialises a tuple of hou.Point
    wrappers for the whole mesh — exactly the unbounded work this read exists
    to avoid. Only a real non-negative int is accepted: a bool is not a count,
    and a stand-in object's attribute must not leak through as one.
    """
    reader = getattr(geo, "intrinsicValue", None)
    if not callable(reader):
        return None
    try:
        value = reader(name)
    except Exception:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _geometry_summary(node, max_samples: int = 5) -> Optional[Dict[str, Any]]:
    """Point/prim/vertex counts, bounding box, primitive types, and attributes.

    Returns ``None`` when geometry isn't accessible (e.g. OBJ-level nodes).
    Attribute values are sampled up to *max_samples* with total count appended.
    Skips sampling on large geometry (> 1M points) for safety.

    Cook safety (R-019): ``node.geometry()`` FORCES a dirty SOP to cook. The
    read is gated on ``needsToCook()`` first — the same passive-assessment
    branch ``host/cache_host_probe.py`` takes — and refuses with
    ``observation_status`` set to ``dirty_not_forced`` (needsToCook True) or
    ``dirty_unknown`` (the query failed). Geometry is only touched when the
    node definitively reports itself clean. A node type that has no
    ``needsToCook`` member at all (duck-typed test doubles; non-OP nodes) is
    read as before: ``hou.OpNode`` always carries the member on the target
    runtime, so a cook-forcing node is never in that branch.
    """
    gate = getattr(node, "needsToCook", None)
    if callable(gate):
        try:
            dirty = gate()
        except Exception:
            logger.debug("needsToCook() could not be answered", exc_info=True)
            dirty = None
        if dirty is not False:
            forced = dirty is True
            return {
                "observation_status": "dirty_not_forced" if forced else "dirty_unknown",
                "geometry_read": False,
                "needs_to_cook": True if forced else None,
                "reason": (
                    "node.needsToCook() is True: reading geometry here would "
                    "force the cook this observation exists to avoid. Observe "
                    "the cook state instead."
                    if forced else
                    "node.needsToCook() could not be answered: the geometry "
                    "read is refused rather than risking a forced cook."
                ),
            }

    try:
        geo = node.geometry()
    except Exception:
        return None
    if geo is None:
        return None

    try:
        label = node.path()
    except Exception:
        logger.debug("node path unavailable for geometry label", exc_info=True)
        label = "unknown"
    if not isinstance(label, str):
        label = "unknown"

    # The whole geometry walk is one legible, cancellable operation. On a
    # heavy mesh the census below is the long part, so it reports progress.
    with _long_operation("SYNAPSE: reading geometry of %s" % label) as op:
        # Counts first: O(1) intrinsics where available, never a full
        # materialisation of the element tuples.
        pt_count = _intrinsic_count(geo, "pointcount")
        if pt_count is None:
            try:
                pt_count = len(geo.points())
            except Exception:
                logger.debug("point count unavailable", exc_info=True)
                pt_count = None
        prim_count = _intrinsic_count(geo, "primitivecount")
        if prim_count is None:
            try:
                prim_count = len(geo.prims())
            except Exception:
                logger.debug("prim count unavailable", exc_info=True)
                prim_count = None
        is_large = pt_count is not None and pt_count > _LARGE_GEO_THRESHOLD

        def _attr_info(attrs, elem_count, attr_class):
            result = []
            for attr in attrs:
                info = {
                    "name": attr.name(),
                    "type": str(attr.dataType()),
                    "size": attr.size(),
                    "count": elem_count,
                }
                if elem_count is None:
                    # No count: nothing to bound sampling with, and a guess
                    # would be a fabricated number. Say so instead.
                    info["samples"] = []
                    info["sample_status"] = "not sampled (element count unavailable)"
                    result.append(info)
                    continue
                # Skip sampling on large geometry to avoid hangs
                if is_large:
                    info["samples"] = []
                    info["sample_status"] = "skipped (large geometry)"
                else:
                    try:
                        limit = min(max_samples, elem_count)
                        samples = []
                        dtype = str(attr.dataType())
                        numeric = "Float" if "Float" in dtype else "Int" if "Int" in dtype else None
                        if "String" in dtype:
                            raw = attr.strings()
                            samples = list(raw[:limit])
                        elif numeric is None:
                            info["sample_status"] = f"not sampled ({dtype})"
                        elif attr_class == "global":
                            value = geo.attribValue(attr.name())
                            samples = [list(value) if isinstance(value, tuple) else value]
                        elif attr.isArrayType():
                            reader = _VALUE_READERS[(attr_class, numeric, True)]
                            raw = getattr(geo, reader)(attr.name())
                            samples = [list(v) for v in raw[:limit]]
                        else:
                            reader = _VALUE_READERS[(attr_class, numeric, False)]
                            size = max(int(attr.size()), 1)
                            flat = list(getattr(geo, reader)(attr.name())[:limit * size])
                            samples = flat if size == 1 else [
                                flat[i:i + size] for i in range(0, len(flat), size)]
                    except Exception as e:
                        logger.debug("attribute samples unreadable: %s", e)
                        samples = []
                        info["sample_status"] = f"error: {str(e)[:80]}"
                    info["samples"] = samples
                result.append(info)
            return result

        # Bounding box
        bbox_dict = None
        try:
            bbox = geo.boundingBox()
            if bbox is not None:
                bbox_dict = {
                    "min": [float(bbox.minvec()[i]) for i in range(3)],
                    "max": [float(bbox.maxvec()[i]) for i in range(3)],
                }
        except Exception:
            logger.debug("geometry bounding box unavailable", exc_info=True)
            pass

        # Primitive type distribution (detect VDB/volume/packed/etc).
        # CAPPED: one hou.Prim.type() per prim is unbounded work on a heavy
        # mesh, so the walk stops at _PRIM_CENSUS_CAP and reports how many
        # prims it did not examine (`dropped`), never presenting a partial
        # tally as complete. iterPrims() is preferred because it does not
        # build the full tuple geo.prims() would.
        prim_types: Dict[str, int] = {}
        has_volumes = False
        examined = 0
        dropped: Optional[int] = None
        try:
            source = None
            iter_prims = getattr(geo, "iterPrims", None)
            if callable(iter_prims):
                try:
                    source = iter_prims()
                except Exception:
                    source = None
            if source is None:
                source = geo.prims()
            for prim in source:
                if examined >= _PRIM_CENSUS_CAP:
                    if isinstance(prim_count, int) and prim_count > examined:
                        dropped = prim_count - examined
                    break
                ptype = prim.type().name()
                prim_types[ptype] = prim_types.get(ptype, 0) + 1
                if "volume" in ptype.lower() or "vdb" in ptype.lower():
                    has_volumes = True
                examined += 1
                if examined % _CENSUS_PROGRESS_EVERY == 0:
                    op.step(examined / float(_PRIM_CENSUS_CAP),
                            "%d prims" % examined)
        except Exception:
            pass
        if dropped is None and isinstance(prim_count, int):
            # Measured omission, not a fabricated zero: whatever the walk did
            # not examine is reported. A fully walked census with a known
            # count is genuinely 0 dropped.
            dropped = max(0, prim_count - examined)

        result: Dict[str, Any] = {
            "points": pt_count,
            "prims": prim_count,
            "vertices": len(geo.vertices()) if hasattr(geo, "vertices") else 0,
            "is_empty": pt_count == 0 and prim_count == 0,
            "bounding_box": bbox_dict,
            "point_attributes": _attr_info(geo.pointAttribs(), pt_count, "point"),
            "prim_attributes": _attr_info(geo.primAttribs(), prim_count, "prim"),
            "detail_attributes": _attr_info(geo.globalAttribs(), 1, "global"),
            "primitive_types_census": {
                "examined": examined,
                "dropped": dropped,
                "ceiling": _PRIM_CENSUS_CAP,
            },
        }
        if prim_types:
            result["primitive_types"] = prim_types
        if has_volumes:
            result["has_volumes"] = True
        if is_large:
            result["large_geometry"] = True
        return result


# ---------------------------------------------------------------------------
# APEX graph block
# ---------------------------------------------------------------------------

def _is_apex_type(node) -> bool:
    """True for an ``apex::`` node type. A non-str name (a test double) is not one."""
    try:
        type_name = node.type().name()
    except Exception:
        logger.debug("node type unavailable for the APEX check", exc_info=True)
        return False
    return isinstance(type_name, str) and type_name.startswith("apex::")


def _clean_geometry(node):
    """(geometry, status) for *node* without ever forcing a cook.

    The same passive gate ``_geometry_summary`` takes (R-019): geometry is
    read only when ``needsToCook()`` answers a definite False. A node with no
    such member is refused too, so a stand-in never reads as cooked.
    """
    gate = getattr(node, "needsToCook", None)
    if not callable(gate):
        return None, "no_cook_gate"
    try:
        dirty = gate()
    except Exception:
        logger.debug("needsToCook() could not be answered", exc_info=True)
        return None, "dirty_unknown"
    if dirty is not False:
        return None, "dirty_not_forced" if dirty is True else "dirty_unknown"
    try:
        geo = node.geometry()
    except Exception:
        logger.debug("geometry unavailable", exc_info=True)
        return None, "geometry_unavailable"
    return geo, "ok"


def _apex_block(node) -> Optional[Dict[str, Any]]:
    """The APEX graphs *node* carries: nodes, wires, controls, inputs, outputs.

    Reads the node's own cooked output first. An ``apex::`` node whose output
    holds no graph (Scene Invoke outputs the posed mesh) is answered from the
    nearest cooked input upstream instead, and ``graph_source`` names the node
    the graph was read from.

    Returns None when there is nothing to say, so the block stays optional:
    any other node type, and any geometry without a graph, is unchanged.

    Cook safety: rides the R-019 gate. A dirty ``apex::`` node gets a stamp
    saying the graph was not read, never a forced cook, and a dirty input is
    listed under ``upstream_not_cooked`` rather than cooked.
    """
    typed = _is_apex_type(node)
    _, own_status = _clean_geometry(node)
    if own_status != "ok":
        if typed and own_status in ("dirty_not_forced", "dirty_unknown"):
            return {
                "observation_status": own_status,
                "graph_read": False,
                "reason": (
                    "The node is not cooked, and reading its graph here would "
                    "force the cook. Display the node or cook it, then ask again."
                ),
            }
        return None

    found = _apex_graph.find_graphs(
        node, lambda n: _clean_geometry(n)[0], search_upstream=typed)
    summary = found["summary"]
    if summary is not None:
        summary["graph_read"] = True
        summary["graph_source"] = found["source"]
        summary["graph_distance"] = found["distance"]
        if found["distance"]:
            summary["note"] = (
                "This node's own output holds no APEX graph. The graph was "
                "read from %s, %d input(s) upstream."
                % (found["source"], found["distance"])
            )
        return summary
    if not typed:
        return None
    result: Dict[str, Any] = {
        "graph_read": False,
        "graphs": [],
        "upstream_examined": found["examined"],
        "reason": (
            "No APEX graph in this node's output or in the %d input(s) "
            "examined upstream." % found["examined"]
        ),
    }
    if found["unread"]:
        result["upstream_not_cooked"] = found["unread"]
    return result


def _node_issues(node) -> Dict[str, Any]:
    """Warnings, errors, and node state flags from the cook state."""
    result: Dict[str, Any] = {"warnings": [], "errors": []}
    for key in ("warnings", "errors"):
        try:
            result[key] = list(getattr(node, key)())
        except AttributeError:
            pass                        # not a node that has messages
        except Exception as exc:  # noqa: BLE001 -- a failed read is not "no errors"
            logger.debug("node %s unavailable: %s", key, exc)
            result["not_read"] = "%s could not be read" % key

    # Node state flags — display, render, bypass, lock.
    # Only set if the method exists and returns a bool (avoids MagicMock leaks
    # in tests and non-SOP node types that lack these methods).
    for flag_method, flag_key in (
        ("isDisplayFlagSet", "display_flag"),
        ("isRenderFlagSet", "render_flag"),
        ("isBypassed", "bypass"),
        ("isHardLocked", "locked"),
    ):
        try:
            fn = getattr(node, flag_method, None)
            if fn is not None and callable(fn):
                val = fn()
                if isinstance(val, bool):
                    result[flag_key] = val
        except Exception:
            pass

    return result


def _waits_for_a_cook(node) -> bool:
    """A SOP that changed after its last cook: its error list is empty or old. Other kinds of
    network answer needsToCook with True also when they are up to date."""
    try:
        return node.type().category().name() == "Sop" and node.needsToCook() is True
    except Exception as exc:  # noqa: BLE001 -- unknown adds nothing
        logger.debug("needsToCook unavailable: %s", exc)
        return False


def _node_code(node) -> Optional[str]:
    """Extract VEX/Python code from wrangle or script nodes."""
    for parm_name in ("snippet", "python", "code"):
        try:
            p = node.parm(parm_name)
            if p is not None:
                # hou.Parm read — NOT Python's eval()
                val = p.eval()  # noqa: S307
                if val and isinstance(val, str) and val.strip():
                    return val
        except Exception:
            pass
    return None


def _recurse_inputs(node, depth: int, current: int = 0, _seen=None) -> List[Dict[str, Any]]:
    """Walk the input graph to *depth* levels, collecting basic node info.

    C1-F10: this had NO visited set and NO memoization, so any DAG with shared
    ancestors - a diamond, which is universal in SOP networks - re-serialised the
    same subgraph once per path. Measured against the shipped function: a 22-node
    diamond emitted 2 records at depth=1 and **4,094 at depth=11**. The `depth`
    argument is agent-supplied and was clamped nowhere, over 2^depth growth.

    The 50-node cap upstream was a decoy - it bounded the SELECTION, not the
    traversal.

    Two fixes, both required:
      * `_seen` - a per-call visited set keyed on node path, so a shared ancestor
        is serialised once. This is the difference between exponential and linear.
      * DEPTH_CAP - a hard ceiling, because an unclamped exponential on an
        agent-supplied argument is a cost incident waiting for the right scene.
        The sibling `network_explain` already clamps at 5; this matches it.
    """
    if _seen is None:
        _seen = set()
    if current >= min(depth, DEPTH_CAP):
        return []
    result = []
    for inp in node.inputs():
        if inp is None:
            continue
        try:
            key = inp.path()
        except Exception:
            key = id(inp)
        if key in _seen:
            continue          # shared ancestor: serialise once, not once per path
        _seen.add(key)
        info = _node_basic(inp)
        info["modified_parms"] = _modified_parms(inp)
        if current + 1 < min(depth, DEPTH_CAP):
            info["inputs"] = _recurse_inputs(inp, depth, current + 1, _seen)
        result.append(info)
    return result


# ---------------------------------------------------------------------------
# Public API — called by handlers
# ---------------------------------------------------------------------------

def inspect_selection(depth: int = 0, *, include_parameters: bool = False,
                      include_geometry: bool = False, max_nodes: int = 200,
                      max_edges: int = 2000, node_paths=None,
                      expected_identities=None, expected_scene=None,
                      expected_topology_hash=None) -> Dict[str, Any]:
    """Observe bounded selection topology, or validate an explicit pinned scope.

    The default only reads identities, port metadata and connections. Parameter
    evaluation and geometry reads require explicit opt-ins. All callers must
    marshal this function to Houdini's main thread.
    """
    # Absolute import also supports the standalone introspection test loader.
    from synapse.server.selection_snapshot import capture_selection
    return capture_selection(
        hou, depth=depth, include_parameters=include_parameters,
        include_geometry=include_geometry, max_nodes=max_nodes, max_edges=max_edges,
        node_paths=node_paths, expected_identities=expected_identities,
        expected_scene=expected_scene, expected_topology_hash=expected_topology_hash,
        parameter_reader=_modified_parms, geometry_reader=_geometry_summary)


def _wanted_category(context_filter: Any) -> str:
    """The casefolded category name *context_filter* asks for; "" means no filter.

    Artist words for a context ("lops", "solaris", "obj") go through the
    knowledge lookup's own table, so one word means one context in both tools.
    Any other text is compared with the categories as it is.
    """
    text = "" if context_filter is None else str(context_filter).strip().casefold()
    if text in ("", "*", "all", "any"):     # a small model writes "*" for "everything"
        return ""
    try:
        # Absolute import: the introspection tests load this module standalone.
        from synapse.routing.knowledge_compact import (
            _CONTEXT_WORDS, _CTX_TO_CATEGORY)
    except ImportError:
        return text
    return _CTX_TO_CATEGORY.get(_CONTEXT_WORDS.get(text, ""), text).casefold()


#: Materials whose faults an inspect of their library reads.
MATERIALS_READ_CAP = 200
#: A compact inspect names the parameters it left out when there are this few.
NAMED_DEFAULTS_CAP = 16


def _holds_shaders(node: Any) -> bool:
    """True for a material, or a network with shader nodes right inside it."""
    return any(_shader_read.is_vop(kid) and _has_inside(kid) is False for kid in node.children())


def _has_inside(node: Any) -> Optional[bool]:
    """Whether ``node`` has nodes inside; None when that was not read."""
    if _deep_path.is_closed(node):
        return None
    try:
        return bool(node.children())
    except Exception as exc:  # noqa: BLE001
        logger.debug("children of a node: %s", exc)
        return None


def _shader_facts(node: Any, info: Dict[str, Any]) -> None:
    """What inspect_scene says about a material, for the same question asked of one node:
    a material gets its wiring and every fault in it, a shader node gets its own faults."""
    if not _holds_shaders(node):
        if _shader_read.is_vop(node) and node.parent() is not None:
            for at, fact in _shader_read.checks(node.parent().children(), _shader_read.Disk()):
                if at.path() == node.path():
                    info["issues"]["warnings"].append(_shader_read.CHECK + fact)
        _materials_inside(node, info)
        return
    disk = _shader_read.Disk()
    networks, unread = _deep_look.shader_networks(node, _deep_path.Opener(hou))
    inside, judged = [], True
    for network, kids in networks:
        judged = judged and bool(_shader_read.outputs_of(kids))
        for at, fact in _shader_read.checks(kids, disk):
            if at.path() == node.path():
                info["issues"]["warnings"].append(_shader_read.CHECK + fact)
            else:
                inside.append("%s: %s" % (_relative(at, node), fact))
    info["shader_checks"] = inside
    info["shader_nodes"] = _shader_read.node_lines(node.children())
    if unread:
        info["shader_note"] = "Not read: shader networks %s." % ", ".join(unread[:3])
    # With no material output the checks can judge nothing, so nothing is claimed.
    elif not inside and not disk.unchecked and judged and networks:
        info["shader_note"] = _shader_read.SOUND


def _relative(node: Any, top: Any) -> str:
    base = top.path() + "/"
    return node.path()[len(base):] if node.path().startswith(base) else node.name()


def _materials_inside(node: Any, info: Dict[str, Any]) -> None:
    """The faults in the materials a library holds, so that reading the library is enough
    to learn that one of them is broken."""
    materials = [kid for kid in node.children()
                 if _shader_read.is_vop(kid) and _has_inside(kid) is not False]
    if not materials:
        return
    disk, opener = _shader_read.Disk(), _deep_path.Opener(hou)
    found: List[str] = []
    unread: List[str] = []
    read = 0
    for material in materials[:MATERIALS_READ_CAP]:
        networks, missed = _deep_look.shader_networks(material, opener)
        unread += missed
        read += not missed
        for _network, kids in networks:
            found += ["%s: %s" % (_relative(at, node), fact)
                      for at, fact in _shader_read.checks(kids, disk)]
    unread += [m.path() for m in materials[MATERIALS_READ_CAP:]]
    info["shader_checks"] = found
    note = "Read %d of %d materials inside for faults: %d found.%s" % (
        read, len(materials), len(found),
        " %d texture paths were not checked." % disk.unchecked if disk.unchecked else "")
    if unread:
        note = "Not read: %s%s. %s" % (
            ", ".join(unread[:3]), " and %d more" % (len(unread) - 3) if len(unread) > 3 else "", note)
    info["shader_note"] = note


def _filter_miss(context_filter: Any, seen: Dict[str, int], depth_limited: bool,
                 counts_complete: bool, max_depth: int) -> Dict[str, Any]:
    """What an unmatched filter passed over, so it cannot read as an empty scene.

    The key it is returned under contains "miss", which panel/model_reply.py
    never drops when it trims a reply for a small window.
    """
    shown = str(context_filter).strip()
    if len(shown) > 40:
        shown = shown[:40] + "..."
    note = ("No node matched context_filter %r. That does not mean the scene is empty"
            % shown)
    total = sum(seen.values())
    if total:
        note += ": use one of these categories, or no filter."
    elif depth_limited:
        note += ": nothing under root was read."
    elif counts_complete:
        note += ": this root has no children, so try another root."
    else:
        note += "."
    if depth_limited:
        note += " max_depth %s hid deeper nodes; raise it to read them." % max_depth
    if not counts_complete:
        note += " The walk stopped early, so these counts are partial."
    miss: Dict[str, Any] = {"note": note, "nodes_under_root": total}
    if seen:
        miss["categories"] = dict(
            sorted(seen.items(), key=lambda item: (-item[1], item[0])))
    return miss


def _find_node(path: str) -> Any:
    """The node at ``path``, opening the unloaded assets on the way to it."""
    node = hou.node(path)
    if node is not None:
        return node
    why = "Couldn't find a node at %s" % path
    try:
        node, why = _deep_path.node_at(hou, path)
    except Exception as exc:  # noqa: BLE001 -- keep the plain message
        logger.debug("walking down to %s: %s", path, exc)
    if node is not None:
        return node
    if why.startswith("Couldn't"):
        why += " \u2014 double-check the path exists"
    raise ValueError(why)


def inspect_scene(
    root: str = "/",
    max_depth: int = 3,
    context_filter: Optional[str] = None,
    max_nodes: Optional[int] = None,
    token_budget: Optional[int] = None,
    find: Optional[str] = None,
) -> Dict[str, Any]:
    """Hierarchical scene overview from *root* down to *max_depth*.

    ``max_depth`` limits the printed tree only. Every level below it is still
    read for problems (deep_look), and a record at the last printed level says
    how many nodes and problems are ``inside``. When *root* holds shader nodes,
    ``shader_nodes`` gives its wiring in place of the tree (shader_read).

    Args:
        root: Starting node path (default ``"/"``).
        max_depth: Maximum recursion depth.
        context_filter: If set, only include nodes of this category (e.g. ``"Sop"``),
            in any case. Blank means no filter.
        max_nodes: Hard ceiling on returned tree records (default
            ``SCENE_NODE_CAP``). Matching nodes past it are COUNTED but not
            materialised.
        token_budget: Approximate ceiling on the returned tree's record
            payload, in ``len(json.dumps(payload)) // 4`` tokens (default
            ``SCENE_TOKEN_BUDGET``).
        find: Text to look for in node names and types, at any depth. The
            matches come back in ``found`` in place of the tree.

    Returns:
        ``{"overview": {...}, "network_tree": [...], "issues": [...],
        "artist_notes": [...], "truncated": bool, "omitted_count": int,
        "node_ceiling": int, "complete": bool, ...}``

    R-020 (OBSERVER-4): the ceiling bounds what is RETURNED, not what is
    counted \u2014 past it the walk keeps an integer-only census so
    ``overview.node_count``/``contexts`` remain true, and the honesty fields
    reused from ``selection_snapshot`` (``truncated``, ``complete``,
    ``omitted_count``) name the omission. A degraded read is still useful; it
    is never presented as the whole scene.

    A filter that matches no node adds ``filter_miss`` (a sentence, the number
    of nodes under the root and their categories). ``complete`` is then False
    whenever nodes were passed over or hidden by the depth limit: the reply
    shows none of them. It stays True only when the root has no children.

    When anything lies below ``max_depth`` or the reading ended early,
    ``search_note`` says what was read, and ``complete`` is False.
    """
    node_ceiling = SCENE_NODE_CAP if max_nodes is None else max(0, int(max_nodes))
    budget = SCENE_TOKEN_BUDGET if token_budget is None else max(0, int(token_budget))
    budget_chars = budget * 4

    root_node = _find_node(root)
    if _deep_path.is_closed(root_node):
        _deep_path.Opener(hou).children(root_node)    # asked for, so opened first

    node_count = 0                  # matching nodes observed (counting walk)
    record_count = 0                # dicts materialised into network_tree
    node_records = 0                # leaf records for counted nodes
    truncated = False
    truncated_reason: Optional[str] = None
    depth_limited = False
    visits = 0
    counts_complete = True
    estimated_chars = 0
    issues_omitted = 0
    notes_omitted = 0
    contexts: Dict[str, int] = {}
    # A material holds shader nodes only, so a filter there could only hide its faults.
    wanted = "" if _holds_shaders(root_node) else _wanted_category(context_filter)
    passed_over: Dict[str, int] = {}    # filtered-out nodes below the root
    issues: List[Dict[str, Any]] = []
    notes: List[Dict[str, Any]] = []

    def _report_issue(node, node_issues):
        nonlocal issues_omitted
        # A material is part of the network that holds it, so its faults pass any filter.
        if (wanted and node.type().category().name().casefold() != wanted
                and not _shader_read.is_vop(node)):
            look.outside_filter += 1
            return
        if len(issues) >= SCENE_ISSUE_CAP:
            issues_omitted += 1
            # An error takes the place of the last warning-only record.
            spare = next((at for at in range(len(issues) - 1, -1, -1)
                          if not issues[at]["errors"]), None)
            if not node_issues["errors"] or spare is None:
                return
            del issues[spare]
        issues.append({"path": node.path(), **node_issues})

    look = _deep_look.Look(root_node, _node_issues, _report_issue, find, hou=hou)

    # PROGRESS AND CANCEL for the walk C1 measured at 25,850 nodes.
    #
    # main_thread.run_on_main documents the residual this addresses: "a long
    # inline payload still freezes the GUI for its duration... there is no
    # mechanism by which Python can interrupt it."
    #
    # True of pure Python; not true of Houdini. hou.InterruptableOperation is a
    # COOPERATIVE interrupt - which means it only works if the payload reports
    # progress. A walk that never calls step() is exactly as uninterruptible as
    # it was before, so the call goes INSIDE the recursion rather than around it.
    #
    # Every 200 nodes, not every node: the point is a responsive UI, and
    # updating a progress bar 25,850 times would cost more than the walk.
    # Imported defensively: the tests load this module standalone rather than
    # as a package member, so a bare relative import raises "attempted relative
    # import with no known parent package" and takes five tests with it. The
    # absolute path works either way, and a missing module degrades to a no-op
    # rather than removing the walk.
    try:
        from .long_operation import long_operation
    except ImportError:
        try:
            from synapse.server.long_operation import long_operation
        except ImportError:
            def long_operation(_title, **_kw):        # no-op fallback
                class _N:
                    def step(self, *_a, **_k): pass
                    def __enter__(self): return self
                    def __exit__(self, *_e): return False
                return _N()

    _progress = {"n": 0}

    def _tick(op):
        _progress["n"] += 1
        if _progress["n"] % 200 == 0:
            op.step(None, "%d nodes" % _progress["n"])

    def _walk(node, current_depth, materialise=True, holder=None):
        nonlocal node_count, record_count, node_records, truncated, truncated_reason
        nonlocal depth_limited, visits, counts_complete, estimated_chars
        nonlocal notes_omitted

        visits += 1
        _tick(_op)
        if visits > SCENE_VISIT_CAP:
            # The count-only walk itself is bounded. Stop and say so; the
            # counts below are then partial and `counts_complete` is False.
            counts_complete = False
            return None
        if current_depth > max_depth:
            depth_limited = True
            look.later(node, holder)
            return None

        troubled = look.read(node)
        cat = node.type().category().name()
        if wanted and cat.casefold() != wanted:
            if current_depth:
                passed_over[cat] = passed_over.get(cat, 0) + 1
            # Still recurse children — filter only excludes leaf reporting.
            # The wrapper is a returned record, so reserve its slot BEFORE the
            # children are walked; that keeps the returned tree within the
            # ceiling even when a child would have filled the last slot.
            wrapper_cost = 16 + len(str(node.path() or ""))
            reserved = False
            if materialise:
                if (record_count < node_ceiling
                        and estimated_chars + wrapper_cost <= budget_chars):
                    record_count += 1
                    estimated_chars += wrapper_cost
                    reserved = True
                else:
                    truncated = True
                    if truncated_reason is None:
                        truncated_reason = ("node_ceiling"
                                            if record_count >= node_ceiling
                                            else "token_budget")
            children = []
            for child, depth in look.children(node, current_depth, troubled, holder):
                c = _walk(child, depth, materialise and reserved)
                if c is not None:
                    children.append(c)
            if not children:
                if reserved:
                    # Nothing below the filter; the wrapper is not returned.
                    record_count -= 1
                    estimated_chars -= wrapper_cost
                return None
            if not reserved:
                return None
            return {"path": node.path(), "children": children}

        node_count += 1
        contexts[cat] = contexts.get(cat, 0) + 1

        # Collect sticky notes (bounded the same way)
        try:
            for item in node.stickyNotes():
                if len(notes) < SCENE_NOTE_CAP:
                    notes.append({
                        "type": "sticky",
                        "path": node.path(),
                        "text": item.text()[:200],
                    })
                else:
                    notes_omitted += 1
        except Exception:
            pass

        entry: Dict[str, Any] = {
            "path": node.path(),
            "name": node.name(),
            "type": node.type().name(),
            "category": cat,
        }

        if materialise:
            cost = len(json.dumps(entry, separators=(",", ":")))
            if (record_count < node_ceiling
                    and estimated_chars + cost <= budget_chars):
                record_count += 1
                node_records += 1
                estimated_chars += cost
            else:
                # Ceiling reached: keep counting and recursing, but no record.
                truncated = True
                if truncated_reason is None:
                    truncated_reason = ("node_ceiling"
                                        if record_count >= node_ceiling
                                        else "token_budget")
                materialise = False

        children = []
        before = look.checked
        kids = look.children(node, current_depth, troubled, entry)
        if current_depth == max_depth and look.checked > before:
            entry["inside"] = {"nodes": 0, "problems": look.checked - before}
        for child, depth in kids:
            c = _walk(child, depth, materialise, entry)
            if c is not None:
                children.append(c)
        if not materialise:
            return None
        if children:
            entry["children"] = children

        return entry

    # The operation opens HERE, around the whole walk, so one progress bar
    # covers the traversal rather than one per node. Cancel raises
    # OperationCancelled out of _tick and unwinds the recursion - the caller
    # sees a cancel, not a failure, and nothing partial is returned.
    with long_operation("SYNAPSE: reading %s" % root) as _op:
        tree = _walk(root_node, 0)
        # After the printed levels, so a deep scene never costs them their count.
        look.below(lambda: _tick(_op), max(SCENE_VISIT_CAP - visits, 0))

    shader_nodes = []
    if _holds_shaders(root_node):
        shader_nodes = _shader_read.node_lines(root_node.children())
        look.library = _shader_read.library_state(root_node)
    issues = _deep_look.rank_issues(issues)

    omitted_count = node_count - node_records
    result: Dict[str, Any] = {
        "overview": {
            "node_count": node_count,
            "contexts": contexts,
            "counts_complete": counts_complete,
            "visit_ceiling": SCENE_VISIT_CAP,
        },
        "network_tree": [tree] if tree else [],
        "issues": issues,
        "artist_notes": notes,
        # Honesty fields (the shape selection_snapshot returns): a capped read
        # names its cap and its omission instead of reading as the whole scene.
        "truncated": truncated,
        "truncated_reason": truncated_reason,
        "complete": (not truncated) and counts_complete,
        "omitted_count": omitted_count,
        "node_ceiling": node_ceiling,
        "record_count": record_count,
        "token_budget": budget,
        "depth_limited": depth_limited,
        "issues_omitted_count": issues_omitted,
        "notes_omitted_count": notes_omitted,
    }
    if shader_nodes or look.find:
        result["network_tree"] = []
    if shader_nodes:
        result["shader_nodes"] = shader_nodes
    report = look.report(counts_complete)
    result.update(report)
    if depth_limited or look.stopped or look.find or look.closed or look.unreadable:
        result["complete"] = False
    if wanted and not node_count:
        result["filter_miss"] = _filter_miss(
            context_filter, passed_over, depth_limited, counts_complete, max_depth)
        if passed_over or depth_limited:
            result["complete"] = False
    result["token_estimate"] = (
        len(json.dumps(result, separators=(",", ":"))) // 4
    )
    result["budget_exceeded"] = result["token_estimate"] > budget
    return result


COMPACT_CODE_CHARS = 1500


def _at_default_and_static(parm) -> bool:
    """True for a parm at its default value with no expression and no keys:
    the part a compact inspect leaves out."""
    try:
        if parm.isAtDefault() is not True:
            return False
    except Exception as exc:  # noqa: BLE001 -- unknown: keep the parm
        logger.debug("compact inspect: %s", exc)
        return False
    try:
        if parm.keyframes():
            return False
    except Exception as exc:  # noqa: BLE001
        logger.debug("compact inspect: %s", exc)
    try:
        if parm.expression():
            return False
    except Exception as exc:  # noqa: BLE001 -- a plain parm raises here
        logger.debug("compact inspect: %s", exc)
    return True


def inspect_node_detail(
    node_path: str,
    include_code: bool = True,
    include_geometry: bool = True,
    include_expressions: bool = True,
    compact: bool = False,
) -> Dict[str, Any]:
    """Deep single-node inspection.

    Returns ALL parameters (grouped by folder), expressions, keyframe
    status, VEX/Python code, geometry with value ranges, spare parms,
    and HDA info.

    ``compact`` (the panel sets it for small-window models): parameters
    still at their default value are left out unless animated or driven by
    an expression, code is cut to ``COMPACT_CODE_CHARS``, and the HDA
    section list is dropped. Small windows cut earlier tool results to stubs
    to make room, and the model asked again: 16 to 21 inspect_node calls in
    one 25-round turn (~/.synapse/usage/turns.jsonl, 2026-12-08).
    """
    node = _find_node(node_path)
    if _deep_path.is_closed(node):
        _deep_path.Opener(hou).children(node)    # asked about, so opened

    info = _node_basic(node)
    inside = _deep_look.container_facts(node)
    if inside is not None:
        info["inside"] = inside
    parent = getattr(node, "parent", lambda: None)()
    parent_path = parent.path() if parent is not None else None
    if isinstance(parent_path, str) and parent_path != "/":
        info["parent"] = parent_path
    if getattr(node, "isInsideLockedHDA", lambda: None)() is True:
        # "Which value can I change?" can't be answered from the lock of the asset around it.
        info["editable"] = not _locked_hda._inside_locked(node)
    info["connections"] = _connections(node)
    info["issues"] = _node_issues(node)
    if not info["issues"].get("errors"):
        if _waits_for_a_cook(node):
            info["issues"]["not_cooked"] = ("It has not cooked since it last changed, so whether it has "
                                            "errors isn't known yet.")
        lost = _lost_files.fact(node, _shader_read.Disk(), hou)
        if lost:
            info["issues"].setdefault("warnings", []).insert(0, _shader_read.CHECK + lost)
    try:
        _shader_facts(node, info)
    except Exception as exc:  # noqa: BLE001 -- the node's own reading still stands
        logger.debug("inspect_node: shader checks: %s", exc)

    # ── All parms grouped by folder ──
    parm_groups: Dict[str, list] = {}
    expressions: List[Dict[str, Any]] = []
    keyframed: List[Dict[str, Any]] = []
    spare_parms: List[str] = []

    omitted_defaults: List[str] = []
    unread_parms: List[Any] = []
    # What a wrangle runs over decides what its code means, so it is shown at its default too.
    runs_code = compact and node.parm("snippet") is not None
    for parm in node.parms():
        try:
            if compact and not (runs_code and parm.name() == "class") and _at_default_and_static(parm):
                omitted_defaults.append(parm.name())
                continue
            tmpl = parm.parmTemplate()
            # containingFolders() lives on the parm, not the template
            folder = parm.containingFolders()
            folder_name = " > ".join(folder) if folder else "Root"

            # hou.Parm read — NOT Python's eval()
            value = parm.eval()  # noqa: S307
            parm_info: Dict[str, Any] = {
                "name": parm.name(),
                "label": tmpl.label(),
                "value": value,
            }
            # The string as written, when it differs from the value (BP12 15).
            raw = raw_string(parm, value)
            if raw is not None:
                parm_info["raw"] = raw
            # A menu's value is a position: say which entry that is.
            parm_info.update(choice(parm))

            # Expression detection
            if include_expressions:
                try:
                    expr = parm.expression()
                    if expr:
                        parm_info["expression"] = expr
                        parm_info["expression_language"] = str(parm.expressionLanguage())
                        expressions.append({
                            "parm": parm.name(),
                            "expression": expr,
                        })
                except Exception:
                    pass

            # Keyframe detection
            try:
                kfs = parm.keyframes()
                if kfs:
                    parm_info["keyframed"] = True
                    parm_info["keyframe_count"] = len(kfs)
                    keyframed.append({
                        "parm": parm.name(),
                        "count": len(kfs),
                    })
            except Exception:
                pass

            # Spare parm detection (isSpare lives on parm, not template)
            try:
                if parm.isSpare():
                    spare_parms.append(parm.name())
                    parm_info["spare"] = True
            except Exception:
                pass

            parm_groups.setdefault(folder_name, []).append(parm_info)
        except Exception as exc:  # noqa: BLE001 -- the other settings still stand
            logger.debug("inspect_node: a setting: %s", exc)
            unread_parms.append(parm)

    info["parameters"] = parm_groups
    info["expressions"] = expressions
    info["keyframed_parms"] = keyframed
    info["spare_parms"] = spare_parms
    if unread_parms:
        info["settings_not_read"] = len(unread_parms)

    if compact:
        info["compact"] = {"omitted_default_parms": len(omitted_defaults)}
        if 0 < len(omitted_defaults) <= NAMED_DEFAULTS_CAP:
            # Left with a count only, a small model guesses the names.
            info["note_defaults"] = "At their default: " + ", ".join(omitted_defaults)

    # ── Code extraction ──
    if include_code:
        code = _node_code(node)
        if code is not None:
            if compact and isinstance(code, str) and len(code) > COMPACT_CODE_CHARS:
                code = code[:COMPACT_CODE_CHARS] + chr(10) + "... (cut; compact inspect)"
            info["code"] = code

    # ── Geometry ──
    if include_geometry:
        geo = _geometry_summary(node)
        if geo is not None:
            info["geometry"] = geo

    # ── APEX graph ──
    # A rig lives inside packed folders, where the geometry summary stops at
    # the folder names. This block opens the graph: nodes, wires, controls.
    # An ``apex::`` node gets it without opting in to geometry, because the
    # read is bounded, O(1) on a mesh, and never forces a cook.
    if include_geometry or _is_apex_type(node):
        apex = _apex_block(node)
        if apex is not None:
            info["apex"] = apex

    # ── HDA info ──
    try:
        definition = node.type().definition()
        if definition is not None:
            info["hda"] = {
                "library": definition.libraryFilePath(),
                "label": definition.description(),
                "version": definition.version() if hasattr(definition, "version") else None,
                "sections": ([] if compact else
                             [s for s in definition.sections().keys()]),
            }
    except Exception:
        pass

    # ── Locked asset: where something can actually be built ──
    # Only for a genuinely locked HDA, so every other node's output is
    # unchanged. A SOP Create answers with its sopnet/create network here.
    if _locked_hda.is_locked_hda(node):
        info["is_locked_hda"] = True
        points = _locked_hda.edit_entry_points(node)
        if points:
            info["edit_entry_points"] = points

    return info
