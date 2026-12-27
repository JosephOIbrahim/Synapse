"""Reading a shader network: who feeds what, and faults Houdini does not flag.

A material usually goes wrong without an error. A roughness map read as sRGB, a
branch wired to nothing, a texture that is not on disk: the nodes are clean and
the render is wrong. ``node_lines`` gives the wiring, one line per node, so the
model can reason about it. ``checks`` states the faults plain code can be sure
of. Each check is worded as the fact it observed, not as a verdict on the look.

hou-free: every Houdini call goes through the nodes the caller hands in.
"""
from __future__ import annotations

import glob
import logging
import os
import re
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from synapse.dive import material_entries
from synapse.server.locked_hda import core_type_name

_log = logging.getLogger(__name__)

CHECK = "SYNAPSE check: "
#: Said when the checks ran and found nothing. Without it a small model, asked "what's broken?",
#: names a default value as the fault.
SOUND = ("SYNAPSE checked the material's wiring, bypassed nodes, color spaces and texture paths and "
         "found no fault. A default value, or one a texture overrides, is not a fault. If nothing "
         "else shows one, say no fault was found and ask what looks wrong.")
BYPASSED = "bypassed, and it is in the chain that reaches the output"
_SHOULD_BE_RAW = "which should be Raw"

#: Node types whose file parameter is a texture they READ. A bake node's
#: "filename" is an output, and the VEX geometry nodes take .bgeo paths.
_TEXTURE_TYPE = re.compile(
    r"^(mtlx.*(image|texture|colorimage|normalmap|triplanarprojection|anisotropy_image)"
    r"|mtlxgltf_i.*|kma_hextiled_.*|kma_roommap|usduvtexture|texture|osl_texture"
    r"|pxrtexture|pxrnormalmap)\d*$", re.IGNORECASE)
_FILE_PARMS = ("file", "filename", "filex", "filey", "filez", "map")
_TILE_TOKEN = re.compile(r"<(?:UDIM|UVTILE)>|%\(UDIM\)d", re.IGNORECASE)
_NOT_A_DISK_PATH = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]+:")   # op:, opdef:, https:

#: Inputs that carry data, never a colour seen by eye.
_DATA_INPUT = re.compile(r"rough|metal|normal|displace|bump|anisotropy|height", re.IGNORECASE)
#: Checked against rag/catalog/h22.0.508/Vop.json. A triplanar has one per file.
_COLOUR_SPACE_PARMS = ("filecolorspace", "colorspace", "sourceColorSpace", "srcColorSpace",
                       "srccolorspace", "filexcolorspace", "fileycolorspace", "filezcolorspace")
_DISPLAY_ENCODED = re.compile(r"^(srgb$|srgb_|g22_|g18_|rec709_display)", re.IGNORECASE)
#: MaterialX readers whose default signature is a colour. Left with no colour
#: space, an 8-bit file is usually taken for sRGB. The other readers' automatic
#: setting depends on the file's channels, which are not read, so nothing is
#: said about them; a float or vector signature is not converted.
_COLOUR_READER = re.compile(
    r"^mtlx(image|tiledimage|hextiledimage|latlongimage|gltf_colorimage|triplanarprojection)$")
#: Files that usually hold linear color. An sRGB reading of one is worth a look, not surely wrong.
_LINEAR_FILE = re.compile(r"\.(exr|hdr)$", re.IGNORECASE)
_VERSION = re.compile(r"::\d+(\.\d+)*$")
_EIGHT_BIT = re.compile(r"\.(png|jpe?g|tga|bmp|gif)$", re.IGNORECASE)
_COLOUR_SIGNATURE = ("", "default", "color3", "color4")

_OUTPUT_TYPES = frozenset({"suboutput", "collect", "mtlxsurfacematerial"})
_CONNECTOR = "subnetconnector"

#: One disk look slower than this and its folder's drive is left alone.
SLOW_DISK_SECONDS = 0.5
#: Seconds one Look may spend on disk, and texture paths it may check.
DISK_SECONDS = 2.0
FILE_CHECK_CAP = 500

_LINE_PARMS = 8
_VALUE_CHARS = 40


