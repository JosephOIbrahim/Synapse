"""Per-request record of the nodes SYNAPSE created.

One artist request in the panel (one ``ClaudeWorker`` run) opens a record and
closes it when the turn ends. Every node path a successful tool call reports
as created goes in. Two rules read it:

- **Unlock** (``server/locked_hda.py``): under the default setting
  ``created_this_request``, SYNAPSE unlocks a locked asset only if this
  request created it. A locked node the artist already had is refused.
- **Delete** (``panel/worker_policy.py``): the panel worker may delete only
  nodes this request created. Any other delete is refused with the nodes
  named, so the artist can delete them.

The panel and the in-Houdini handlers share one Python process, so the record
is process-wide state behind a lock. It holds paths, never ``hou`` objects,
and is hou-free so both sides and the tests import it without Houdini.

A path is covered when it is a recorded path or sits under one: a node inside
a network this request created was created by this request too. A path with an
empty, ``.`` or ``..`` segment is never covered: ``/obj/geo1/../box`` would
pass a string test against ``/obj/geo1`` and ``hou.node()`` resolves it to
``/obj/box``. The handlers also check the path Houdini resolved.

The record reaches the handlers explicitly. The worker's call crosses to
another thread (the in-Houdini ``/mcp`` endpoint, then ``run_on_main``), so a
thread-local or contextvar would not arrive. Each record has a random token;
the worker adds it to the call it dispatches under :data:`SCOPE_ARG`
(:func:`dispatch_input`) and the handler looks it up among the OPEN records
(:func:`for_token`). A closed record, a guessed token, or no token at all is
not the request's record.
"""

from __future__ import annotations

import contextlib
import contextvars
import itertools
import secrets
import threading
from typing import Dict, Iterable, List, Optional

from . import scene_tie

_lock = threading.Lock()
_active: Dict[int, "RequestScope"] = {}
_ids = itertools.count(1)

# The call argument that carries the caller's record token to the handler.
# Added by the worker after its policy check; never in a tool schema.
SCOPE_ARG = "_synapse_request_scope"

# Tools whose handlers read the caller's record.
SCOPE_CARRYING_TOOLS = frozenset({
    "houdini_delete_node",          # delete: the resolved node must be covered
    "houdini_create_node",          # unlock of a locked parent
    "houdini_connect_nodes",        # unlock of the target's network
    "synapse_solaris_build_graph",  # unlock of a locked parent
    "houdini_set_parm",             # whether "replace" may take an expression off
})


def _norm(path) -> Optional[str]:
    """``path`` as a plain absolute node path, or None.

    None for anything that is not a string starting with ``/``, and for any
    path with an empty, ``.`` or ``..`` segment (one trailing ``/`` is
    allowed): those are resolved by Houdini to a different node than the
    string names, so no string test on them is safe."""
    if not isinstance(path, str):
        return None
    text = path.strip()
    if not text.startswith("/") or len(text) < 2:
        return None
    if text.endswith("/"):
        text = text[:-1]
    if any(seg in ("", ".", "..") for seg in text[1:].split("/")):
        return None
    return text


normalize_path = _norm


class RequestScope:
    """The nodes one request created. Thread-safe."""

    def __init__(self, label: str = ""):
        self.id = next(_ids)
        self.token = secrets.token_hex(16)
        self.label = label
        # What this computer's change log keeps of the request (touched/capture.py). None of it
        # grants anything.
        self.words = self.model = self.by = ""
        #: False once the panel has read the request and found no word about taking a link off
        #: (panel/link_words.py). set_parm's "replace" then clears keys, never an expression.
        self.links_may_go = True
        #: False once the panel has read the request and found no word about showing something else
        #: (panel/view_words.py). A new node beside the chain then can't take the display.
        self.view_may_move = True
        #: The one new thing the request asks for ("light", "camera", ...), when its words are
        #: that plain (panel/one_thing.py). It fills a node type the model left out, nothing else.
        self.asked_for: Optional[str] = None
        #: True when the request says nothing about where in the network things go. A new light
        #: or camera then goes after the node on display instead of staying loose.
        self.any_place = False
        #: True when the request doesn't speak of /obj. A camera or light that the model makes there
        #: by habit is then refused once, when the scene is on /stage.
        self.stage_first = False
        self._created: List[str] = []
        self._lock = threading.Lock()

    def record(self, paths: Iterable) -> List[str]:
        """Add created node paths. Returns the ones newly added."""
        added = []
        with self._lock:
            for raw in paths or ():
                path = _norm(raw)
                if path and path not in self._created:
                    self._created.append(path)
                    added.append(path)
        return added

    def forget(self, path) -> None:
        """Drop a path (and everything under it) after it was deleted."""
        target = _norm(path)
        if not target:
            return
        with self._lock:
            self._created = [p for p in self._created
                             if p != target and not p.startswith(target + "/")]

    def covers(self, path) -> bool:
        """True when ``path`` was created by this request (or sits inside a
        node this request created)."""
        target = _norm(path)
        if not target:
            return False
        with self._lock:
            return any(target == p or target.startswith(p + "/")
                       for p in self._created)

    def created(self) -> List[str]:
        with self._lock:
            return list(self._created)


