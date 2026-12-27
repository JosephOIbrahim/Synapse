"""The smart file cache: what a cache was made from, whether it still matches, what it cost.

A File Cache SOP is kept as it is. This module adds a memory to it:

* :func:`fingerprint` reads everything upstream of the cache **by its parameters only**. It
  cooks nothing and evaluates no expression (an expression can cook other nodes).
* A **record** per written version (``RECORD_SCHEMA``) holds that fingerprint, the frames,
  what was measured per frame and what was forecast. It is kept in the node's user data, so
  it is saved with the scene, and appended to a local log for later forecasting.
* :func:`state` compares the stored fingerprint with the current one: ``not_cached``,
  ``up_to_date``, ``out_of_date`` (with the reasons), ``incomplete``, ``unknown`` (files with
  no record) or ``cant_tell`` (something upstream reads data the fingerprint can't see).
* :func:`measure` and :func:`forecast` turn files on disk into per-frame times and sizes, and
  a forecast that is always labelled as one. Nothing here makes up a number: what can't be
  measured is ``None`` and the words say why.

A simulation carries its state forward, so any upstream change spoils the whole cache. The
one exception said out loud: when the only changes are keyframes, frames before the first
changed stretch of the curve are still valid (``valid_before``).

No Qt. ``hou`` is passed in; tests use a stand-in.
"""
from __future__ import annotations

import glob
import hashlib
import json
import logging
import math
import os
import re
import time
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_log = logging.getLogger(__name__)

logger = logging.getLogger(__name__)

RECORD_SCHEMA = "synapse.smart_cache_record/v1"
USER_DATA_KEY = "synapse_cache_records"
LIMIT_KEY = "synapse_cache_time_limit"
KEEP_RECORDS = 12                        # per node, newest kept
MIN_FRACTION_FOR_UPPER = 0.25            # no upper bound before this share is measured
WARMUP_FACTOR = 2.0                      # a leading frame this much slower is still warming up
# Extra room on the high end for a sim that slows or grows faster later than it did so far.
# Fitted on one scene family (MPM sand, 5 grain sizes, 72 frames, Dec 24 2026); the
# replay against unseen sizes is in dops-groundwork/smart-cache/FORECAST_ERROR.md.
TIME_MARGIN = 0.25
DISK_MARGIN = 0.10
MAX_NODES = 2000                         # a walk this big is cut off and says so
MAX_SEQUENCE_STATS = 1000                # input-sequence frames stat'ed per file parm

# Houdini's own frame and scene variables: not the environment.
_HOUDINI_VARS = {"F", "FF", "F2", "F3", "F4", "F5", "F6", "T", "ST", "FSTART", "FEND", "FPS",
                 "NFRAMES", "RFSTART", "RFEND", "OS", "OPNAME", "HIP", "HIPNAME", "HIPFILE",
                 "HH", "HFS", "PT", "PR", "PS", "SF", "N", "ACTIVETAKE", "CH", "OBJ"}
_VAR = re.compile(r"\$\{?([A-Za-z_][A-Za-z0-9_]*)\}?")
# Code that can read data from outside its inputs: another node, a file, the scene.
_OUTSIDE = re.compile(r"op:|\bhou\.|\bopen\s*\(|\$HIP|\bloadfile\b|\bfile\w*\s*\(|"
                      r"#\s*include\b|"
                      r"\b(?:point|prim|detail|vertex|nearpoint|pcopen|intersect|xyzdist)"
                      r"\s*\(\s*[\"'][^\"']+[\"']|"
                      # any quoted node path, wherever it is used (a variable, npoints, ...)
                      r"[\"'](?:/obj|/stage|/out|/mat|/shop|/img|/ch|/tasks|/vex|/geo)/|"
                      # any call given a path first: volumesample("/data/wind.vdb"), primuv,
                      # npoints, ... Unknown calls count, rather than a list of known ones.
                      r"\b\w+\s*\(\s*[\"'](?:/|\$|op:|[A-Za-z]:[\\/])|"
                      # any quoted geometry, volume or picture file, relative ones too
                      r"[\"'][^\"'\n]*\.(?:bgeo|geo|vdb|abc|obj|ply|usd|usda|usdc|usdz|fbx|"
                      r"pc|rat|exr|pic|tif|tiff|png|jpg|jpeg|hdr)(?:\.sc|\.gz|\.lzma)?[\"']")
# Frame and time variables in a file path: $F, $F4, ${F4}, $FF, $T, $SF, $ST.
# Braced, or bare and not running on into a longer name: Houdini reads $F4_v2 as one
# variable "F4_v2", so a bare one followed by a letter, digit or _ isn't a frame number.
_SEQUENCE_VAR = re.compile(r"\$\{(?:FF|F\d*|SF|ST|T)\}|\$(?:FF|F\d*|SF|ST|T)(?![A-Za-z0-9_])")
_RUN_ON_VAR = re.compile(r"\$(?:FF|F\d*|SF|ST|T)_")
_ANGLE_INCLUDE = re.compile(r"^\s*#\s*include\s*<[^>]*>", re.M)
_CODE_PARMS = {"snippet", "vexsnippet", "python", "code", "pythoncode", "vex_code", "script"}
_PYTHON_PARMS = {"python", "pythoncode"}


def _code_only(text: str, name: str) -> str:
    """Code without its comments, so a comment that mentions another node doesn't count as
    reading it. VEX-style // and /* */ comments, or # comments for Python parms; text inside
    quotes is kept. Anything else (an HScript "script") is returned as it is."""
    lname = name.lower()
    if lname == "script":
        return text
    python = lname in _PYTHON_PARMS
    out, i, n, quote = [], 0, len(text), ""
    while i < n:
        c = text[i]
        if quote:
            out.append(c)
            if c == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if c == quote:
                quote = ""
            i += 1
            continue
        if c in "\"'":
            quote = c
            out.append(c)
            i += 1
            continue
        if python and c == "#":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if not python and text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if not python and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            out.append(" ")
            i = n if j < 0 else j + 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _reads_outside(text: str, name: str, inside_asset: bool = False) -> bool:
    code = _code_only(text, name)
    if inside_asset:
        # Inside a locked asset, <header> includes come from Houdini's own VEX library,
        # which the build in the fingerprint covers.
        code = _ANGLE_INCLUDE.sub("", code)
    return bool(_OUTSIDE.search(code))

FINGERPRINT_SCHEMA = 4      # 2: JSON-normal, long text hashed, locked assets read by contract;
                            # 3: object transforms, whole input sequences, key languages;
                            # 4: keys fixed when first named, CHOP exports, merges recorded
LONG_TEXT = 200             # longer strings are kept as a hash and their first line
SIDEFX_TEXT = 32            # in SideFX's assets and inside locked ones: longer = hash alone

# File parameters a node writes to, never reads, by (type, parameter), checked against the
# 22.0.508 node catalogue. The value is the toggle that would make the node read them back
# (DOP checkpoints can resume a simulation), or None when it never does.
_OUTPUT_FILE_PARMS = {
    ("mpmsolver", "checkpoint_basedir"): "savecheckpoints",
    ("mpmsolver", "checkpoint_basename"): "savecheckpoints",
    ("pyrosolver", "checkpoint_basedir"): "savecheckpoints",
    ("pyrosolver", "checkpoint_basename"): "savecheckpoints",
    ("vellumsolver", "checkpoint_basedir"): "savecheckpoints",
    ("vellumsolver", "checkpoint_basename"): "savecheckpoints",
    ("rbdbulletsolver", "checkpoint_basedir"): "savecheckpoints",
    ("rbdbulletsolver", "checkpoint_basename"): "savecheckpoints",
    ("whitewatersolver", "checkpoint_basedir"): "savecheckpoints",
    ("whitewatersolver", "checkpoint_basename"): "savecheckpoints",
    ("flipsolver", "checkpoint_basedir"): "explicitcache",      # its own name for the toggle
    ("flipsolver", "checkpoint_basename"): "explicitcache",
    ("dopnet", "explicitcachename"): "explicitcache",
    ("Dop/output", "dopoutput"): None,      # the DOP Output node's .sim path, for the ROP
    ("Dop/rop_dop", "dopoutput"): None,     # the ROP inside it that writes that path
    # A cache node writes below this folder. It reads from it only while it loads from disk.
    ("filecache", "basedir"): "loadfromdisk",
    ("filecache", "basename"): "loadfromdisk",
    ("vellumio", "basedir"): "loadfromdisk",
    ("vellumio", "basename"): "loadfromdisk",
    ("rbdio", "basedir"): "loadfromdisk",
    ("rbdio", "basename"): "loadfromdisk",
}
_LOAD_GATE = "loadfromdisk"

# Code inside SideFX's locked assets that the code check flags, read and settled one by one.
# Keyed by (asset type, path inside the asset, parameter, sha256 of the text): any change to
# the text makes it unsettled again. Read on 22.0.508 (Dec 25, PC run 2).
_SETTLED_INSIDE = {
    ("Sop/mpmsource", "force_dirty_cache", "python",
     "081e3c50249852e006ba3e17c5d1656f7f6f6c166ffb28ed7e748b624a89dd0e"):
        "reads its own input, the asset's INPUT node and the asset's own parameters, all read "
        "here; it exists to make the solver notice those changes",
    ("Sop/mpmsolver", "force_dirty_cache_on_inital_state_change", "python",
     "e7944522b81048e91a5507da65e9147b4b0950ab6a2045b974a9d022cb6343f7"):
        "reads the state parameter of its input inside the asset, fixed by the definition",
}


# ------------------------------------------------------------------ fingerprint


def _type_id(node) -> str:
    t = node.type()
    try:
        return t.nameWithCategory()
    except Exception:  # noqa: BLE001 -- a stand-in or an old build
        _log.debug("smart_cache: skipped at line 61", exc_info=True)
        try:
            return f"{t.category().name()}/{t.name()}"
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 64", exc_info=True)
            return t.name()


def _keys(parm) -> Optional[List[Tuple[float, str]]]:
    try:
        keys = parm.keyframes()
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 71", exc_info=True)
        return None
    if not keys:
        return None
    out = []
    for k in keys:
        try:
            expr = k.expression() if k.isExpressionSet() else ""
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 79", exc_info=True)
            expr = ""
        try:
            value = k.value()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 83", exc_info=True)
            value = None
        shape = []
        for name in ("slope", "inSlope", "accel", "inAccel"):
            fn = getattr(k, name, None)
            try:
                shape.append(fn() if callable(fn) else None)
            except Exception:  # noqa: BLE001 -- a key without that handle
                _log.debug("smart_cache: key has no %s", name, exc_info=True)
                shape.append(None)
        lang = ""
        if expr:
            fn = getattr(k, "expressionLanguage", None)
            try:
                lang = str(fn()) if callable(fn) else "?"
            except Exception:  # noqa: BLE001 -- unknown language: never equal to a known one
                _log.debug("smart_cache: expression language unread", exc_info=True)
                lang = "?"
        out.append((float(k.frame()), f"{expr}|{value}|{shape}" + (f"|{lang}" if lang else "")))
    return sorted(out)