def _type(node: Any) -> str:
    return core_type_name(str(node.type().name())).lower()


def is_vop(node: Any) -> bool:
    return node.type().category().name() == "Vop"


def inputs(node: Any) -> List[Tuple[str, Any, str]]:
    """``(input name, the node feeding it, that node's output name)``.

    Houdini names a connection's ends by the node there: ``inputName`` belongs
    to ``inputNode``, the source, so it is the source's output. Measured on
    22.0.508, where reading them the other way round gave "out: col_tex.base_color"."""
    out = []
    try:
        for conn in node.inputConnections():
            source = conn.inputNode()
            if source is not None:
                out.append((str(conn.outputName()), source, str(conn.inputName())))
    except Exception as exc:  # noqa: BLE001 -- unreadable wiring: none claimed
        _log.debug("shader_read: inputs: %s", exc)
    return out


#: A function call, a backtick or a second line: an expression, not a value.
_EXPRESSION = re.compile(r"`|\w\s*\(|\n")


def _expression(parm: Any) -> str:
    """The expression a parameter holds, else "". Evaluating one can cook the
    node it refers to, and a Python one can do anything, so a read shows its
    text instead. ``rawValue`` evaluates nothing."""
    raw = str(parm.rawValue())
    return raw if _EXPRESSION.search(raw) else ""


def _connector_kind(node: Any) -> str:
    try:
        parm = node.parm("connectorkind")
        if parm is None or _expression(parm):
            return ""
        return str(parm.evalAsString())
    except Exception as exc:  # noqa: BLE001
        _log.debug("shader_read: connector: %s", exc)
        return ""


def outputs_of(children: Iterable[Any]) -> List[Any]:
    """The nodes that hand this network's result on: a builder's output
    connectors, a collect, a surface material, or a node flagged as a material."""
    out = []
    for node in children:
        kind = _type(node)
        if kind in _OUTPUT_TYPES or (
                kind == _CONNECTOR and _connector_kind(node) in ("output", "inputoutput")):
            out.append(node)
            continue
        try:
            if node.isMaterialFlagSet() is True:
                out.append(node)
        except Exception as exc:  # noqa: BLE001 -- not a VOP that can carry it
            _log.debug("shader_read: material flag: %s", exc)
    return out


_DEEPEST_FOLDER = 4


def _holds_a_material(node: Any, depth: int = 0) -> bool:
    """True for a subnet used as a folder: a material sits in it, and it wires nothing out.
    A new subnet's empty output node doesn't count, output connectors do: that is a shader's part."""
    if depth >= _DEEPEST_FOLDER or _type(node) != "subnet":
        return False
    try:
        inside = list(node.children())
    except Exception as exc:  # noqa: BLE001 -- unread: nothing is known about it
        _log.debug("shader_read: folder: %s", exc)
        return False
    if any(_type(n) == _CONNECTOR or _type(n) == "suboutput" and inputs(n) for n in inside):
        return False
    return any("surface" in _type(n) for n in inside) or any(
        _type(n) not in _OUTPUT_TYPES for n in outputs_of(inside)) or any(
        _holds_a_material(n, depth + 1) for n in inside)


def _upstream(nodes: Iterable[Any]) -> Set[str]:
    seen: Set[str] = set()
    stack = list(nodes)
    while stack:
        node = stack.pop()
        path = node.path()
        if path not in seen:
            seen.add(path)
            stack.extend(source for _name, source, _out in inputs(node))
    return seen


# ---------------------------------------------------------------------------
# Textures on disk
# ---------------------------------------------------------------------------

