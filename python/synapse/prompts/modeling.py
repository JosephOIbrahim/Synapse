"""Asking for a vessel, a cut with beveled edges, or a check of the selected mesh. Pure text: no Qt, no hou.

The whole line has to ask for it. "Make a glass material", "make it glass", "add a bottle to
the table" and "check the model" (which could be the language model) are left to the model. Nothing
is read here until the setups have passed in Houdini (``synapse.model.PROVEN_IN_HOUDINI``).
"""
from __future__ import annotations

import re

from synapse import model

from . import commands, words

_THESE = (r"(?:this|these|those|(?:the |my )?selection|(?:the |my |these )?selected (?:objects?|meshes|geo|geometry|ones|things)|"
          r"these (?:objects|meshes|two|ones))")
_VESSEL = re.compile(
    r"(?:(?:make|create|build|model|add) (?:me )?|give me |i want |i need )an? (?:empty |drinking )?"
    r"(?P<shape>glass|bottle|bowl)(?P<tall> (?:as tall as|the (?:same )?height of) "
    r"(?:this|that|(?:the |my )?selection|the selected (?:object|mesh|one)))?")
_BEVEL = r"(?:bevel|chamfer)(?: (?:it|them|the (?:cut )?edges|its edges|their edges))?"
_CUT = re.compile(
    r"(?:cut|boolean) and (?:bevel|chamfer) {t}|(?:cut|boolean) {t}(?: out)? and {b}".format(t=_THESE, b=_BEVEL))
_MESH = r"(?:mesh|geometry|geo|topology)"
_CHECK = re.compile(
    r"(?:check|inspect) (?:(?:(?:this|that|the|my)(?: selected)? |selected )?{m}|(?:this|my|the selected) model)|"
    r"(?:run (?:a |the )?)?(?:mesh|model|topology) check".format(m=_MESH))
#: "Can I cut these?" asks whether, not for it. "Can you" asks for it.
_WHETHER = re.compile(r"\W*(?:(?:hey|hi|ok|okay|so|and|now|synapse|please|pls)[ ,]+)*(?:can|could) (?:i|we)\b")

#: What :func:`read` can ask for. Only the line as typed counts, never a reworded one.
ACTIONS = ("vessel", "cut_and_bevel", "model_check")

#: The Commands list's rows: title, what a picked row sends, what it says.
_ROWS = (("Glass, bottle or bowl", "make a glass", "A glass with a real wall, and its liquid. Type bottle or bowl for those."),
         ("Cut and bevel", "cut and bevel these", "The selected cutters are taken out of the body, and the new edges beveled."),
         ("Model check", "check this mesh", "Reads the selected mesh and changes nothing."))


def rows() -> tuple:
    return _ROWS if model.PROVEN_IN_HOUDINI else ()


def read(line: str) -> "tuple | None":
    """``(action, values)`` when the whole line asks for one of the three, else None."""
    if not model.PROVEN_IN_HOUDINI:
        return None
    low = words.norm(line).lower().strip()
    if _WHETHER.match(low) or (low.endswith("?") and not re.search(r"\b(?:can|could|would|will) you\b", low)):
        return None
    said = commands.plain(line)
    vessel = _VESSEL.fullmatch(said)
    if vessel:
        return "vessel", {"shape": vessel["shape"], "match_height": bool(vessel["tall"])}
    if _CUT.fullmatch(said):
        return "cut_and_bevel", {}
    return ("model_check", {}) if _CHECK.fullmatch(said) else None