def begin(label: str = "") -> RequestScope:
    """Open a record for one request. Pair with :func:`end`."""
    scope = RequestScope(label)
    with _lock:
        _active[scope.id] = scope
    return scope


def end(scope: Optional[RequestScope]) -> None:
    """Close a record. Safe to call twice or with None."""
    if scope is None:
        return
    with _lock:
        _active.pop(scope.id, None)


def active_scopes() -> List[RequestScope]:
    with _lock:
        return list(_active.values())


def for_token(token) -> Optional[RequestScope]:
    """The OPEN record with this token, or None (closed, unknown, not a
    string)."""
    if not isinstance(token, str) or not token or not token.isascii():
        return None   # compare_digest raises on a non-ASCII str
    with _lock:
        for scope in _active.values():
            if secrets.compare_digest(scope.token, token):
                return scope
    return None


def from_payload(payload) -> Optional[RequestScope]:
    """The caller's OPEN record named by ``payload[SCOPE_ARG]``, or None."""
    if not isinstance(payload, dict):
        return None
    return for_token(payload.get(SCOPE_ARG))


def dispatch_input(tool_name: str, tool_input, scope: Optional[RequestScope]):
    """The arguments to dispatch: a copy of ``tool_input`` without any
    supplied :data:`SCOPE_ARG`, plus the caller's token. :func:`asking` takes it
    off again for a tool whose handler doesn't read it. The original (used for
    logs and retry keys) is not changed."""
    if not isinstance(tool_input, dict):
        return tool_input
    out = {k: v for k, v in tool_input.items() if k != SCOPE_ARG}
    if scope is not None:
        out[SCOPE_ARG] = scope.token
    return out


# The request behind the call being run, for the change log only: it grants nothing.
_asker: contextvars.ContextVar = contextvars.ContextVar("synapse_asker", default=None)


@contextlib.contextmanager
def asking(tool_name: str, arguments):
    """While one tool call is dispatched, :func:`asker` is the request whose
    token it carried. Yields the arguments its handler gets. Raises ``SceneLeft``
    when that request's scene is not open any more (core/scene_tie.py)."""
    token = arguments.get(SCOPE_ARG) if isinstance(arguments, dict) else None
    tie = scene_tie.named(token) or scene_tie.current()
    held = _asker.set(from_payload(arguments))
    try:
        with scene_tie.during(tie):
            scene_tie.check()
            if isinstance(arguments, dict) and tool_name not in SCOPE_CARRYING_TOOLS:
                arguments = {k: v for k, v in arguments.items() if k != SCOPE_ARG}
            yield arguments
    finally:
        _asker.reset(held)


def asker() -> Optional[RequestScope]:
    """The request behind the running call, or None: an outside client, or not known."""
    return _asker.get()


def carried(fn):
    """``fn`` with the caller's :func:`asker`, for a hop to another thread. It is set
    also when there is none: the main thread can be inside another call by then. It raises
    ``SceneLeft`` instead when another scene has opened meanwhile (core/scene_tie.py)."""
    scope, tie = _asker.get(), scene_tie.current()

    def run():
        held = _asker.set(scope)
        try:
            with scene_tie.during(tie):
                scene_tie.check()
                return fn()
        finally:
            _asker.reset(held)
    return run