class Disk:
    """Texture existence checks that give up on a slow drive. They run on
    Houdini's main thread, and a dead network share can hold each one for
    seconds."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._spent = 0.0
        self._slow: Set[str] = set()
        self._answers: Dict[str, bool] = {}
        self.unchecked = 0
        self.unchecked_paths: List[str] = []

    def missing(self, path: str) -> bool:
        """True only when the disk answered and nothing is there."""
        path = path.strip()
        if not path or not _is_disk_path(path):
            return False
        if path in self._answers:
            return self._answers[path]
        root = _volume(path)
        if (root in self._slow or self._spent >= DISK_SECONDS
                or len(self._answers) >= FILE_CHECK_CAP):
            self.unchecked += 1
            if len(self.unchecked_paths) < FILE_CHECK_CAP:
                self.unchecked_paths.append(path)
            return False
        began = self._clock()
        if _TILE_TOKEN.search(path):
            pattern = "*".join(glob.escape(p) for p in _TILE_TOKEN.split(path))
            gone = not glob.glob(pattern)
        else:
            gone = not os.path.exists(path)
        took = self._clock() - began
        self._spent += took
        if took > SLOW_DISK_SECONDS:
            self._slow.add(root)
        self._answers[path] = gone
        return gone


def _volume(path: str) -> str:
    """The drive or share a path is on: ``D:``, ``//server/share``, ``/mnt``."""
    parts = [p for p in path.replace("\\", "/").split("/") if p]
    return "/".join(parts[:2] if path[:2] in ("//", "\\\\") else parts[:1]).lower()


def _is_disk_path(path: str) -> bool:
    """Absolute on this disk. A relative texture path is resolved by USD
    against its layer, so its absence here would prove nothing."""
    if _NOT_A_DISK_PATH.match(path) or "$" in path or "`" in path:
        return False
    return os.path.isabs(path) or bool(re.match(r"^([A-Za-z]:)?[\\/]", path))


def texture_paths(node: Any) -> List[str]:
    if not _TEXTURE_TYPE.match(_type(node)):
        return []
    out = []
    for name in _FILE_PARMS:
        try:
            parm = node.parm(name)
            if parm is None or _expression(parm):
                continue        # a computed path is not checked, so none is claimed
            value = parm.eval()  # noqa: S307 -- hou.Parm read
        except Exception as exc:  # noqa: BLE001 -- unreadable: claim nothing
            _log.debug("shader_read: file parm: %s", exc)
            continue
        if isinstance(value, str) and value.strip():
            out.append(value.strip())
    return out


# ---------------------------------------------------------------------------
# Faults without an error
# ---------------------------------------------------------------------------

def colour_spaces(node: Any) -> Dict[str, str]:
    """Each colour-space parameter of a texture node and what it is set to. One
    held by an expression is left out: nothing is known about it."""
    out: Dict[str, str] = {}
    for name in _COLOUR_SPACE_PARMS:
        try:
            parm = node.parm(name)
            if parm is not None and not _expression(parm):
                out[name] = str(parm.evalAsString())
        except Exception as exc:  # noqa: BLE001
            _log.debug("shader_read: colour space: %s", exc)
    return out


def _reads_as_colour(node: Any) -> bool:
    if not _COLOUR_READER.match(_type(node)):
        return False
    try:
        parm = node.parm("signature")
        return parm is None or str(parm.rawValue()) in _COLOUR_SIGNATURE
    except Exception as exc:  # noqa: BLE001 -- unreadable: claim nothing
        _log.debug("shader_read: signature: %s", exc)
        return False


def not_raw(node: Any, ends_in: Iterable[str]) -> Tuple[List[str], str]:
    """``(colour-space parameters to set to Raw, what is wrong)`` for a texture
    that only feeds data inputs, else ``([], "")``."""
    ends_in = sorted(ends_in)
    if not ends_in or not all(_DATA_INPUT.search(name) for name in ends_in):
        return [], ""
    spaces = colour_spaces(node)
    data = "it only feeds data (%s)" % ", ".join(ends_in)
    wrong = [name for name, space in spaces.items() if _DISPLAY_ENCODED.match(space)]
    if wrong:
        return wrong, "read as %s, but %s, %s" % (spaces[wrong[0]], data, _SHOULD_BE_RAW)
    loose = [name for name, space in spaces.items() if not space]
    if loose and _reads_as_colour(node) and any(_EIGHT_BIT.search(t) for t in texture_paths(node)):
        return loose, ("color space is automatic, which usually reads an 8-bit color file "
                       "as sRGB, but %s, %s" % (data, _SHOULD_BE_RAW))
    return [], ""


