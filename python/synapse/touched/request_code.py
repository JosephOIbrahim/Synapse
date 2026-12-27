"""The "reason" of a shot setup, up to 5.114: often the artist's request, kept in the setup's own Python node.

The node writes it into the USD as ``synapse:reason``. It sits in the code as base64, so a search for the words
misses it, and in the oldest scenes as plain text. USD files already written keep it.
"""
from __future__ import annotations

import ast
import logging
import re
from dataclasses import dataclass
from typing import Any, List, Tuple

from ..core.parm_code import encode_values, parm_code_args
from ..server.deep_hands import is_shut

_log = logging.getLogger(__name__)

CLEAN = "Karma %s default scaffold; CPU fallback for OSL/nested-dielectric/SSS/deep-volume"
_OURS = re.compile(r"Karma \S+ default scaffold; CPU fallback for ")
_PLAIN = re.compile(r"""(CreateAttribute\("synapse:reason", Sdf\.ValueTypeNames\.String\)\.Set\()('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")\)""")
_DELEGATE = re.compile(r"""CreateAttribute\("synapse:delegate", Sdf\.ValueTypeNames\.String\)\.Set\(['"](\w+)['"]\)""")


@dataclass(frozen=True)
class Reason:
    path: str
    words: str
    then: str           # what it would say
    code: str           # the whole setting then


def find(hou: Any) -> Tuple[List[Reason], List[Tuple[str, str]]]:
    """``(what can be cleaned, [(node, why it can't)])``."""
    found, left = [], []
    for node in hou.node("/").allSubChildren(True, True):
        look(node, found, left)
    return found, left


def look(node: Any, found: list, left: list) -> None:
    """Add what this one node holds. Reads the text as typed, so nothing cooks."""
    try:
        if not node.type().name().startswith("pythonscript"):
            return
        code = node.parm("python").unexpandedString()
        if "/SYNAPSE/shotsetup" not in code or "synapse:reason" not in code:
            return
        reason = _read(node.path(), code)
        if reason is None:
            left.append((node.path(), "its code was changed, and the reason in it can't be read. It may hold words of a request"))
        elif reason.words and not _OURS.match(reason.words):
            if is_shut(node):
                left.append((node.path(), "it is inside a locked asset, so the words of a request in it stay"))
            else:
                found.append(reason)
    except Exception as exc:  # noqa: BLE001 -- named, and the walk goes on
        _log.debug("request code: %s not read", node.path(), exc_info=True)
        left.append((node.path(), "its code couldn't be read (%s)" % type(exc).__name__))


def _read(path: str, code: str) -> Any:
    args = parm_code_args(code)
    if args is not None and isinstance(args.get("reason"), str):
        then = CLEAN % args.get("delegate", "XPU")
        old, new = encode_values(args), encode_values({**args, "reason": then})
        return Reason(path, args["reason"], then, code.replace(old, new)) if old in code else None
    plain = _PLAIN.search(code)
    if plain is None:
        return None
    delegate = _DELEGATE.search(code)
    then = CLEAN % (delegate.group(1) if delegate else "XPU")
    return Reason(path, ast.literal_eval(plain.group(2)), then, code[:plain.start(2)] + repr(then) + code[plain.end(2):])


def clean(hou: Any, reasons: List[Reason]) -> Tuple[List[str], List[Tuple[str, str]]]:
    """Each reason becomes SYNAPSE's own fixed text. The caller has the undo group."""
    done, left = [], []
    for reason in reasons:
        try:
            hou.node(reason.path).parm("python").set(reason.code)
            done.append(reason.path)
        except Exception as exc:  # noqa: BLE001
            _log.debug("request code: %s not cleaned", reason.path, exc_info=True)
            left.append((reason.path, "the reason in its code couldn't be changed (%s)" % type(exc).__name__))
    return done, left