UNREAD = "unread"                     # key of the marker for a value the fingerprint can't read


def _unread(what: str) -> Dict[str, str]:
    return {UNREAD: what}


def is_unread(value: Any) -> bool:
    return isinstance(value, dict) and set(value) == {UNREAD}


def _jsonable(value: Any, depth: int = 0) -> Any:
    """``value`` as plain JSON data that changes whenever its content changes.

    Houdini's parm.eval() can return more than numbers and strings: a hou.Ramp for a ramp
    parameter, a dict or a hou.Geometry for a data parameter, enum values inside those. Each
    is read by its content. Anything not understood comes back as an unread marker, which
    the fingerprint lists as blind, so it can never look like "nothing changed".
    """
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if depth > 8:
        return _unread("nested too deep")
    if isinstance(value, (list, tuple)):
        return [_jsonable(v, depth + 1) for v in value]
    if isinstance(value, dict):
        return {str(k): _jsonable(v, depth + 1) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (bytes, bytearray)):
        return {"sha256": hashlib.sha256(bytes(value)).hexdigest()}
    kind = type(value).__name__
    if all(callable(getattr(value, n, None)) for n in ("basis", "keys", "values")):   # hou.Ramp
        try:
            color = getattr(value, "isColor", None)
            return {"ramp": {"basis": [str(b) for b in value.basis()],
                             "keys": [float(k) for k in value.keys()],
                             "values": _jsonable(list(value.values()), depth + 1),
                             "color": bool(color()) if callable(color) else None,
                             "color_type": _color_type(value)}}
        except Exception as exc:  # noqa: BLE001
            _log.debug("smart_cache: ramp unread", exc_info=True)
            return _unread(f"{kind} ({type(exc).__name__})")
    data = getattr(value, "data", None)
    if callable(data) and callable(getattr(value, "points", None)):                  # hou.Geometry
        try:
            return {"geometry_sha256": hashlib.sha256(bytes(data())).hexdigest()}
        except Exception as exc:  # noqa: BLE001
            _log.debug("smart_cache: geometry unread", exc_info=True)
            return _unread(f"{kind} ({type(exc).__name__})")
    name = getattr(value, "name", None)
    if kind == "EnumValue" and callable(name):                                     # hou enums
        try:
            return {"enum": str(value)}
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: enum unread", exc_info=True)
    return _unread(kind)


def _color_type(ramp) -> Optional[str]:
    fn = getattr(ramp, "colorType", None)
    try:
        return str(fn()) if callable(fn) else None
    except Exception:  # noqa: BLE001 -- a float ramp has no colour space
        _log.debug("smart_cache: ramp colour type unread", exc_info=True)
        return None


def _raw(parm) -> Any:
    """The parameter as written, never evaluated through an expression."""
    keys = _keys(parm)
    if keys is not None:
        return {"keys": keys}
    try:
        return parm.unexpandedString()
    except Exception:  # noqa: BLE001 -- not a string parm
        _log.debug("smart_cache: not a string parm", exc_info=True)
    try:
        value = parm.eval()
    except Exception as exc:  # noqa: BLE001
        _log.debug("smart_cache: parm unread", exc_info=True)
        return _unread(type(exc).__name__)
    return _jsonable(value)


def _env(text: str, hou) -> Dict[str, str]:
    """Environment variables a string uses, with their values now."""
    out = {}
    for name in _VAR.findall(text):
        if name in _HOUDINI_VARS:
            continue
        value = None
        getenv = getattr(hou, "getenv", None)
        if callable(getenv):
            try:
                value = getenv(name)
            except Exception:  # noqa: BLE001
                _log.debug("smart_cache: skipped at line 116", exc_info=True)
                value = None
        out[name] = value if value is not None else os.environ.get(name, "")
    return out


def _file_stamp(path: str) -> Optional[List[int]]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_mtime_ns, st.st_size]


def _is_file_parm(parm, hou) -> bool:
    try:
        t = parm.parmTemplate()
        return t.stringType() == hou.stringParmType.FileReference
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 134", exc_info=True)
        return False


def _hda(node) -> Optional[Dict[str, Any]]:
    try:
        definition = node.type().definition()
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 141", exc_info=True)
        return None
    if definition is None:
        return None
    path = ""
    try:
        path = definition.libraryFilePath()
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 148", exc_info=True)
        pass
    stamp = _file_stamp(path) if path and os.path.isfile(path) else None
    try:
        modified = int(definition.modificationTime())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 153", exc_info=True)
        modified = None
    return {"library": os.path.basename(path), "stamp": stamp, "modified": modified,
            "sidefx": _under_hfs(path)}


def _under_hfs(path: str) -> bool:
    """Whether an asset library ships with Houdini (under $HFS)."""
    hfs = os.environ.get("HFS") or ""
    if not path:
        return False
    if not hfs:                                 # no $HFS: the install folder's own name
        low = path.replace("\\", "/").lower()
        return "side effects software/" in low and "/houdini/otls/" in low
    try:
        a = os.path.normcase(os.path.abspath(path))
        b = os.path.normcase(os.path.abspath(hfs))
        return os.path.commonpath([a, b]) == b
    except ValueError:                          # another drive on Windows
        return False


def _locked(node) -> bool:
    try:
        return bool(node.isLockedHDA())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 161", exc_info=True)
        return True


def _inner_outputs(node, blind: Optional[list] = None) -> list:
    """Where a network's result comes from: its display or output node(s). In an object
    both count: which one an Object Merge of the object takes isn't settled here, and reading
    one too many can only call a cache out of date, never up to date (review, Dec 25)."""
    try:
        outs = [k for k in node.children() if k.type().name() in ("output", "dopoutput")]
    except AttributeError:                      # not a network at all
        outs = []
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: children unread", exc_info=True)
        if blind is not None:
            blind.append({"path": node.path(), "why": "its contents could not be read"})
        outs = []
    if outs and not _is_object(node):           # an Output node wins over the display flag
        return sorted(outs, key=lambda n: n.path())
    found = sorted(outs, key=lambda n: n.path())
    for getter in ("displayNode", "renderNode"):
        fn = getattr(node, getter, None)
        if callable(fn):
            try:
                n = fn()
            except Exception:  # noqa: BLE001
                _log.debug("smart_cache: skipped at line 173", exc_info=True)
                n = None
            if n is not None and n not in found:
                found.append(n)
    if not found:
        try:
            kids = node.children()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 180", exc_info=True)
            kids = []
        outs = [k for k in kids if k.type().name() in ("output", "dopoutput")]
        found = outs or [k for k in kids if not k.outputs()] if kids else []
    return found


def _references(node) -> list:
    fn = getattr(node, "references", None)
    if not callable(fn):
        return []
    try:
        refs = list(fn(include_children=False))
    except TypeError:
        try:
            refs = list(fn())
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 196", exc_info=True)
            return []
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 198", exc_info=True)
        return []
    return sorted(refs, key=_content_key)


def _content_key(node) -> str:
    """Order references by what they are, so renaming one doesn't reorder them."""
    try:
        parms = sorted((p.name(), json.dumps(_raw(p), default=str)) for p in node.parms())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: reference parms unread", exc_info=True)
        parms = []
    return json.dumps([_type_id(node), parms])


def _store(value: Any, sidefx: bool = False) -> Any:
    """What a record keeps of a value: plain JSON, long text as a hash and its first line.
    With ``sidefx`` (a SideFX asset, or a node inside a locked asset) any text longer than
    SIDEFX_TEXT is kept as a hash alone, so none of SideFX's own text lands in a record."""
    if isinstance(value, float) and value != value:
        return "nan"                            # NaN never equals itself
    if isinstance(value, str):
        if len(value) <= (SIDEFX_TEXT if sidefx else LONG_TEXT):
            return value
        digest = hashlib.sha256(value.encode("utf-8")).hexdigest()
        if sidefx:
            return {"text_sha256": digest, "length": len(value)}
        first = value.strip().splitlines()[0][:80] if value.strip() else ""
        return {"text_sha256": digest, "first": first, "length": len(value)}
    if isinstance(value, (list, tuple)):
        return [_store(v, sidefx) for v in value]
    if isinstance(value, dict):
        if "text_sha256" in value:
            return dict(value)
        return {str(k): _store(v, sidefx) for k, v in value.items()}
    return value


def normal(fp: Any) -> Any:
    """A fingerprint exactly as it reads back from a saved record: JSON types (lists, not
    tuples) and long text hashed. Both sides of every comparison go through this."""
    out = json.loads(json.dumps(fp, default=str))
    if not isinstance(out, dict):
        return out
    for entry in (out.get("nodes") or {}).values():
        if isinstance(entry, dict) and "parms" in entry:
            entry["parms"] = _store(entry["parms"], bool(entry.get("sidefx_text")))
    if "own" in out:
        out["own"] = _store(out["own"])
    return out


_NOT_SETTINGS = {"Folder", "FolderSet", "Button", "Separator", "Label"}


def _skip_parm(parm) -> bool:
    """Parms that are not settings: SYNAPSE's own spare parms, and folder tabs (their value is
    which tab is open), buttons, separators and labels."""
    try:
        if parm.name().startswith("synapse_"):
            return True
        kind = parm.parmTemplate().type()
        return getattr(kind, "name", lambda: str(kind))() in _NOT_SETTINGS
    except Exception:  # noqa: BLE001 -- unknown template: keep the parm
        _log.debug("smart_cache: template unread", exc_info=True)
        return False


def _base_type(node) -> Tuple[str, str]:
    tid = _type_id(node)
    cat, _, name = tid.rpartition("/")
    return cat, name.split("::")[0]


def _output_gate(node, name: str):
    """(True, gate) when ``name`` is a path ``node`` writes to; gate is the toggle that would
    make it read the files back, or None."""
    return _type_output_gate(_type_id(node), name)


def _type_output_gate(type_id: str, name: str):
    cat, _, base = type_id.rpartition("/")
    base = base.split("::")[0]
    for key in ((base, name), (f"{cat}/{base}", name)):
        if key in _OUTPUT_FILE_PARMS:
            return True, _OUTPUT_FILE_PARMS[key]
    return False, None


