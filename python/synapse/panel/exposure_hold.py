"""Panel-only hold on conversational Exposure writes in the maintenance release.

Send can explain an unsupported request before contacting a model. Wording is
not authority. Every tool call, including a gateway's inner call, must also
pass the field check before either transport. Never send an alternative edit
after a refused write in the same turn.
"""
import re
import unicodedata

STOP = ("Exposure edits are unavailable in this panel. Use Houdini's native "
        "Exposure control. I did not send this edit.")
_READ = re.compile(
    r"^(?:(?:please|can you|could you|would you) )?"
    r"(?:read|show|check|verify|inspect|describe|report|tell|which|what|where|how|is|does)\b")
_LIGHT = re.compile(r"\b(?:light|lights|lighting|key|fill|rim|backlight|lamp|brighter|darker|brighten|darken)\b")
_CHANGE = re.compile(
    r"\b(?:set|adjust|change|raise|lower|increase|decrease|brighten|darken|edit|add|"
    r"reduce|apply|repeat|retry|bump|boost|turn|push|pull|reset|write|keyframe)\b")
_STOPS = re.compile(r"\b(?:half|quarter|one|two|three|\d+(?:\.\d+)?)[ -]+(?:a )?stops?\b")
_REPEAT = re.compile(
    r"^(?:(?:please|can you|could you|would you) )?"
    r"(?:retry|repeat|resend|reapply|again|once more|redo|do it|do that|try (?:that |it )?again)"
    r"(?: (?:that|it|this|my|the|last|same|previous|edit|change|request|please|again|one more time))*[.!?]*$")
_FOLLOW = re.compile(r"\b(?:it|its|that|this|same|another|them|their|one more)\b")
# A graph proposal can be applied later. Only explicit, observational tools
# may run in the held turn, even if a mode would also allow proposals.
_OBSERVE = frozenset({
    "houdini_get_parm", "houdini_get_usd_attribute", "synapse_inspect_node",
    "synapse_inspect_selection", "synapse_inspect_scene", "houdini_stage_info",
    "houdini_query_prims", "synapse_knowledge_lookup",
})


def _text(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _related(panel, text):
    if "exposure" in text or (_STOPS.search(text) and _LIGHT.search(text)):
        return True
    if getattr(panel, "_exposure_deferred", False) is not True:
        return False
    if _REPEAT.fullmatch(text) or (re.search(r"\bstops?\b", text) and
                                   (_CHANGE.search(text) or _LIGHT.search(text)
                                    or _FOLLOW.search(text))):
        return True
    question = _READ.match(text) or text.startswith("if ")
    return bool(question and (_LIGHT.search(text) or _FOLLOW.search(text)))


def refuse_request(panel, request):
    text = _text(request)
    if not _related(panel, text):
        return False
    if (re.match(r"^read[ -]only\b", text) or
            (text.startswith("if ") and text.endswith("?")) or
            (_READ.match(text) and not _CHANGE.search(text))):
        return False  # bind() restricts this worker to observation
    panel._exposure_deferred = True
    return True


def accepted(panel, request):
    # A rejected connection is not a new task. Keep the hold through a read
    # about that Exposure, then release generic retries for unrelated work.
    panel._exposure_deferred = _related(panel, _text(request))


def bind(worker, request, panel=None):
    worker._exposure_read_only = _related(panel, _text(request))


def _has_field(value, depth=0):
    if depth > 32:
        return True  # an opaque payload cannot prove this edit out of scope
    if isinstance(value, str):
        # Includes aliases, USD inputs, encoded LOP controls, relative parm
        # paths and the separator repairs performed by core.parm_repair.
        return "exposure" in re.sub(r"[-_\s]+", "", _text(value))
    if isinstance(value, dict):
        return any(_has_field(k, depth + 1) or _has_field(v, depth + 1)
                   for k, v in value.items())
    if isinstance(value, (tuple, list)):
        return any(_has_field(item, depth + 1) for item in value)
    return False


def blocks(worker, name, arguments):
    if name in _OBSERVE:
        return False  # normal worker policy still applies
    if getattr(worker, "_exposure_read_only", False) is True or _has_field(arguments):
        worker._exposure_read_only = True
        return True
    return False