def linear_file_read_as_srgb(node: Any) -> str:
    """What was seen when an .exr or .hdr is read as display-encoded color, else ""."""
    space = next((s for s in colour_spaces(node).values() if _DISPLAY_ENCODED.match(s)), "")
    path = next((t for t in texture_paths(node) if _LINEAR_FILE.search(t)), "")
    if not (space and path):
        return ""
    return "read as %s, but %s files usually hold linear color. Right only if it was saved as sRGB" % (
        space, path[path.rindex("."):].lower())


def repairable(fact: str) -> bool:
    """A fault with one safe fix (shader_repair)."""
    return fact == BYPASSED or fact.endswith(_SHOULD_BE_RAW)


def feeds_into(node: Any) -> Set[str]:
    """The shader inputs ``node``'s value ends in."""
    return _final_inputs(node.path(), _feeds(node.parent().children()))


def checks(children: Iterable[Any], disk: Optional[Disk]) -> List[Tuple[Any, str]]:
    """``(node, what was observed)`` for one material network. Empty when no
    material output is recognised: without one, nothing can be called unused,
    and the network may not be a material at all. With no ``disk``, texture
    files are not looked for."""
    children = list(children)
    ends = outputs_of(children)
    if not ends:
        return []
    # Beside flagged materials, a folder with more of them is no loose node, and neither is what
    # feeds it. Inside one material, a subnet that reaches no output is.
    flat = not any(_type(n) in ("suboutput", _CONNECTOR) for n in ends)
    live = _upstream(ends + [n for n in children if flat and _holds_a_material(n)])
    found: List[Tuple[Any, str]] = []

    for end in ends:
        name = str(end.name()).lower()
        if _type(end) == _CONNECTOR and "surface" in name and not inputs(end):
            found.append((end, "nothing is connected to the surface output"))

    feeds = _feeds(children)
    for node in children:
        path = node.path()
        if path not in live:
            continue
        for texture in texture_paths(node) if disk is not None else ():
            if disk.missing(texture):
                found.append((node, "no file on disk at %s" % texture))
        try:
            if node.isBypassed() is True:
                found.append((node, BYPASSED))
        except Exception as exc:  # noqa: BLE001
            _log.debug("shader_read: bypass: %s", exc)
        if not _TEXTURE_TYPE.match(_type(node)):
            continue
        ends_in = _final_inputs(path, feeds)
        _parms, wrong = not_raw(node, ends_in)
        wrong = wrong or linear_file_read_as_srgb(node)
        if wrong:
            found.append((node, wrong))
        if "normal" not in _type(node):
            for name, target in feeds.get(path, ()):
                # A normal-map node takes its texture on "in"; this is a surface's own input.
                if re.search(r"(^|_)normal$", name) and "normalmap" not in _type(target):
                    found.append((node, "wired straight into %s.%s with no normal map node between"
                                  % (target.name(), name)))

    unused = [n for n in children if n.path() not in live and _type(n) not in ("subinput", _CONNECTOR)]
    if unused:                      # an entry of the library can name a shader inside one of them
        named = material_entries.shaders(material_entries.library_of(unused[0]))
        unused = [n for n in unused if not any((p + "/").startswith(n.path() + "/") for p in named)]
    if unused:
        names = ", ".join(n.name() for n in unused[:6])
        more = " and %d more" % (len(unused) - 6) if len(unused) > 6 else ""
        found.append((unused[0].parent(), "not connected to the output: %s%s" % (names, more)))
    return found


def _feeds(children: Iterable[Any]) -> Dict[str, List[Tuple[str, Any]]]:
    """``{node path: (input name, the node it is on)}`` for each wire out of it."""
    feeds: Dict[str, List[Tuple[str, Any]]] = {}
    for node in children:
        for name, source, _out in inputs(node):
            feeds.setdefault(source.path(), []).append((name, node))
    return feeds