_CH_REF = re.compile(r'^\s*chs?\(\s*["\']((?:\.\./)*)(\w+)["\']\s*\)\s*$')


def _followed_text(node, parm, depth: int = 0) -> Optional[str]:
    """The text a keyed parm takes when its only key is a plain ch("../name") or
    chs("../name"): the named parm's own text, followed the same way. None for any other
    expression. Reads text only; evaluates nothing."""
    try:
        keys = parm.keyframes()
        if len(keys) != 1 or not keys[0].isExpressionSet() or depth > 8:
            return None
        m = _CH_REF.match(keys[0].expression() or "")
        if not m:
            return None
        target = node
        for _ in range(len(m.group(1)) // 3):
            target = target.parent()
        tp = target.parm(m.group(2))
        if tp is None:
            return None
        if tp.keyframes():
            return _followed_text(target, tp, depth + 1)
        return tp.unexpandedString()
    except Exception:  # noqa: BLE001 -- anything unclear stays an expression
        _log.debug("smart_cache: reference not followed", exc_info=True)
        return None


def _gate_on(node, gate: Optional[str], depth: int = 0) -> bool:
    """Whether the toggle is on now, read without evaluating any expression (an expression
    could cook). A plain ch("../name") is followed to the parm it names; anything else, or
    anything unreadable, counts as on."""
    if gate is None:
        return False
    try:
        p = node.parm(gate)
        if p is None:
            return False
        keys = p.keyframes()
        if not keys:
            return bool(p.eval())
        expr = keys[0].expression() if len(keys) == 1 and keys[0].isExpressionSet() else ""
        m = _CH_REF.match(expr or "")
        if not m or depth > 8:
            return True
        target = node
        for _ in range(len(m.group(1)) // 3):
            target = target.parent()
        return _gate_on(target, m.group(2), depth + 1)
    except Exception:  # noqa: BLE001 -- unknown: assume the files can be read back
        _log.debug("smart_cache: gate %s unread", gate, exc_info=True)
        return True


def _is_locked_asset(node) -> bool:
    try:
        return node.type().definition() is not None and bool(node.isLockedHDA())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: lock unread", exc_info=True)
        return False


def _editable_inside(node) -> bool:
    fn = getattr(node, "isEditableInsideLockedHDA", None)
    try:
        return bool(fn()) if callable(fn) else False
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: editable flag unread", exc_info=True)
        return False


def _outer_locked(node):
    """The outermost locked asset ``node`` sits inside, or None."""
    found, p = None, None
    try:
        p = node.parent()
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: parent unread", exc_info=True)
    while p is not None:
        if _is_locked_asset(p):
            found = p
        try:
            p = p.parent()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: parent unread", exc_info=True)
            p = None
    return found


def _file_reads(node, parm, raw: str, frames, hou):
    """(stamps or None, blind reason or None) for a file parameter the node reads."""
    name = parm.name()
    is_out, gate = _output_gate(node, name)
    if is_out and not (gate == _LOAD_GATE and _gate_on(node, gate)):
        if _gate_on(node, gate):
            return None, (f"it saves checkpoints to {name} ({gate} is on), and a simulation can "
                          f"resume from them")
        return None, None                      # written by the node, never read
    if "`" in raw:
        return None, f"its file {name} is made by an expression"
    if "<UDIM>" in raw or "%(UDIM)" in raw or "<udim>" in raw:
        return None, f"its file {name} is a set of UDIM tiles, not read one by one here"
    expand = getattr(getattr(hou, "text", None), "expandString", None)
    if _RUN_ON_VAR.search(raw):
        return None, (f"its file {name} has a frame variable running on into a name "
                      f"(write ${{F4}}_ to keep them apart)")
    if _SEQUENCE_VAR.search(raw):
        # A sequence: a simulation can read frames outside the cache's own range (pre-roll,
        # a time shift), so every file of the sequence on disk counts. The text around the
        # frame number is matched as it is, so a folder named "sh[1]" is not a pattern.
        pieces = [expand(t) if callable(expand) else t for t in _SEQUENCE_VAR.split(raw)]
        pattern = "*".join(glob.escape(t) for t in pieces)
        if not os.path.isabs(pattern):
            return None, f"its file {name} is a relative path"
        found = sorted(glob.glob(pattern))
        digest = hashlib.sha256(json.dumps([(os.path.basename(f), _file_stamp(f))
                                            for f in found]).encode("utf-8")).hexdigest()
        return {"sequence": len(found), "sha256": digest}, None
    p = expand(raw) if callable(expand) else raw
    if p and not os.path.isabs(p) and not p.startswith("op:"):
        found = _on_houdini_path(p, hou)
        if found is None:
            return None, f"its file {name} is a relative path, read from wherever Houdini runs"
        if _under_hfs(found):
            return {"ships_with_houdini": p.replace("\\", "/")}, None   # the build covers it
        return {"found": found.replace("\\", "/"), "stamp": _file_stamp(found)}, None
    return _file_stamp(p), None


# Where Houdini looks up a relative file by kind, under each folder of its path: OpenCL
# kernels (gasopencl kernelfile "sim/mpm.cl"), pictures (scatter "default.pic"), VEX
# includes (snippet "spherepack.h"). Found on 22.0.508 in houdini/ocl, houdini/pic and
# houdini/vex/include; hou.findFile() doesn't find them by the bare name (PC run 4).
_SEARCH_DIRS = ("", "ocl/", "pic/", "vex/include/", "vex/")


def _on_houdini_path(rel: str, hou) -> Optional[str]:
    rel = rel.replace("\\", "/").lstrip("./") if not rel.startswith("../") else rel
    if rel.startswith("../"):
        return None
    find = getattr(hou, "findFile", None)
    hfs = os.environ.get("HFS") or ""
    for sub in _SEARCH_DIRS:
        cand = sub + rel
        if callable(find):
            try:
                hit = find(cand)
                if hit:
                    return str(hit)
            except Exception:  # noqa: BLE001 -- hou.OperationFailed: not on the path
                _log.debug("smart_cache: %s not on Houdini's path", cand, exc_info=True)
        if hfs:
            full = os.path.join(hfs, "houdini", *cand.split("/"))
            if os.path.isfile(full):
                return full
    return None


def _contains(outer, node) -> bool:
    """Whether ``node`` sits somewhere inside ``outer``."""
    return node.path().startswith(outer.path().rstrip("/") + "/")


def _contents(asset, hou) -> Optional[list]:
    """Every node inside a locked asset, walked level by level, syncing each delayed
    definition (a nested locked asset Houdini hasn't loaded yet) before listing its children.

    On 22.0.508, right after a load, children(), allSubChildren() (also with
    recurse_in_locked_nodes) and reading definitions or parms left the MPM solver at 135
    nodes and the source at 0; syncing every delayed node on the way gave 535 and 744
    (152 syncs, 0.28 s), the same on every later reading, with no cooks or undo entries
    (PC run 4). Undo is off while syncing."""
    out, todo, seen = [], [asset], set()
    disabler = getattr(getattr(hou, "undos", None), "disabler", None)
    try:
        while todo:
            n = todo.pop()
            if n.path() in seen:
                continue
            seen.add(n.path())
            delayed = getattr(n, "isDelayedDefinition", None)
            try:
                if callable(delayed) and delayed():
                    if callable(disabler):
                        with disabler():
                            n.syncDelayedDefinition()
                    else:
                        n.syncDelayedDefinition()
            except Exception:  # noqa: BLE001 -- the walk below still lists what it can
                _log.debug("smart_cache: delayed definition not synced", exc_info=True)
            kids = list(n.children())
            out += kids
            todo += kids
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: asset contents unread", exc_info=True)
        return None
    return sorted(out, key=lambda n: n.path())


def _add_object_space(node, key, slot, entry) -> None:
    """``node`` applies its object's world transform: read that object for its transform."""
    try:
        obj = _object_of(node.parent())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: object unread", exc_info=True)
        obj = None
    if obj is None:
        return
    entry.setdefault("object_space", []).append(slot(obj, f"{key}>w", xform=True))


def _read_inside(asset, frames, hou, blind, todo, key, xform_keys=None) -> Dict[str, Any]:
    """What a locked asset's contents depend on beyond its definition and its own parameters:
    files its nodes read, code that reads elsewhere (unless settled above), references out of
    the asset, and nodes the asset leaves editable (read in full)."""
    base = asset.path().rstrip("/") + "/"
    cat_type = "/".join(_base_type(asset))
    files: Dict[str, Any] = {}
    settled: List[str] = []
    space: List[str] = []
    subs = _contents(asset, hou)
    if subs is None:
        blind.append({"path": asset.path(), "why": "its contents could not be read"})
        return {"read": False}
    for sub in subs:
        rel = sub.path()[len(base):]
        if _editable_inside(sub):
            todo.append((sub, f"{key}/e:{rel}"))
            continue
        try:
            sub_parms = sub.parms()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: inner parms unread", exc_info=True)
            sub_parms = []
        for parm in sub_parms:
            name = parm.name()
            code = name.lower() in _CODE_PARMS
            if not code and not _is_file_parm(parm, hou):
                continue
            keyed = _keys(parm) is not None
            raw = None
            if keyed:
                raw = _followed_text(sub, parm)    # chs("../snippet"): read that text instead
                keyed = raw is None
            else:
                try:
                    raw = parm.unexpandedString()
                except Exception:  # noqa: BLE001 -- not a string parm: not code, not a path
                    _log.debug("smart_cache: inner parm not a string", exc_info=True)
                    continue
            if keyed:
                is_out, gate = _output_gate(sub, name)
                if not (is_out and not _gate_on(sub, gate)):
                    blind.append({"path": sub.path(), "why": f"its {'code' if code else 'file'} "
                                                             f"{name} is set by an expression"})
                continue
            if code:
                if not _reads_outside(raw, name, inside_asset=True):
                    continue
                digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
                why = _SETTLED_INSIDE.get((cat_type, rel, name, digest))
                if why:
                    settled.append(f"{rel} {name}: {why}")
                else:
                    blind.append({"path": sub.path(), "why": f"its {name} code reads data from "
                                                             f"outside its inputs"})
                continue
            if not raw.strip():
                continue
            stamps, why = _file_reads(sub, parm, raw, frames, hou)
            if why:
                blind.append({"path": sub.path(), "why": why})
            elif stamps is not None or not _output_gate(sub, name)[0]:
                files[f"{rel}:{name}"] = stamps
        # Paths its definition writes that lead out of the asset. A lookup worked out when it
        # runs is fixed by the definition and the asset's parameters, both read.
        links, _missing = _authored_links(sub, hou)
        for j, ref in enumerate(links):
            if ref.path().startswith(base) or ref.path() == asset.path():
                continue
            k = f"{key}>i:{rel}" + (f"#{j}" if j else "")
            if xform_keys is not None and _contains(ref, asset):
                xform_keys.add(k)               # a network the asset sits in: parameters only
            todo.append((ref, k))
            if xform_keys is not None and _base_type(sub)[1] == "object_merge" \
                    and not _is_object(ref):
                theirs, mine = _object_of(ref), _object_of(asset)
                if theirs is not None and (mine is None or theirs.path() != mine.path()):
                    xform_keys.add(k + ">w")    # what it merges arrives in its object's space
                    todo.append((theirs, k + ">w"))
        if xform_keys is not None and _uses_object_transform(sub):
            space.append(rel)
            obj = _object_of(asset)
            if obj is not None:
                xform_keys.add(f"{key}>w:{rel}")
                todo.append((obj, f"{key}>w:{rel}"))
    out = {"read": True, "files": files, "settled": sorted(settled), "nodes": len(subs)}
    if space:
        out["object_space"] = sorted(space)
    return out


def _override_chop(parm):
    """The CHOP node a parameter's value is exported from, None when it has none, or False
    when that can't be read."""
    fn = getattr(parm, "overrideTrack", None)
    if not callable(fn):
        return None
    try:
        track = fn()
        return track.chopNode() if track is not None else None
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: override track unread", exc_info=True)
        return False


def _safe_parms(node) -> list:
    try:
        return list(node.parms())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: parms unread", exc_info=True)
        return []


def _safe_inputs(node) -> list:
    try:
        return list(node.inputs())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: inputs unread", exc_info=True)
        return []


def _is_object(node) -> bool:
    cat = _type_id(node).partition("/")[0]
    return cat in ("Object", "Obj")


def _object_of(node):
    """The object a node sits in (or the node itself if it is an object), or None."""
    n = node
    for _ in range(64):
        if n is None:
            return None
        if _is_object(n):
            return n
        try:
            n = n.parent()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: parent unread", exc_info=True)
            return None
    return None


_XFORM_TOKENS = ("none", "local", "object")     # object_merge xformtype, 22.0.508 catalogue


def _merge_transforms(node, blind) -> Tuple[List[Any], List[Any]]:
    """(objects whose transforms an Object Merge applies, the nodes it merges). The objects:
    each source's object, and with "Into This Object" its own object, with "Into Specified
    Object" the one named. With "None" only the merged nodes count."""
    targets: List[Any] = []
    try:
        xp = node.parm("xformtype")
        mode = "object"
        if xp is not None:
            raw = _raw(xp)
            if isinstance(raw, int) and 0 <= raw < len(_XFORM_TOKENS):
                mode = _XFORM_TOKENS[raw]
            elif isinstance(raw, str) and raw in _XFORM_TOKENS:
                mode = raw
        objs = []
        for parm in node.parms():
            name = parm.name()
            if not re.fullmatch(r"objpath\d+", name):
                continue
            text = _raw(parm)
            if not isinstance(text, str) or not text.strip():
                if not isinstance(text, str):
                    blind.append({"path": node.path(), "why": f"its {name} is set by an "
                                                             f"expression"})
                continue
            if any(c in text for c in "*?`[ ") or _VAR.search(text):
                blind.append({"path": node.path(), "why": f"its {name} names objects by a "
                                                         f"pattern or an expression"})
                continue
            target = node.node(text)
            if target is None:
                continue
            targets.append(target)
            if mode == "none":
                continue
            obj = _object_of(target)
            if obj is not None:
                objs.append(obj)
        if mode == "none":
            return [], targets
        dest = _object_of(node) if mode == "local" else None
        if mode == "object":
            xpath = node.parm("xformpath")
            text = _raw(xpath) if xpath is not None else ""
            if isinstance(text, str) and text.strip():
                if "`" in text or _VAR.search(text):
                    blind.append({"path": node.path(), "why": "its xformpath is made by an "
                                                             "expression"})
                else:
                    dest = node.node(text)
        if dest is not None:
            objs.append(dest)
        return objs, targets
    except Exception:  # noqa: BLE001 -- unreadable: say so rather than skip it
        _log.debug("smart_cache: object merge unread", exc_info=True)
        blind.append({"path": node.path(), "why": "its object transforms could not be read"})
        return [], targets


# ------------------------------------------------------------------ authored links
#
# What else a node reads, taken from what the artist wrote: node-path parameters, op: paths
# and the node paths in expressions. Never from node.references(): on 22.0.508 that also
# lists links Houdini makes while cooking (a DOP Import links to its object after a cook and
# loses it when a solver parameter changes), so the list would change with no edit.

_CH_FUNCS = (r"ch|chs|chf|chi|chv|chp|chsraw|chexpr|chexprf|chexprt|chramp|chrampderiv|"
             r"chsop|chsoplist|chexist|cht|"
             # CHOP channels, "/obj/motion/wave1/chan1": the node is the path's parent
             r"chop\w*")
_CH_LITERAL = re.compile(r"\b(?:" + _CH_FUNCS + r")\s*\(\s*([\"'])([^\"']*)\1")
# Any other quoted text that reads as a node path.
_PATH_LITERAL = re.compile(r"([\"'])((?:op:)?(?:/[A-Za-z_]|\.\./|\./)[^\"'\s]*)\1")
# A node lookup whose path is worked out when it runs: it can't be followed by reading.
_DYNAMIC_HSCRIPT = re.compile(
    r"\b(?:" + _CH_FUNCS + r"|point|prim|detail|vertex|npoints|nprims|npointsgroup|"
    r"nprimsgroup|bbox|centroid|origin|optransform|opexist|opflag|pointavg|"
    r"detailattrib\w*|pointattrib\w*|primattrib\w*|vertexattrib\w*)"
    r"\s*\(\s*(?:(?![\"'\d.\-)]|opinputpath\s*\()|"
    # a path that only starts with quoted text: point("../" + chs("which"), ...)
    r"(?P<q>[\"'])[^\"']*(?P=q)\s*\+)")
_PY_NODE = re.compile(r"(?:\bhou|\))\.node\s*\(\s*([\"'])([^\"']*)\1")
_PY_PARM = re.compile(r"(?:\bhou|\))\.(?:parm|parmTuple|ch|evalParm|evalParmTuple)"
                      r"\s*\(\s*([\"'])([^\"']*)\1")
_PY_DYNAMIC = re.compile(r"(?:\bhou\.(?:node|parm|parmTuple|ch|evalParm|evalParmTuple|"
                         r"nodes|item|items|selectedNodes|nodeBySessionId)|"
                         r"\.(?:node|parm|parmTuple|evalParm|evalParmTuple|glob|recursiveGlob))"
                         r"\s*\(\s*(?![\"'])|\.parent\s*\(")


def _named_nodes(text: str, node_rx, parm_rx) -> List[str]:
    """Node paths in ``text``: each node lookup, the node part of each parm lookup
    ("path/parm"), and any other quoted text that reads as a node path."""
    out, spans = [], []
    for rx, parm in ((node_rx, False), (parm_rx, True)):
        if rx is None:
            continue
        for m in rx.finditer(text):
            ref = m.group(2)
            spans.append(m.span(2))
            if not parm:
                out.append(ref)
            elif "/" in ref:
                out.append(ref.rsplit("/", 1)[0] or "/")
    for m in _PATH_LITERAL.finditer(text):
        if not any(a <= m.start(2) < b for a, b in spans):
            out.append(m.group(2))
    return out


def _expression_links(text: str, python: bool) -> Tuple[List[str], bool]:
    """(node paths an expression names, whether it also looks a node up by a path it works
    out when it runs)."""
    if python:
        return _named_nodes(text, _PY_NODE, _PY_PARM), bool(_PY_DYNAMIC.search(text))
    return _named_nodes(text, None, _CH_LITERAL), bool(_DYNAMIC_HSCRIPT.search(text))


def _string_type(parm, hou) -> str:
    try:
        st = parm.parmTemplate().stringType()
    except Exception:  # noqa: BLE001 -- not a string parm
        _log.debug("smart_cache: string type unread", exc_info=True)
        return ""
    for name in ("NodeReference", "NodeReferenceList", "FileReference"):
        if st == getattr(getattr(hou, "stringParmType", None), name, object()):
            return name
    return ""


def _resolve(node, text: str):
    text = text[3:] if text.startswith("op:") else text
    if not text or any(c in text for c in "*?[`$@^"):
        return None
    try:
        return node.node(text)
    except Exception:  # noqa: BLE001 -- not a path after all
        _log.debug("smart_cache: path %s not resolved", text, exc_info=True)
        return None


def _authored_links(node, hou, blind: Optional[list] = None, skip: Sequence[str] = (),
                    patterns: bool = True, keys_of=None) -> Tuple[List[Any], List[str]]:
    """(the nodes ``node``'s parameters name, the paths named that don't exist now).

    With ``blind`` given, a lookup whose node path is only known when it runs, or a node
    parameter that names nodes by a pattern or an expression, is added to it. ``keys_of`` reads a
    parameter's keys in place of keyframes(), which runs their expressions; None from it: not read."""
    found: Dict[str, Any] = {}
    missing: List[str] = []

    def add(text: str):
        target = _resolve(node, text.strip())
        if target is None:
            if text.strip() and not any(c in text for c in "*?[`$@^"):
                missing.append(text.strip())
            return
        if target.path() != node.path():
            found.setdefault(target.path(), target)

    def why(reason: str):
        if blind is not None:
            blind.append({"path": node.path(), "why": reason})

    for parm in _safe_parms(node):
        name = parm.name()
        if _skip_parm(parm) or name in skip:
            continue
        try:
            keys = keys_of(parm) if keys_of else parm.keyframes()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: keys unread", exc_info=True)
            keys = []
        if keys is None:
            why(f"its {name} has keys that can't be read without running them")
            continue
        if keys:
            for k in keys:
                try:
                    if not k.isExpressionSet():
                        continue
                    expr = k.expression() or ""
                    lang = getattr(k, "expressionLanguage", None)
                    python = "python" in str(lang() if callable(lang) else "").lower()
                except Exception:  # noqa: BLE001 -- unreadable key: the parm is stored anyway
                    _log.debug("smart_cache: key unread", exc_info=True)
                    continue
                paths, dynamic = _expression_links(expr, python)
                for path in paths:
                    add(path)
                if dynamic:
                    why(f"its {name} looks up a node by a path worked out when it runs")
            continue
        try:
            text = parm.unexpandedString()
        except Exception:  # noqa: BLE001 -- not a string parm: names no node
            _log.debug("smart_cache: %s is not a string parm", name, exc_info=True)
            continue
        if not text.strip():
            continue
        for expr in re.findall(r"`([^`]*)`", text):
            paths, dynamic = _expression_links(expr, False)
            for path in paths:
                add(path)
            if dynamic:
                why(f"its {name} looks up a node by a path worked out when it runs")
        kind = _string_type(parm, hou)
        if kind in ("NodeReference", "NodeReferenceList"):
            if "`" in text or any(c in text for c in "*?[@^") or _VAR.search(text):
                if patterns and not _base_type(node)[1].startswith("dopimport"):
                    why(f"its {name} names nodes by a pattern or an expression")
                continue
            for token in (text.split() if kind == "NodeReferenceList" else [text]):
                add(token)
        elif text.startswith("op:") and "`" not in text:
            add(text)
        elif kind == "" and _PLAIN_NODE_PATH.fullmatch(text.strip()):
            # A plain text parameter holding a node path, as an asset's "target" that its
            # inside reads with chs(): followed when it names a node, and never the network
            # the node sits in (a "/obj" would be every object).
            target = _resolve(node, text.strip())
            if target is not None and target.path() != node.path() \
                    and not _contains(target, node):
                found.setdefault(target.path(), target)
    return [found[p] for p in sorted(found)], sorted(set(missing))


_PLAIN_NODE_PATH = re.compile(r"(?:/[A-Za-z_][\w.\-]*)+|(?:\.\./)+[A-Za-z_][\w./\-]*")


# Nodes that can apply their object's world transform to what they make, by (type, toggle):
# the DOP Import puts DOP results back in its object's space ("Preserve World Space
# Positions", on by default). 22.0.508 catalogue: only dopimport and dopimport::2.0 have it.
_OBJECT_SPACE = {("Sop", "dopimport"): "keepworldspacepos"}


# A fresh mpmsolver's inner DOP Imports name their network as `stamps("..", "DOPNET",
# "../..")`: the default, ../.., is the mpmsolver inside the same object (PC run 6).
_STAMPS_DEFAULT = re.compile(r'^\s*`\s*stamps\(\s*"[^"`]*"\s*,\s*"[^"`]*"\s*,'
                             r'\s*"([^"`]*)"\s*\)\s*`\s*$')


def _uses_object_transform(node) -> bool:
    """Whether the object's transform reaches what ``node`` makes. A DOP Import whose DOP
    network sits in its own object (a SOP-level solver, as MPM's) works in that object's
    space both ways: on 22.0.508 moving and turning the object changed no point of the
    sand pile at frames 4, 8 and 12 (PC run 5). Unknown networks count as reaching it."""
    gate = _OBJECT_SPACE.get(_base_type(node))
    if gate is None or not _gate_on(node, gate):
        return False
    try:
        p = node.parm("doppath")
        text = p.unexpandedString() if p is not None and not p.keyframes() else ""
        m = _STAMPS_DEFAULT.match(text)
        if m:
            text = m.group(1)       # outside a copy stamp, stamps() gives its default
        net = node.node(text) if text and "`" not in text and not _VAR.search(text) else None
    except Exception:  # noqa: BLE001 -- unreadable: assume the transform reaches it
        _log.debug("smart_cache: doppath unread", exc_info=True)
        net = None
    if net is None:
        return True
    mine, theirs = _object_of(node), _object_of(net)
    return mine is None or theirs is None or mine.path() != theirs.path()


def _pretransform(node) -> Optional[List[float]]:
    fn = getattr(node, "preTransform", None)
    try:
        return [float(x) for x in fn().asTuple()] if callable(fn) else None
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: pre-transform unread", exc_info=True)
        return None


def _strings(values):
    for v in values:
        if isinstance(v, str):
            yield v
        elif isinstance(v, dict):
            yield from _strings(v.values())
        elif isinstance(v, (list, tuple)):
            yield from _strings(v)


def _scene(hou) -> Dict[str, Any]:
    """Scene settings a simulation depends on: frames per second and the frame range
    ($FSTART, $FEND), which expressions such as a start frame read."""
    out: Dict[str, Any] = {}
    try:
        out["fps"] = float(hou.fps())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: fps unread", exc_info=True)
    try:
        out["range"] = [float(x) for x in hou.playbar.frameRange()]
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: frame range unread", exc_info=True)
    return out


def fingerprint(cache_node, hou, frames: Optional[Sequence[int]] = None) -> Dict[str, Any]:
    """Everything that feeds ``cache_node``, by parameters only. Cooks nothing.

    ``nodes`` maps a key made from the node's place in the graph ("0", "0.1", "0>r0", ...)
    to what was read; ``blind`` lists nodes whose result depends on data the fingerprint
    can't see, each with the reason.
    """
    nodes: Dict[str, Dict[str, Any]] = {}
    blind: List[Dict[str, str]] = []
    # Each node gets one key per way it is read (in full, or for its transform only), fixed
    # the first time anything names it, so a wire or a link always records which node it
    # leads to, also when that node is still waiting to be read (review, Dec 25).
    slots: Dict[Tuple[str, bool], str] = {}
    done: set = set()
    todo: List[Tuple[Any, str]] = []
    xform_keys: set = set()                 # keys of objects read for their transform only

    def slot(target, proposed: str, xform: bool = False) -> str:
        k = slots.setdefault((target.path(), xform), proposed)
        if xform:
            xform_keys.add(k)
        if k not in done:
            todo.append((target, k))
        return k
    first_inputs = [n for n in cache_node.inputs() if n is not None]
    for i, n in enumerate(first_inputs):
        todo.append((n, str(i)))
    cut = False
    while todo:
        node, key = todo.pop(0)
        path = node.path()
        mode = key in xform_keys
        key = slots.setdefault((path, mode), key)
        if key in done:
            continue
        done.add(key)
        if mode:
            # An object read for its transform only: its parameters, its pre-transform, its
            # parent objects (inputs) and the object subnets around it. Not its contents.
            entry = {"path": path, "type": _type_id(node), "transform_only": True,
                     "parms": {}, "inputs": []}
            for parm in _safe_parms(node):
                if not _skip_parm(parm):
                    entry["parms"][parm.name()] = _raw(parm)
            entry["pretransform"] = _pretransform(node)
            ups = [n for n in (_safe_inputs(node)) if n is not None]
            try:
                around = node.parent()
            except Exception:  # noqa: BLE001
                _log.debug("smart_cache: parent unread", exc_info=True)
                around = None
            if around is not None and _is_object(around):
                ups.append(around)
            for j, up in enumerate(ups):
                entry["inputs"].append(slot(up, f"{key}.{j}", xform=True))
            # Its light masks and other patterns don't move it: only its transform is read.
            links, missing = _authored_links(node, hou, blind, patterns=False)
            entry["links"] = []
            for j, ref in enumerate(links):
                # a look-at or path object: its transform; anything else in full
                entry["links"].append(slot(ref, f"{key}>r{j}", xform=_is_object(ref)))
            entry["links"] += ["?" + m for m in missing]
            nodes[key] = entry
            continue
        outer = _outer_locked(node)
        if outer is not None and not _editable_inside(node):
            # Inside a locked asset: its definition and _read_inside cover it. Read the asset.
            slot(outer, f"{key}^")
            continue
        if len(nodes) >= MAX_NODES:
            cut = True
            break
        entry: Dict[str, Any] = {"path": path, "type": _type_id(node)}
        try:
            entry["bypass"] = bool(node.isBypassed())
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: bypass flag unread", exc_info=True)
            entry["bypass"] = False
        parms: Dict[str, Any] = {}
        files: Dict[str, Any] = {}
        env: Dict[str, str] = {}
        try:
            all_parms = node.parms()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: parms unread", exc_info=True)
            blind.append({"path": path, "why": "its parameters could not be read"})
            all_parms = []
        for parm in all_parms:
            if _skip_parm(parm):
                continue
            name = parm.name()
            raw = _raw(parm)
            parms[name] = raw
            chop = _override_chop(parm)
            if chop is False:
                blind.append({"path": path, "why": f"its {name} may be driven by a CHOP "
                                                   f"that could not be read"})
            elif chop is not None:
                # Exported from a CHOP: the value comes from that CHOP, so read it in full.
                entry.setdefault("chops", {})[name] = slot(chop, f"{key}>c:{name}")
            if isinstance(raw, dict) and "keys" in raw and _is_file_parm(parm, hou) \
                    and not _output_gate(node, name)[0]:
                text = _followed_text(node, parm)
                if text is None:
                    blind.append({"path": path, "why": f"its file {name} is set by an "
                                                       f"expression"})
                elif text.strip():
                    stamps, why = _file_reads(node, parm, text, frames, hou)
                    if why:
                        blind.append({"path": path, "why": why})
                    else:
                        files[name] = stamps
            if is_unread(raw):
                blind.append({"path": path, "why": f"its {name} could not be read "
                                                   f"({raw[UNREAD]})"})
            text = raw if isinstance(raw, str) else json.dumps(raw)
            env.update(_env(text, hou))
            if isinstance(raw, str) and name.lower() in _CODE_PARMS and _reads_outside(raw, name):
                blind.append({"path": path, "why": f"its {name} code reads data from outside "
                                                   f"its inputs"})
            if isinstance(raw, str) and raw.strip() and _is_file_parm(parm, hou):
                stamps, why = _file_reads(node, parm, raw, frames, hou)
                if why:
                    blind.append({"path": path, "why": why})
                elif stamps is not None or not _output_gate(node, name)[0]:
                    files[name] = stamps
        entry["parms"], entry["files"], entry["env"] = parms, files, env
        if any("$OS" in v or "opname(" in v or "${OS}" in v
               for v in _strings(parms.values())):
            entry["name"] = node.name()         # a value made from the node's own name
        hard = getattr(node, "isHardLocked", None)
        if callable(hard):
            try:
                entry["hard_locked"] = bool(hard())
            except Exception:  # noqa: BLE001
                _log.debug("smart_cache: lock flag unread", exc_info=True)
        hda = _hda(node)
        if hda is not None:
            entry["hda"] = hda
        if (hda or {}).get("sidefx") or outer is not None or "/e:" in key:
            entry["sidefx_text"] = True         # SideFX's own text: kept as hashes only
        if _base_type(node)[1] == "object_merge":
            objs, merged = _merge_transforms(node, blind)
            for j, target in enumerate(merged):          # what it merges, read in full
                entry.setdefault("merges", []).append(slot(target, f"{key}>m{j}"))
            for j, obj in enumerate(objs):
                entry.setdefault("transforms", []).append(slot(obj, f"{key}>x{j}", xform=True))
        if hda is not None and _locked(node):
            entry["inside"] = _read_inside(node, frames, hou, blind, todo, key, xform_keys)
        else:
            for j, inner in enumerate(_inner_outputs(node, blind)):
                todo.append((inner, f"{key}/{j}"))
        ins = []
        try:
            wires = node.inputs()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: inputs unread", exc_info=True)
            blind.append({"path": path, "why": "its inputs could not be read"})
            wires = []
        for j, n in enumerate(wires):
            if n is None or not hasattr(n, "path"):
                ins.append(None)
                continue
            ins.append(slot(n, f"{key}.{j}"))
        entry["inputs"] = ins
        skip = [p.name() for p in _safe_parms(node)
                if re.fullmatch(r"objpath\d+|xformpath", p.name())] \
            if _base_type(node)[1] == "object_merge" else []
        links, missing = _authored_links(node, hou, blind, skip=skip)
        entry["links"] = []
        for j, ref in enumerate(links):
            if ref.path() == cache_node.path():
                continue
            # A network it sits in: its parameters only. Its own contents (a control null
            # inside an unlocked subnet) are read in full: only its output chain was so far.
            entry["links"].append(slot(ref, f"{key}>r{j}", xform=_contains(ref, node)))
            if hda is not None and _locked(node) and not _is_object(ref):
                # What a locked asset does with a node it is given is out of sight: an Object
                # Merge inside would apply that node's object transform, so read it too.
                theirs, mine = _object_of(ref), _object_of(node)
                if theirs is not None and (mine is None or theirs.path() != mine.path()):
                    entry.setdefault("link_spaces", []).append(
                        slot(theirs, f"{key}>rw{j}", xform=True))
        entry["links"] += ["?" + m for m in missing]
        if _uses_object_transform(node):
            _add_object_space(node, key, slot, entry)
        nodes[key] = entry
    own = {}
    for name in ("f", "trange", "substeps", "timedependent", "filetype", "cachesim", "initsim",
                 "storage"):              # Vellum I/O: with the constraints, or without
        p = cache_node.parm(name) or cache_node.parmTuple(name)
        if p is not None:
            own[name] = _raw(p) if hasattr(p, "keyframes") else _jsonable(list(p.eval()))
            if is_unread(own[name]):
                blind.append({"path": cache_node.path(),
                              "why": f"its own {name} could not be read ({own[name][UNREAD]})"})
    build = ""
    try:
        build = hou.applicationVersionString()
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 300", exc_info=True)
        pass
    return normal({"schema": FINGERPRINT_SCHEMA, "nodes": nodes, "blind": blind, "own": own,
                   "scene": _scene(hou), "houdini": build, "cut_off": cut})


# ------------------------------------------------------------------ comparing


def _short(value: Any, width: int = 40) -> str:
    if isinstance(value, dict) and "text_sha256" in value:
        value = (f"{value['first']} ({value.get('length')} characters)" if value.get("first")
                 else f"text of {value.get('length')} characters, "
                      f"{value['text_sha256'][:8]}")
    text = value if isinstance(value, str) else json.dumps(value)
    return text if len(text) <= width else text[: width - 1] + "…"


def _key_change_frame(old: Any, new: Any) -> Optional[float]:
    """For a parm whose keyframes changed: the first frame whose value may differ.
    None when it isn't a keyframe-only change."""
    if not (isinstance(old, dict) and isinstance(new, dict) and "keys" in old and "keys" in new):
        return None
    a, b = [tuple(k) for k in old["keys"]], [tuple(k) for k in new["keys"]]
    for i in range(max(len(a), len(b))):
        if i >= len(a) or i >= len(b) or a[i] != b[i]:
            if i == 0:
                return -math.inf            # the first key: the value before it changes too
            return float(min(a[i - 1][0], b[i - 1][0]))
    return None


def compare(old: Mapping[str, Any], new: Mapping[str, Any]) -> Dict[str, Any]:
    """What changed between two fingerprints, in words, and from which frame it matters.

    Both go through ``normal`` first, so a record read back from disk compares equal to a
    fresh reading of the same scene."""
    old, new = normal(old), normal(new)
    reasons: List[str] = []
    keyframe_only = True
    first_frame = math.inf
    if old.get("houdini") != new.get("houdini"):
        reasons.append(f"Houdini {old.get('houdini') or '?'} → {new.get('houdini') or '?'}")
        keyframe_only = False
    for name in sorted(set(old.get("own", {})) | set(new.get("own", {}))):
        a, b = old.get("own", {}).get(name), new.get("own", {}).get(name)
        if a != b:
            reasons.append(f"the cache's own {name} {_short(a)} → {_short(b)}")
            keyframe_only = False
    for name in sorted(set(old.get("scene") or {}) | set(new.get("scene") or {})):
        a, b = (old.get("scene") or {}).get(name), (new.get("scene") or {}).get(name)
        if a != b:
            reasons.append(f"the scene's {'frames per second' if name == 'fps' else 'frame range'}"
                           f" {_short(a)} → {_short(b)}")
            keyframe_only = False
    on, nn = old.get("nodes", {}), new.get("nodes", {})
    for key in sorted(set(on) | set(nn)):
        a, b = on.get(key), nn.get(key)
        if a is None:
            reasons.append(f"{b['path']} was added upstream")
            keyframe_only = False
            continue
        if b is None:
            reasons.append(f"{a['path']} is no longer upstream")
            keyframe_only = False
            continue
        where = b["path"]
        if a["type"] != b["type"]:
            reasons.append(f"{where} is now a {b['type']} (was {a['type']})")
            keyframe_only = False
        if a.get("pretransform") != b.get("pretransform"):
            reasons.append(f"the pre-transform of {where} changed")
            keyframe_only = False
        if a.get("links") != b.get("links"):
            reasons.append(f"{where} now names other nodes in its parameters")
            keyframe_only = False
        if a.get("object_space") != b.get("object_space"):
            reasons.append(f"{where} now applies its object's transform differently")
            keyframe_only = False
        if a.get("transforms") != b.get("transforms"):
            reasons.append(f"{where} now takes other objects' transforms")
            keyframe_only = False
        if a.get("name") != b.get("name"):
            reasons.append(f"{where} was renamed, and a value uses its name")
            keyframe_only = False
        if a.get("hard_locked") != b.get("hard_locked"):
            reasons.append(f"{where} was {'locked' if b.get('hard_locked') else 'unlocked'}")
            keyframe_only = False
        if a.get("bypass") != b.get("bypass"):
            reasons.append(f"{where} was {'bypassed' if b.get('bypass') else 'un-bypassed'}")
            keyframe_only = False
        if a.get("inputs") != b.get("inputs"):
            reasons.append(f"{where} was rewired")
            keyframe_only = False
        if a.get("hda") != b.get("hda"):
            reasons.append(f"the asset definition of {where} changed")
            keyframe_only = False
        ai, bi = a.get("inside") or {}, b.get("inside") or {}
        if ai != bi:
            fa, fb = ai.get("files") or {}, bi.get("files") or {}
            moved = sorted(n for n in set(fa) | set(fb) if fa.get(n) != fb.get(n))
            if moved:
                reasons.append(f"a file inside {where} reads ({', '.join(moved[:4])}) changed")
            if ai.get("settled") != bi.get("settled") or ai.get("read") != bi.get("read") \
                    or (not moved and ai.get("nodes") != bi.get("nodes")):
                reasons.append(f"the contents of {where} read differently")
            keyframe_only = False
        af, bf = a.get("files") or {}, b.get("files") or {}
        # A record made before a path was known as one the node writes to still holds the
        # folder's time. This reading leaves it out, so there is nothing to compare; the
        # toggle that would make the node read it back is a parameter, compared below.
        af = {n: v for n, v in af.items()
              if n in bf or not _type_output_gate(b["type"], n)[0]}
        if af != bf:
            changed = [n for n in set(af) | set(bf) if af.get(n) != bf.get(n)]
            reasons.append(f"a file {where} reads ({', '.join(sorted(changed))}) changed on disk")
            keyframe_only = False
        if a.get("env") != b.get("env"):
            changed = [n for n in set(a.get("env", {})) | set(b.get("env", {}))
                       if a.get("env", {}).get(n) != b.get("env", {}).get(n)]
            reasons.append(f"${', $'.join(sorted(changed))} changed for {where}")
            keyframe_only = False
        ap, bp = a.get("parms", {}), b.get("parms", {})
        for name in sorted(set(ap) | set(bp)):
            if ap.get(name) == bp.get(name):
                continue
            frame = _key_change_frame(ap.get(name), bp.get(name))
            if frame is None:
                keyframe_only = False
                reasons.append(f"{where} {name} {_short(ap.get(name))} → {_short(bp.get(name))}")
            else:
                first_frame = min(first_frame, frame)
                reasons.append(f"{where} {name}: keyframes changed")
    valid_before = None
    if reasons and keyframe_only and first_frame != -math.inf:
        valid_before = first_frame
    return {"changed": bool(reasons), "reasons": reasons, "valid_before": valid_before}


# ------------------------------------------------------------------ records


def read_records(node) -> List[Dict[str, Any]]:
    try:
        text = node.userData(USER_DATA_KEY)
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 397", exc_info=True)
        return []
    if not text:
        return []
    try:
        data = json.loads(text)
    except ValueError:
        logger.warning("cache records on %s are unreadable", node.path())
        return []
    return [r for r in data if isinstance(r, dict) and r.get("schema") == RECORD_SCHEMA]


def write_record(node, record: Dict[str, Any], log_path: Optional[str] = None,
                 hou=None) -> None:
    """Keep the record on the node (newest ``KEEP_RECORDS``) and add a slim copy to the log.
    With ``hou`` given, the write stays out of the artist's undo list. It is still saved with
    the scene, as the File Cache's own version is. The facts about this machine stay in the
    local log: a scene goes to other people, and no answer about a cache uses them. Records
    an older version wrote lose theirs here too."""
    records = [r for r in read_records(node) if r.get("id") != record.get("id")]
    records.append(record)
    records = [{k: v for k, v in r.items() if k != "machine"} for r in records]
    text = json.dumps(records[-KEEP_RECORDS:], separators=(",", ":"))
    disabler = getattr(getattr(hou, "undos", None), "disabler", None)
    if callable(disabler):
        with disabler():
            node.setUserData(USER_DATA_KEY, text)
    else:
        node.setUserData(USER_DATA_KEY, text)
    if log_path:
        slim = {k: v for k, v in record.items() if k != "fingerprint"}
        slim["fingerprint_nodes"] = len(record.get("fingerprint", {}).get("nodes", {}))
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(slim, separators=(",", ":")) + "\n")
        except OSError:
            logger.warning("cache log not written at %s", log_path, exc_info=True)


def log_path(hou) -> Optional[str]:
    """The local log of every cache's record, in the user's Houdini folder. Never shared."""
    fn = getattr(hou, "homeHoudiniDirectory", None)
    try:
        home = fn() if callable(fn) else ""
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 430", exc_info=True)
        home = ""
    return os.path.join(home, "synapse", "cache_records.jsonl") if home else None


def new_record(kind: str, node_path: str, version: Optional[int], folder: str,
               frames: Sequence[int], fp: Dict[str, Any], forecast_shown=None) -> Dict[str, Any]:
    now = time.time()
    return {"schema": RECORD_SCHEMA, "id": f"{node_path}|{version}|{kind}|{now:.3f}",
            "kind": kind, "node": node_path, "version": version, "folder": folder,
            "frames": [frames[0], frames[-1]] if frames else [], "frame_count": len(frames),
            "houdini": fp.get("houdini", ""), "started": now, "fingerprint": fp,
            "forecast": forecast_shown, "actual": None, "ended": None}


# ------------------------------------------------------------------ measuring


def measure(paths_by_frame: Mapping[int, str], started: float) -> List[Dict[str, Any]]:
    """Per frame, from the files themselves: bytes, and seconds since the previous file.

    The first frame's seconds run from ``started`` and so include the background process
    starting up; ``startup`` marks it. A frame whose file isn't there yet stops the list.
    """
    out: List[Dict[str, Any]] = []
    last = started
    for frame in sorted(paths_by_frame):
        try:
            st = os.stat(paths_by_frame[frame])
        except OSError:
            break
        if st.st_size <= 0:
            break
        t = st.st_mtime
        out.append({"frame": frame, "bytes": st.st_size, "finished": t,
                    "seconds": max(0.0, t - last), "startup": not out})
        last = t
    return out


def _trend_at(xs: Sequence[float], ys: Sequence[float], x: float, floor: bool = True) -> float:
    """Least-squares line through (xs, ys), read at x; never below the last y unless floor=False."""
    n = len(xs)
    if n < 2:
        return ys[-1]
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((a - mx) ** 2 for a in xs)
    slope = sum((a - mx) * (b - my) for a, b in zip(xs, ys)) / sxx if sxx else 0.0
    line = my + slope * (x - mx)
    return max(ys[-1], line) if floor else line


def forecast(measured: Sequence[Mapping[str, Any]], frames: Sequence[int],
             previous: Optional[Sequence[Mapping[str, Any]]] = None,
             restart: bool = False) -> Dict[str, Any]:
    """Total time and disk for ``frames`` from the frames measured so far. A forecast.

    Time: the low end is what is measured plus the rest at the median measured rate. The
    high end is given only once at least ``MIN_FRACTION_FOR_UPPER`` of the frames are
    measured, by carrying the trend of the measured frames to the last frame: early frames
    of a simulation are often the cheapest, as contact and spreading come later.
    Disk: the same, by file size.

    ``restart``: the frames left run in a new process (the full cache after a pre-cook), which
    starts up again and simulates from the first frame again. That is priced at the first
    measured frame's own time, start-up included: the least a new start can cost. On the
    PC the new process's first frame took 5.3 s against the pre-cook's 4.2 s (run 5).
    """
    total = len(frames)
    done = [m for m in measured if m["frame"] in set(frames)]
    out: Dict[str, Any] = {"label": "forecast", "frames_total": total,
                           "frames_measured": len(done), "measured": list(done)}
    if not done:
        out.update(time_low=None, time_high=None, disk_low=None, disk_high=None,
                   why="Nothing was measured, so there is no forecast.")
        return out
    remaining = [f for f in frames if f > done[-1]["frame"]]
    steady = _steady(done)
    rates = sorted(m["seconds"] for m in steady)
    elapsed = sum(m["seconds"] for m in done)
    written = sum(m["bytes"] for m in done)
    # Low ends: the cheapest steady frame for every frame left. Start-up and warm-up frames
    # (slow, and the first file often small) are left out of the rates.
    # One steady frame can't show that warm-up is over: the PC's pre-cook ran 4.2, 1.1 and
    # 0.1 s while the same scene's later frames ran 0.03 to 0.05 s. Then the rest is priced
    # at that frame over WARMUP_FACTOR, the most a frame past warm-up can still be falling by
    # under the warm-up rule. A guess at the size of the fall, kept on the low side.
    rate = rates[0] if len(steady) >= 2 else rates[0] / WARMUP_FACTOR
    again = 0.0
    if restart and remaining and done[0].get("startup"):
        again = float(done[0]["seconds"])
    out["restart_seconds"] = again
    elapsed += again                            # waited through, so counted like measured time
    out["time_low"] = elapsed + rate * len(remaining)
    out["low_rate_halved"] = len(steady) < 2
    out["disk_low"] = written + min(m["bytes"] for m in steady) * len(remaining)
    out["disk_written"] = written
    out["disk_high"] = None
    xs = [float(m["frame"]) for m in steady]
    prev = {m["frame"]: m for m in _steady(previous or ())}
    ratios = sorted(m["seconds"] / prev[m["frame"]]["seconds"] for m in steady
                    if m["frame"] in prev and prev[m["frame"]]["seconds"] > 0)
    sizes = sorted(m["bytes"] / prev[m["frame"]]["bytes"] for m in steady
                   if m["frame"] in prev and prev[m["frame"]]["bytes"] > 0)
    if ratios and all(f in prev for f in remaining):
        rest_t = sum(prev[f]["seconds"] for f in remaining)
        rest_b = sum(prev[f]["bytes"] for f in remaining)
        mid_t = sum(ratios) / len(ratios)
        out["time_likely"] = elapsed + mid_t * rest_t
        out["time_high"] = elapsed + ratios[-1] * (1 + TIME_MARGIN) * rest_t
        if sizes:
            out["disk_likely"] = written + sum(sizes) / len(sizes) * rest_b
            out["disk_high"] = written + sizes[-1] * (1 + DISK_MARGIN) * rest_b
        out["why"] = (f"At least the cheapest steady frame for the rest. Likely and at most: the "
                      f"previous version's own per-frame times and sizes, scaled by how this run "
                      f"compares on the {len(ratios)} steady frames measured so far, with room "
                      f"for a later slowdown.")
    elif len(done) / total >= MIN_FRACTION_FOR_UPPER and len(steady) >= 2:
        ys = [m["seconds"] for m in steady]
        bs = [float(m["bytes"]) for m in steady]
        # The trend is a middle line, so half the frames sit above it. The high end adds the
        # worst measured frame's excess over the trend, so it is an envelope, not the middle.
        excess = max(0.0, max(y - _trend_at(xs, ys, x, floor=False) for x, y in zip(xs, ys)))
        out["time_high"] = elapsed + (1 + TIME_MARGIN) * sum(
            max(rates[-1], _trend_at(xs, ys, float(f)) + excess) for f in remaining)
        b_ex = max(0.0, max(y - _trend_at(xs, bs, x, floor=False) for x, y in zip(xs, bs)))
        out["disk_high"] = written + (1 + DISK_MARGIN) * sum(
            max(max(bs), _trend_at(xs, bs, float(f)) + b_ex) for f in remaining)
        out["why"] = (f"From {len(done)} of {total} frames: at least the cheapest steady frame "
                      f"for the rest; at most the measured trend carried to frame {frames[-1]} "
                      f"plus the worst frame's excess over it, if the trend holds.")
    else:
        out["time_high"] = None
        out["why"] = (f"Only {len(done)} of {total} frames measured. A simulation usually gets "
                      f"slower and bigger as it goes (measured: sand 1.5 to 3.5 times slower "
                      f"per frame by the end), so these are lower bounds; the range comes once "
                      f"{MIN_FRACTION_FOR_UPPER:.0%} of the frames are measured, or from a "
                      f"previous version.")
    return out


def _steady(measured: Sequence[Mapping[str, Any]]) -> List[Mapping[str, Any]]:
    """The measured frames past start-up and warm-up: everything up to the last frame that is
    more than twice as slow as the slowest frame after it."""
    ms = [m for m in measured if not m.get("startup")]
    # The last frame that is more than twice as slow as every frame after it ends warm-up,
    # wherever it sits: on 22.0.508 CPU OpenCL a live run went 1.24, 12.9, then 0.03 s.
    cut = 0
    for i in range(len(ms) - 1):
        if ms[i]["seconds"] > WARMUP_FACTOR * max(m["seconds"] for m in ms[i + 1:]):
            cut = i + 1
    ms = ms[cut:]
    return ms or list(measured)


def warnings(fc: Mapping[str, Any], *, free_bytes: Optional[int] = None,
             time_limit: Optional[float] = None, headroom: float = 1.2) -> List[str]:
    """Limits the forecast will pass ("will") or may pass ("may")."""
    out = []
    if free_bytes is not None and fc.get("disk_low") is not None:
        room = free_bytes / headroom           # free space counts only what is still to come
        done = fc.get("disk_written") or 0
        if fc["disk_low"] - done > room:
            out.append("will run out of disk space")
        elif fc.get("disk_high") is not None and fc["disk_high"] - done > room:
            out.append("may run out of disk space")
    if time_limit and fc.get("time_low") is not None:
        if fc["time_low"] > time_limit:
            out.append("will pass its time limit")
        elif fc.get("time_high") is None or fc["time_high"] > time_limit:
            out.append("may pass its time limit")
    return out


def describe(fc: Mapping[str, Any], human_bytes) -> str:
    """The forecast in words, with the measured part kept apart."""
    if fc.get("time_low") is None:
        return fc.get("why", "Nothing was measured.")
    m = fc["measured"]
    measured = (f"Measured: {len(m)} frames, "
                + ", ".join(f"frame {x['frame']} {x['seconds']:.1f} s {human_bytes(x['bytes'])}"
                            + (" (with start-up)" if x.get("startup") else "") for x in m[:4])
                + ("…" if len(m) > 4 else "") + ".")
    t_low = _duration(fc["time_low"])
    time_text = (f"{t_low} to {_duration(fc['time_high'])}" if fc.get("time_high") is not None
                 else f"at least {t_low}")
    disk = (f"{human_bytes(fc['disk_low'])} to {human_bytes(fc['disk_high'])}"
            if fc.get("disk_high") is not None else f"at least {human_bytes(fc['disk_low'])}")
    again = (f" The time includes the full cache starting again, at least "
             f"{_duration(fc['restart_seconds'])}." if fc.get("restart_seconds") else "")
    return (f"{measured} Forecast for all {fc['frames_total']} frames: {time_text}, "
            f"{disk} on disk.{again} {fc['why']}")


def _duration(seconds: float) -> str:
    seconds = float(seconds)
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


# ------------------------------------------------------------------ state


def _wrote(rec, frame) -> bool:
    return bool(rec.get("frames")) and rec["frames"][0] <= frame <= rec["frames"][1]


def pack_names(names: Mapping[int, str]) -> Dict[str, Any]:
    """{frame: file name} in little room, for the record that is saved with the scene."""
    for frame, name in names.items():
        for width in range(4, 0, -1):
            before, number, after = name.rpartition(f"{frame:0{width}d}")
            if number and all(n == f"{before}{f:0{width}d}{after}" for f, n in names.items()):
                return {"before": before, "width": width, "after": after}
        break
    return {str(f): n for f, n in names.items()}


def names_of(rec) -> Dict[int, str]:
    """{frame: file name} of the files ``rec`` wrote; empty for a record without names."""
    names = rec.get("names") or {}
    if "width" in names:
        return {int(f): f"{names['before']}{int(f):0{names['width']}d}{names['after']}"
                for f in rec.get("files") or ()}
    return {int(f): n for f, n in names.items()}


def _files(count: int) -> str:
    return "1 cache file is" if count == 1 else f"{count} cache files are"


def _frames_are(total: int, count: int) -> str:
    """"10 frames is" reads wrong: the noun follows the total, the verb the count."""
    return f"{total} frame{'' if total == 1 else 's'} {'is' if count == 1 else 'are'}"


def state(node, hou, *, folder_files, current_version: Optional[int],
          frames: Sequence[int], records=None) -> Dict[str, Any]:
    """Whether the cache the node points at matches the scene now. Cooks nothing.

    ``folder_files(version)`` returns {frame: path} for the files of that version on disk.
    ``records``: the ones that count, when not all on the node do.
    """
    records = [r for r in (read_records(node) if records is None else records) if r.get("version") == current_version
               and r.get("kind") in ("cache", "precook")]
    on_disk = folder_files(current_version)
    if not records:
        if on_disk:
            return {"state": "unknown", "reasons": [],
                    "says": f"{_files(len(on_disk))} there, but SYNAPSE has no record of how "
                            f"{'it was' if len(on_disk) == 1 else 'they were'} made, so it can't "
                            f"tell whether {'it matches' if len(on_disk) == 1 else 'they match'}."}
        return {"state": "not_cached", "reasons": [], "says": "Not cached yet."}
    # Without versions every cache of the node lands in one folder: the newest one that has a
    # frame the node asks for is the one it plays.
    rec = next((r for r in reversed(records) if any(_wrote(r, f) for f in frames)), records[-1])
    if (rec.get("fingerprint") or {}).get("schema") != FINGERPRINT_SCHEMA \
            and not (rec.get("fingerprint") or {}).get("unread"):
        return {"state": "cant_tell", "reasons": ["recorded by an earlier SYNAPSE build"],
                "says": "Can't tell whether it is up to date: this cache was recorded by an "
                        "earlier SYNAPSE build that read the scene differently. Caching again "
                        "makes a fresh record."}
    if (rec.get("fingerprint") or {}).get("unread"):
        return {"state": "cant_tell", "reasons": [rec["fingerprint"]["unread"]],
                "says": "Can't tell whether it is up to date: when this cache was made, SYNAPSE "
                        f"could not read the nodes above it ({rec['fingerprint']['unread']})."}
    try:
        now = fingerprint(node, hou, frames)
    except Exception as exc:  # noqa: BLE001 -- never "up to date" on a scene it couldn't read
        _log.debug("smart_cache: upstream unread", exc_info=True)
        why = f"{type(exc).__name__}: {str(exc)[:160]}"
        return {"state": "cant_tell", "reasons": [why],
                "says": f"Can't tell whether it is up to date: SYNAPSE could not read the nodes "
                        f"above it ({why})."}
    diff = compare(rec["fingerprint"], now)
    stamps = rec.get("files") or {}
    span = [f for f in frames if _wrote(rec, f)]
    # A file counts only if this version wrote it: an old file left in an unversioned folder
    # by an earlier run is not this cache's frame.
    written = {int(f) for f in stamps} if "files" in rec else set(on_disk)
    # Another file than the one written here, by its name or its folder: the node points somewhere
    # else, so nothing was replaced. The same file in a moved project keeps its time and size.
    def same_place(a, b):
        return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))
    others = {f for f, name in names_of(rec).items() if f in on_disk and (
              not same_place(os.path.basename(on_disk[f]), name)
              or rec.get("folder") and not same_place(os.path.dirname(on_disk[f]), rec["folder"])
              and _file_stamp(on_disk[f]) != stamps.get(str(f)))}
    written -= others
    missing = [f for f in span if f not in on_disk or f not in written]
    replaced = sorted(int(f) for f, st in stamps.items() if int(f) in on_disk and int(f) in frames
                      and int(f) not in others and _file_stamp(on_disk[int(f)]) != st)
    if replaced:
        diff = dict(diff, changed=True, valid_before=None,
                    reasons=[f"{len(replaced)} cache {'file was' if len(replaced) == 1 else 'files were'} "
                             f"replaced after SYNAPSE wrote "
                             f"{'it (frame' if len(replaced) == 1 else 'them (first: frame'} "
                             f"{replaced[0]})"] + diff["reasons"])
    if diff["changed"]:
        says = "Out of date: " + "; ".join(diff["reasons"][:6]) + \
               ("; and more." if len(diff["reasons"]) > 6 else ".")
        if diff["valid_before"] is not None:
            says += f" Frames before {diff['valid_before']:g} still match."
        return {"state": "out_of_date", "reasons": diff["reasons"],
                "valid_before": diff["valid_before"], "says": says}
    if now["blind"]:
        nodes = sorted({b["path"] for b in now["blind"]})
        return {"state": "cant_tell", "reasons": [f"{b['path']}: {b['why']}" for b in now["blind"]],
                "says": "Can't tell whether it is up to date: "
                        + "; ".join(f"{b['path']} ({b['why']})" for b in now["blind"][:4])
                        + ". Nothing else upstream changed.", "nodes": nodes}
    if now.get("cut_off"):
        return {"state": "cant_tell", "reasons": ["too many nodes upstream to read"],
                "says": f"Can't tell: more than {MAX_NODES} nodes feed this cache."}
    if rec.get("frames") and frames and not span:       # e.g. "current frame", on another frame
        first, last = rec["frames"]
        wrote = f"frame {first}" if first == last else f"frames {first} to {last}"
        asks = f"frame {frames[0]}" if len(frames) == 1 else f"frames {frames[0]} to {frames[-1]}"
        return {"state": "other_frames", "reasons": [], "missing": list(frames),
                "says": f"Not usable here: SYNAPSE wrote {wrote}, and the node asks for {asks} "
                        f"now. Nothing upstream changed."}
    if rec.get("kind") == "precook":
        return {"state": "incomplete", "reasons": [], "missing": [f for f in frames if f not in written],
                "says": f"Only the pre-cook is written ({len(span)} of {len(frames)} frames). "
                        f"Nothing upstream changed since, so a full cache can keep those frames."}
    if missing or rec.get("ended") not in ("complete", None):
        if rec.get("ended") in ("complete", None):          # it did finish: files went, or are not its own
            # Never written (a step of 2, say) is not the same as gone.
            gone = len([f for f in missing if f not in on_disk and ("files" not in rec or str(f) in stamps)])
            why = [f"{gone} of {_frames_are(len(span), gone)} not on disk any more"] if gone else []
            if len(missing) > gone:
                other = len(missing) - gone
                why.append(f"{other} of {len(span)} frame{'' if len(span) == 1 else 's'} "
                           f"{'was' if other == 1 else 'were'} not written by it")
            return {"state": "incomplete", "reasons": [], "missing": missing,
                    "says": f"Not usable as a whole: {' and '.join(why)}. Nothing upstream changed."}
        ended = {"stopped": "was stopped", "failed": "failed"}.get(rec.get("ended"), "ended early")
        return {"state": "incomplete", "reasons": [], "missing": missing,
                "says": f"Not usable as a whole: the cache {ended} and {len(missing)} of "
                        f"{len(span)} frame{'' if len(span) == 1 else 's'} "
                        f"{'was' if len(missing) == 1 else 'were'} not written by it. Nothing "
                        f"upstream changed."
                if missing else f"Not usable as a whole: the cache {ended}. Nothing upstream "
                                f"changed."}
    if span and len(span) < len(frames):                # the range was made longer or moved
        first, last = rec["frames"]
        wrote = f"frame {first}" if first == last else f"frames {first} to {last}"
        return {"state": "incomplete", "reasons": [], "missing": [f for f in frames if f not in span],
                "says": f"Not usable as a whole: SYNAPSE wrote {wrote}, and the node asks for frames "
                        f"{frames[0]} to {frames[-1]} now. Nothing upstream changed."}
    return {"state": "up_to_date", "reasons": [],
            "says": f"Up to date: nothing that feeds it changed since "
                    + (f"version {current_version}" if current_version is not None else "it")
                    + " was written."}


# ------------------------------------------------------------------ the machine, for the record


def _free_ram() -> Optional[int]:
    try:
        if os.name == "nt":
            import ctypes

            class _Mem(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            m = _Mem()
            m.dwLength = ctypes.sizeof(_Mem)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return int(m.ullAvailPhys)
        with open("/proc/meminfo", encoding="ascii") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except Exception:  # noqa: BLE001 -- unknown stays unknown
        _log.debug("smart_cache: skipped at line 656", exc_info=True)
        return None
    return None


def _port_open(port: int) -> Optional[bool]:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.2):
            return True
    except OSError:
        return False


def machine(hou, model_port: int = 18442) -> Dict[str, Any]:
    """What else was true when a cache ran, measured, or None when it couldn't be."""
    scene = ""
    try:
        scene = os.path.splitext(os.path.basename(hou.hipFile.path()))[0]
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 675", exc_info=True)
        pass
    return {"scene": scene, "threads": os.environ.get("HOUDINI_MAXTHREADS") or os.cpu_count(),
            "free_ram": _free_ram(), "model_server_up": _port_open(model_port),
            "ocl_device": os.environ.get("HOUDINI_OCL_DEVICETYPE") or None}
