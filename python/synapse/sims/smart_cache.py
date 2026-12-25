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
                      r"\b(?:point|prim|detail|vertex|nearpoint|pcopen|intersect|xyzdist)"
                      r"\s*\(\s*\"[^\"]+\"")
_CODE_PARMS = {"snippet", "vexsnippet", "python", "code", "pythoncode", "vex_code", "script"}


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
        out.append((float(k.frame()), f"{expr}|{value}|{shape}"))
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
    return {"library": os.path.basename(path), "stamp": stamp, "modified": modified}


def _locked(node) -> bool:
    try:
        return bool(node.isLockedHDA())
    except Exception:  # noqa: BLE001
        _log.debug("smart_cache: skipped at line 161", exc_info=True)
        return True


def _inner_outputs(node) -> list:
    """Where a network's result comes from: its display or output node(s)."""
    found = []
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


def fingerprint(cache_node, hou, frames: Optional[Sequence[int]] = None) -> Dict[str, Any]:
    """Everything that feeds ``cache_node``, by parameters only. Cooks nothing.

    ``nodes`` maps a key made from the node's place in the graph ("0", "0.1", "0>r0", ...)
    to what was read; ``blind`` lists nodes whose result depends on data the fingerprint
    can't see, each with the reason.
    """
    nodes: Dict[str, Dict[str, Any]] = {}
    blind: List[Dict[str, str]] = []
    seen: Dict[str, str] = {}               # path -> key it was first read under
    todo: List[Tuple[Any, str]] = []
    first_inputs = [n for n in cache_node.inputs() if n is not None]
    for i, n in enumerate(first_inputs):
        todo.append((n, str(i)))
    cut = False
    while todo:
        node, key = todo.pop(0)
        path = node.path()
        if path in seen:
            continue
        if len(nodes) >= MAX_NODES:
            cut = True
            break
        seen[path] = key
        entry: Dict[str, Any] = {"path": path, "type": _type_id(node)}
        try:
            entry["bypass"] = bool(node.isBypassed())
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 230", exc_info=True)
            entry["bypass"] = False
        parms: Dict[str, Any] = {}
        files: Dict[str, Any] = {}
        env: Dict[str, str] = {}
        try:
            all_parms = node.parms()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 237", exc_info=True)
            all_parms = []
        for parm in all_parms:
            name = parm.name()
            raw = _raw(parm)
            parms[name] = raw
            if is_unread(raw):
                blind.append({"path": path, "why": f"its {name} could not be read "
                                                   f"({raw[UNREAD]})"})
            text = raw if isinstance(raw, str) else json.dumps(raw)
            env.update(_env(text, hou))
            if isinstance(raw, str) and name.lower() in _CODE_PARMS and _OUTSIDE.search(raw):
                blind.append({"path": path, "why": f"its {name} code reads data from outside "
                                                   f"its inputs"})
            if isinstance(raw, str) and raw.strip() and _is_file_parm(parm, hou):
                if _VAR.search(raw) and any(v in raw for v in ("$F", "${F", "$T")):
                    # a sequence: stat the frames the cache covers
                    stamps = {}
                    seq = list(frames or ())
                    if len(seq) > MAX_SEQUENCE_STATS:   # evenly spaced, first and last kept
                        step = (len(seq) - 1) / (MAX_SEQUENCE_STATS - 1)
                        seq = [seq[round(i * step)] for i in range(MAX_SEQUENCE_STATS)]
                    for f in seq:
                        try:
                            p = parm.evalAsStringAtFrame(f)
                        except Exception:  # noqa: BLE001
                            _log.debug("smart_cache: skipped at line 255", exc_info=True)
                            p = ""
                        stamps[str(f)] = _file_stamp(p) if p else None
                    files[name] = stamps
                elif "`" in raw:
                    blind.append({"path": path, "why": f"its file {name} is made by an expression"})
                else:
                    expand = getattr(getattr(hou, "text", None), "expandString", None)
                    p = expand(raw) if callable(expand) else raw
                    files[name] = _file_stamp(p)
        entry["parms"], entry["files"], entry["env"] = parms, files, env
        hda = _hda(node)
        if hda is not None:
            entry["hda"] = hda
        if hda is not None and _locked(node):
            pass                            # the definition's stamp covers its contents
        else:
            for j, inner in enumerate(_inner_outputs(node)):
                todo.append((inner, f"{key}/{j}"))
        ins = []
        try:
            wires = node.inputs()
        except Exception:  # noqa: BLE001
            _log.debug("smart_cache: skipped at line 277", exc_info=True)
            wires = []
        for j, n in enumerate(wires):
            if n is None or not hasattr(n, "path"):
                ins.append(None)
                continue
            k = seen.get(n.path(), f"{key}.{j}")
            ins.append(k)
            todo.append((n, k))
        entry["inputs"] = ins
        for j, ref in enumerate(_references(node)):
            if ref.path() == cache_node.path():
                continue
            todo.append((ref, seen.get(ref.path(), f"{key}>r{j}")))
        nodes[key] = entry
    own = {}
    for name in ("f", "trange", "substeps", "timedependent", "filetype", "cachesim", "initsim"):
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
    return {"nodes": nodes, "blind": blind, "own": own, "houdini": build, "cut_off": cut}