def created_in_active_request(path) -> bool:
    """True when ANY open request created ``path`` (or a node it sits in).

    Diagnostic only: never use it to grant anything. It cannot tell the
    panel request from an external client or a stale thread; authority
    checks take the caller's own record (:func:`from_payload`)."""
    return any(scope.covers(path) for scope in active_scopes())


# Result keys that hold the path of a node the call itself created. A tool is
# listed only when every return carrying the key follows a createNode in the
# same call, a partial result (cook_error, material_error) included. A key that
# can also name a reused or edited node does not belong here.
_CREATED_KEYS: Dict[str, tuple] = {
    "houdini_create_node": ("path",),
    "houdini_create_material": ("matlib_path", "shader_path"),
    "houdini_create_textured_material": ("matlib_path", "shader_path", "assign_node"),
    "houdini_assign_material": ("node_path",),
    "houdini_create_usd_prim": ("created_node",),
    "houdini_modify_usd_prim": ("created_node",),
    "houdini_set_usd_attribute": ("created_node",),
    "houdini_reference_usd": ("node",),
    "houdini_configure_light_linking": ("node",),
    "houdini_set_usd_primvar": ("created_node",),
    "houdini_set_payload_loadstate": ("created_node",),
    "houdini_create_point_instancer": ("created_node",),
    "houdini_manage_variant_set": ("node",),
    "houdini_manage_collection": ("node",),
    "synapse_configure_render_passes": ("node",),
    "cops_create_node": ("path",),
    "cops_create_network": ("network_path",),
}


# Setups that can also find their nodes already there: they made them only when they say so.
_CREATED_WHEN_SAID: Dict[str, str] = {
    "synapse_solaris_component_builder": "component_path",
    "synapse_solaris_import_megascans": "component_path",
    "synapse_solaris_scene_template": "chain",
    "synapse_solaris_shotsetup_karma_xpu": "nodes",
}


def _light_rig_paths(result) -> List[str]:
    """The nodes a ``synapse_light_by_role`` result names. Only a "built" rig
    made them (it refuses when one of its names is taken); "unchanged" means
    the rig was already there."""
    parent = _norm(result.get("parent"))
    if result.get("status") != "built" or parent is None:
        return []
    links = result.get("links")
    names = [*(result.get("set_lights") or ()), *(result.get("hero_lights") or ()),
             result.get("fill"), links.get("node") if isinstance(links, dict) else None,
             result.get("render_settings")]
    return [f"{parent}/{n}" for n in names if isinstance(n, str) and n] + [
        result.get("display")]


def created_paths_from_result(tool_name: str, result) -> List[str]:
    """The node paths a successful tool result says it created.

    Conservative on purpose: only shapes these tools are known to return. A
    tool not listed here records nothing, so a later delete of what it made is
    refused, never wrongly allowed.
    """
    if not isinstance(result, dict) or result.get("dry_run") is True:
        return []   # a dry run lists the nodes it would create
    paths: List = [result.get(key) for key in _CREATED_KEYS.get(tool_name, ())
                   if not (key == "matlib_path" and result.get("made_library") is False)]
    if tool_name == "synapse_light_by_role":
        paths = _light_rig_paths(result)
    elif tool_name in _CREATED_WHEN_SAID and result.get("status") in ("created", "partial"):
        said = result.get(_CREATED_WHEN_SAID[tool_name])
        paths = list(said) if isinstance(said, (list, tuple)) else [said]
    elif tool_name == "houdini_shot_render_ready":
        within = {"solaris_build_from_scratch": "synapse_solaris_shotsetup_karma_xpu",
                  "create_textured_material": "houdini_create_textured_material"}
        for step in result.get("steps") or ():
            if isinstance(step, dict) and step.get("step") in within:
                paths += created_paths_from_result(within[step["step"]], step.get("result"))
    elif tool_name in ("synapse_solaris_build_graph", "synapse_place_camera", "synapse_place_light"):
        for entry in result.get("nodes_created") or ():
            if isinstance(entry, dict) and isinstance(entry.get("path"), str):
                paths.append(entry["path"])
            elif isinstance(entry, str):
                paths.append(entry)
    return [p for p in (_norm(x) for x in paths) if p]