def _final_inputs(path: str, feeds: Dict[str, List[Tuple[str, Any]]]) -> Set[str]:
    """The shader inputs a node's value ends in, followed through the nodes
    between (a remap, a mix, a normal map)."""
    out: Set[str] = set()
    seen = {path}
    stack = [path]
    while stack:
        for name, target in feeds.get(stack.pop(), ()):
            onward = target.path()
            if _is_shader(target) or not feeds.get(onward):
                out.add(name)
            elif onward not in seen:
                seen.add(onward)
                stack.append(onward)
    return out


def _is_shader(node: Any) -> bool:
    kind = _type(node)
    return "surface" in kind or kind.endswith(("displacement", "_bsdf", "_edf")) or kind in (
        _CONNECTOR, "suboutput", "collect")


# ---------------------------------------------------------------------------
# The wiring, for the model
# ---------------------------------------------------------------------------

def node_lines(children: Iterable[Any]) -> List[str]:
    """One line per node, from the output back to the textures::

        std1 [mtlxstandard_surface] <- base_color: tex1, normal: nmap1 | base=0.0

    After ``<-``: input name, then the node feeding it (with ``.output`` when it
    is not the usual ``out``). After ``|``: parameters changed from their
    defaults. Nodes that reach no output come last."""
    children = list(children)
    order: List[Any] = []
    seen: Set[str] = set()
    here = {n.path() for n in children}
    queue = list(outputs_of(children))
    rest = [n for n in children if n not in queue]
    while queue or rest:
        node = queue.pop(0) if queue else rest.pop(0)
        if node.path() in seen or node.path() not in here:
            continue
        seen.add(node.path())
        order.append(node)
        queue.extend(source for _name, source, _out in inputs(node))
    return [_line(node) for node in order]


def _line(node: Any) -> str:
    # Without the version: a small model reads "mtlxnormalmap::2.0" as a normal map at scale 2.
    text = "%s [%s]" % (node.name(), _VERSION.sub("", str(node.type().name())))
    wires = ["%s: %s%s" % (name, source.name(), "" if out in ("out", "") else "." + out)
             for name, source, out in inputs(node)]
    if wires:
        text += " <- " + ", ".join(wires)
    changed = _changed(node)
    if changed:
        text += " | " + ", ".join(changed[:_LINE_PARMS])
        if len(changed) > _LINE_PARMS:
            text += ", +%d more" % (len(changed) - _LINE_PARMS)
    inside = len(node.children())
    if inside:
        text += " (%d nodes inside)" % inside
    return text


def _changed(node: Any) -> List[str]:
    out = []
    try:
        tuples = node.parmTuples()
    except Exception as exc:  # noqa: BLE001
        _log.debug("shader_read: parms: %s", exc)
        return out
    for parms in tuples:
        try:
            if parms.isAtDefault() is not False:
                continue
            values = [_short(_expression(parm) or parm.eval()) for parm in parms]  # noqa: S307 -- hou.Parm read
            out.append("%s=%s" % (parms.name(), values[0] if len(values) == 1
                                  else "(%s)" % ", ".join(values)))
        except Exception as exc:  # noqa: BLE001 -- a button or a ramp: skip it
            _log.debug("shader_read: parm: %s", exc)
    return out


def _short(value: Any) -> str:
    if isinstance(value, float):
        return "%g" % round(value, 4)
    text = str(value)
    if len(text) <= _VALUE_CHARS:
        return text
    name = text.replace("\\", "/").rpartition("/")[2]
    return "…/" + name if name and len(name) < _VALUE_CHARS else text[:_VALUE_CHARS] + "…"


def library_state(network: Any) -> Optional[Dict[str, Any]]:
    """The Material Library (the first node above that is not a VOP) that cooks
    this network: its path, errors, warnings and whether it has cooked. Asked
    from inside a material, that node is outside the look, and it is where
    Houdini reports a material that did not translate."""
    node = network
    try:
        while node is not None and is_vop(node):
            node = node.parent()
        if node is None:
            return None
        return {"path": node.path(), "errors": list(node.errors()),
                "warnings": list(node.warnings()),
                "needs_cook": node.needsToCook() is True}
    except Exception as exc:  # noqa: BLE001 -- unreadable: say nothing about it
        _log.debug("shader_read: library: %s", exc)
        return None