# ------------------------------------------------------------------ comparing


def _short(value: Any, width: int = 40) -> str:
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
    """What changed between two fingerprints, in words, and from which frame it matters."""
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
        if a.get("bypass") != b.get("bypass"):
            reasons.append(f"{where} was {'bypassed' if b.get('bypass') else 'un-bypassed'}")
            keyframe_only = False
        if a.get("inputs") != b.get("inputs"):
            reasons.append(f"{where} was rewired")
            keyframe_only = False
        if a.get("hda") != b.get("hda"):
            reasons.append(f"the asset definition of {where} changed")
            keyframe_only = False
        if a.get("files") != b.get("files"):
            changed = [n for n in set(a.get("files", {})) | set(b.get("files", {}))
                       if a.get("files", {}).get(n) != b.get("files", {}).get(n)]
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


def write_record(node, record: Dict[str, Any], log_path: Optional[str] = None) -> None:
    """Keep the record on the node (newest ``KEEP_RECORDS``) and add a slim copy to the log."""
    records = [r for r in read_records(node) if r.get("id") != record.get("id")]
    records.append(record)
    node.setUserData(USER_DATA_KEY, json.dumps(records[-KEEP_RECORDS:], separators=(",", ":")))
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
             previous: Optional[Sequence[Mapping[str, Any]]] = None) -> Dict[str, Any]:
    """Total time and disk for ``frames`` from the frames measured so far. A forecast.

    Time: the low end is what is measured plus the rest at the median measured rate. The
    high end is given only once at least ``MIN_FRACTION_FOR_UPPER`` of the frames are
    measured, by carrying the trend of the measured frames to the last frame: early frames
    of a simulation are often the cheapest, as contact and spreading come later.
    Disk: the same, by file size.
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
    return (f"{measured} Forecast for all {fc['frames_total']} frames: {time_text}, "
            f"{disk} on disk. {fc['why']}")


def _duration(seconds: float) -> str:
    seconds = float(seconds)
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


# ------------------------------------------------------------------ state


def state(node, hou, *, folder_files, current_version: Optional[int],
          frames: Sequence[int]) -> Dict[str, Any]:
    """Whether the cache the node points at matches the scene now. Cooks nothing.

    ``folder_files(version)`` returns {frame: path} for the files of that version on disk.
    """
    records = [r for r in read_records(node) if r.get("version") == current_version
               and r.get("kind") in ("cache", "precook")]
    on_disk = folder_files(current_version)
    if not records:
        if on_disk:
            return {"state": "unknown", "reasons": [],
                    "says": f"{len(on_disk)} cache files are there, but SYNAPSE has no record of "
                            f"how they were made, so it can't tell whether they match."}
        return {"state": "not_cached", "reasons": [], "says": "Not cached yet."}
    rec = records[-1]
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
    span = [f for f in frames if rec["frames"][0] <= f <= rec["frames"][1]] \
        if rec.get("frames") else []
    # A file counts only if this version wrote it: an old file left in an unversioned folder
    # by an earlier run is not this cache's frame.
    written = {int(f) for f in stamps} if "files" in rec else set(on_disk)
    missing = [f for f in span if f not in on_disk or f not in written]
    replaced = sorted(int(f) for f, st in stamps.items()
                      if int(f) in on_disk and _file_stamp(on_disk[int(f)]) != st)
    if replaced:
        diff = dict(diff, changed=True, valid_before=None,
                    reasons=[f"{len(replaced)} cache files were replaced after SYNAPSE wrote "
                             f"them (first: frame {replaced[0]})"] + diff["reasons"])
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
    if rec.get("kind") == "precook":
        return {"state": "incomplete", "reasons": [], "missing": [f for f in frames if f not in written],
                "says": f"Only the pre-cook is written ({len(span)} of {len(frames)} frames). "
                        f"Nothing upstream changed since, so a full cache can keep those frames."}
    if missing or rec.get("ended") not in ("complete", None):
        ended = {"stopped": "was stopped", "failed": "failed"}.get(rec.get("ended"), "ended early")
        return {"state": "incomplete", "reasons": [], "missing": missing,
                "says": f"Not usable as a whole: the cache {ended} and {len(missing)} of "
                        f"{len(span)} frames were not written by it. Nothing upstream changed."
                if missing else f"Not usable as a whole: the cache {ended}. Nothing upstream "
                                f"changed."}
    return {"state": "up_to_date", "reasons": [],
            "says": f"Up to date: nothing that feeds it changed since version {current_version} "
                    f"was written."}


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
