"""Whether the VEX that was just written compiles.

Houdini takes any text into a wrangle and compiles it when the node cooks, so a write says "set" and
``errors()`` stays empty until then. The model read both as success and told the artist it was done.
``after_write`` cooks the one node, where answer_cook finds that safe, and hands back the compiler's
own words in the same reply. Where it doesn't cook, the reply says that nobody checked.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List

_log = logging.getLogger(__name__)

#: The setting that holds a wrangle's VEX. Python and OpenCL aren't here: running those does work.
VEX = "snippet"
_WORDS, _LINE = 220, 80
# "Invalid source /obj/geo1/tint/attribvop1.\n(Error:\tSyntax error, unexpected '}'. \t (25,19))."
_COMPILER = re.compile(r"\(Error:|\b(?:Syntax|VEX) error\b", re.I)
_SAID = re.compile(r"\(Error:\s*(?P<said>.*)", re.S)
_AT = re.compile(r"\((\d+),(\d+)(?:[:-][\d,:-]+)?\)[).\s]*$")


def _compiler_says(errors: Iterable[Any], code: str) -> str:
    """The first compile error, with its line of ``code``. "" when no error is the compiler's."""
    for error in errors:
        text = str(error)
        if not _COMPILER.search(text):
            continue
        found = _SAID.search(text)
        said = " ".join((found["said"] if found else text).split())
        at = _AT.search(said)
        if at is None:
            return said[:_WORDS].rstrip(" .")
        said = said[:at.start()].rstrip(" .")[:_WORDS].rstrip(" ,")
        lines, number = code.splitlines(), int(at[1])
        if number > len(lines) and "end of file" in said and code.strip():
            # Houdini counts on into the lines that it puts after the artist's own.
            return "%s, after the last line. A brace, a bracket or a comment may still be open" % said
        if not 0 < number <= len(lines):
            return said
        return "%s, at line %d: %s" % (said, number, lines[number - 1].strip()[:_LINE])
    return ""


def _errors(node: Any) -> List[str]:
    return [str(e) for e in node.errors() or ()]


def _broken_above(node: Any) -> str:
    return next((above.path() for above in node.inputs() if above is not None and above.errors()), "")


def _check(node: Any, hou: Any) -> Dict[str, Any]:
    from ..dive import walk
    from . import answer_cook
    if walk.category(node) != "Sop":
        return {"why": "SYNAPSE doesn't cook this kind of node by itself"}
    before = walk.ask(node, "cookCount", 0)
    why = (answer_cook.ready(node, hou) or {}).get("not_cooked", "")
    if not why or why.startswith(answer_cook.FAILED) or walk.ask(node, "cookCount", 0) != before:
        # It ran just now. Otherwise the errors on the node are those of older code.
        said = _compiler_says(_errors(node), node.parm(VEX).unexpandedString())
        if said:
            return {"said": said}
        above = _broken_above(node) if why else ""
        why = "%s above it has an error" % above if above else why
    return {"why": why} if why else {}


def after_write(result: Dict[str, Any], node: Any, names: Iterable[str], hou: Any) -> None:
    """Add what the compiler says to the write's receipt, when VEX was written. On the main thread, after
    the undo group is closed. The write already happened, so nothing here may fail it."""
    if VEX not in names:
        return
    try:
        found = _check(node, hou)
    except Exception as exc:  # noqa: BLE001 -- the write stands; an unknown is told as one
        _log.debug("code check: %s", exc, exc_info=True)
        found = {"why": "it could not be checked"}
    if found.get("said"):
        result["compiles"] = False
        told = "The code was written, but it doesn't compile, so %s gives no result. Houdini says: %s" % (
            node.path(), found["said"])
        result["warning"] = " ".join(filter(None, (told, result.get("warning"))))
    elif found.get("why"):
        result["code_note"] = "Whether this code compiles isn't known: %s." % found["why"].rstrip(".")
    else:
        result["compiles"] = True
