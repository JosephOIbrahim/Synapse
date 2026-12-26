"""Hold relative or unspecified Exposure changes before Send.

Questions are observation-only. A stated value applies to the whole turn.
On unrelated turns the graph builder can still set Exposure, until a write was
refused: then it may not carry that value in either, and the refused light's
Intensity may not stand in for it. The rest of a build goes on.

A light this request made is different (5.108): it has no brightness the artist
chose, so it gets a starting one, and :func:`starting_note` says which when the
reply doesn't. The request record names what this request made.

"You choose the brightness" and "use the numbers you suggested" leave the value to
SYNAPSE, so it may set one, and the same line says which.
"""
import re
import unicodedata

WRITE_STOP = ("This request did not make that light, and I only set an existing light's Exposure "
              "to a value you state, so its brightness was left as it is. The rest of this "
              "request can go on. Do not send this value another way; say at the end that "
              "Exposure still needs a value.")
STOP = ("I only set a light's Exposure to a value you state. Tell me the value, "
        "for example: set the key Exposure to 2. Or ask me what it is now. "
        "I did not send this edit.")
_READ = re.compile(
    r"^(?:(?:please|can you|could you|would you) )?"
    r"(?:read|show|check|verify|inspect|describe|report|tell|which|what|where|why|how|is|does)\b")
_LIGHT = re.compile(r"\b(?:light|lights|lighting|key|fill|rim|backlight|lamp|brighter|darker|brighten|darken)\b")
_CHANGE = re.compile(
    r"\b(?:set|adjust|change|raise|lower|increase|decrease|brighten|darken|edit|add|"
    r"reduce|apply|repeat|retry|bump|boost|turn|push|pull|reset|write|keyframe)\b")
_INTENSITY_IS = re.compile(r"\bintensity\b[^.!?;\d]{0,30}\d")      # "set the intensity to 4"
_COMPARATIVE = re.compile(r"\b(?:brighter|darker|brighten|darken)\b")
_STOPS = re.compile(r"(?<!\bf-)(?<!\bf )\bstops?\b")
# What a bare "brighter" can be about: a light, the picture as a whole, or whatever "it" is.
_LIT = re.compile(r"\b(?:(?:spot|key|fill|rim|back|dome|sky|sun|area|rect|disk|sphere|distant|top|kick)_?lights?\d*|lights?_?\d+|overhead|lights?|lighting|key|fill|rim|backlight|lamp|dome|hdri|sun|sky|kicker|soft ?box|spot|bounce|it|this|that|them|these|those|one|everything|scene|shot|render|image|picture)\b")
_PADDING = re.compile(r"\b(?:brighter|darker|brighten|darken|up|down|a|bit|little|slightly|touch|much|more|lot|even|still|please|pls|now|just|and|so|ok|okay|"
                      r"can|could|would|you|we|make|go|get|way|too|overall|again|than|before|by|side|left|right)\b|[^a-z]+")


def _how_bright(text):
    """A comparative about how bright a light is, not "make the chair darker"."""
    plain = _A_COLOUR.sub("", text)
    return bool(_COMPARATIVE.search(plain)) and bool(_LIT.search(plain) or not _PADDING.sub("", plain))
_DIRECTION = re.compile(r"\b(?:up|down)\b")
_RELATIVE = re.compile(r"\b(?:by|double|triple|twice|half|times)\b|\d[x%]|(?<!\w)[x%]-?\d")
# Keep a decimal together so neither half of a stop count can become a value.
_NUMBER = r"(?<![\w.+-])-?\d+(?:\.\d+)?(?!\w|\.\d|[ -]+stops?\b)"
_TO_VALUE = re.compile(r"\b(?:to|at) " + _NUMBER)
_BARE_NUMBER = re.compile(_NUMBER)
# "a key light, exposure 3.5": a value, unless the sentence moves the light from where it is.
_EXPOSURE_IS = re.compile(r"\bexposure(?:\s*[:=]|\s+of)?\s*" + _NUMBER
                          + r"(?!\s+(?:up|down|more|less|higher|lower)\b)")
_MOVES = re.compile(r"\b(?:raise|lower|increase|decrease|reduce|bump|boost|turn|push|pull|adjust|change|"
                    r"double|triple|twice|half|times)\b|\bby " + _NUMBER)
_SET = re.compile(r"\bset\b")
_REPEAT = re.compile(
    r"^(?:(?:please|can you|could you|would you) )?"
    r"(?:retry|repeat|resend|reapply|again|once more|redo|do it|do that|try (?:that |it )?again)"
    r"(?: (?:that|it|this|my|the|last|same|previous|edit|change|request|please|again|one more time))*[.!?]*$")
# The artist leaves the value to SYNAPSE: "you choose", "use the numbers you suggested".
_CHOOSE = re.compile(
    r"\byou (?:choose|pick|decide)\b|\b(?:your (?:call|choice|pick)|up to you|whatever you (?:think(?: is (?:right|best|good))?|like|suggest\w*))\b")
_PICK_ONE = re.compile(r"\b(?:choose|pick) (?:a|an|the|some) (?:\w+ )?(?:brightness|exposures?|(?:levels?|values?)(?! of\b))\b"
    r"(?! (?:nodes?|cops?|tools?|parm\w*|attribute\w*|ramps?|maps?|textures?|curves?|menus?)\b)")
_SUGGESTED = re.compile(
    r"\b(?:use|set|try|apply|take|go with)\b(?P<what>[^.!?]*)\b(?:you|your) (?:just )?"
    r"(?:(?:suggest\w*|recommend\w*|propos\w*)(?: (?P<noun>\w+))?|gave|mentioned|said)\b")
_NOT_LEFT = re.compile(r"\b(?:don't|do not|never|not|before|if)\b[^.!?]*$")
_FOLLOW = re.compile(r"\b(?:it|its|that|this|same|another|them|their|one more)\b")
# A graph proposal can be applied later. Only explicit, observational tools
# may run in the held turn, even if a mode would also allow proposals.
_OBSERVE = frozenset({
    "houdini_get_parm", "houdini_get_usd_attribute", "synapse_inspect_node",
    "synapse_inspect_selection", "synapse_inspect_scene", "houdini_stage_info",
    "houdini_query_prims", "synapse_knowledge_lookup", "houdini_scene_info",
    "houdini_get_selection", "synapse_scout", "synapse_recall",
})


def _text(value):
    return " ".join(unicodedata.normalize("NFKC", value or "").casefold().split())


def _related(panel, text):
    if "exposure" in text or _how_bright(text):
        return True
    stops = _STOPS.search(text)
    if stops and (_LIGHT.search(text) or _CHANGE.search(text) or _DIRECTION.search(text)):
        return True
    if getattr(panel, "_exposure_deferred", False) is not True:
        return False
    if _REPEAT.fullmatch(text) or (stops and _FOLLOW.search(text)):
        return True
    question = _READ.match(text) or text.startswith("if ")
    return bool(question and (_LIGHT.search(text) or _FOLLOW.search(text)))


# "exposure on key, who's setting it" asks. The change words in it are somebody's, not an order.
_ASKS = re.compile(r"\b(?:who|whos|who's|what(?! (?:about|if)\b)|whats|what's|which|where|wheres|where's|why|how come|anything|anyone|something|some node|from where)\b")
# Said first, these make the whole line a question, also when it quotes a value: "so why is exposure on key 12".
_OPENS_ASKING = re.compile(r"(?:(?:so|and|but|hey|hi|hello|yo|dude|hmm+|also|wait|right|ok|okay|well|um|now|just curious|quick question|"
                           r"(?:(?:can|could) you )?(?:please )?explain|let me know|do you know|any idea|(?:(?:can|could) you )?(?:tell|show) me)\W+)*"
                           r"(?:who|whos|who's|what(?! (?:about|if)\b)|whats|what's|which|where|wheres|where's|why|how come)\b")
# "Is exposure set to 3": asks how things are. "Is it possible to set it to 3" and "are you able to" ask for the edit.
_ASKS_HOW_IT_IS = re.compile(r"(?:(?:so|and|but|hey|yo|also|actually|curious|wait|ok|okay|hmm+)\W+)*(?:(?:is|are|was|were|did)\b(?! (?:it (?:ok|okay|possible|fine)|there|you able|we able|thinking|hoping|going)\b)"
                              r"|(?:has|have) (?:you|we|i|any\w+|some\w+)\b)(?!.*\b(?:set it|to set|me set|i (?:said|meant|need|want)|ok exposure)\b)")
_AMOUNT = re.compile(r"\bby\b (?!what|which|who|a (?:node|script|light)|some)|\b(?:half|one|two|three|a|\d[\d.]*)(?: a| an)?(?: more| less)? stops?\b|\b(?:a (?:bit|touch|little|lot|tad)|slightly|double|twice|halve|triple)\b"
                     r"|\btoo (?:bright|dark|dim|hot|low|high)\b(?!.*\b(?:who|what|which|where|why)\b)")
_VERB = (r"(?:set|adjust|change|raise|lower|increase|decrease|brighten|darken|edit|add|reduce|apply|bump|boost|turn|push|pull|reset|write|keyframe|"
         r"make|bring|give|take|fix|dial|crank|drop|cut|kill|match|balance|double|halve|dim)")
_ORDERS = re.compile(r"\bwhy (?:not|don't|dont|can't|cant) (?:(?:we|you|i|just) )*%s\b|^(?:(?:please|pls|now|then|ok|okay|and|so|just|hey|lets|let's|go|maybe)\W+)*%s\b"
                     r"|\b(?:please|pls|can you|could you|would you|will you|you (?:should|can|could)|lets|let's|i(?:'d| would)? (?:want|need|like)(?: you)? to|"
                     r"don't you|and|then|so|just|how about|what about|what if (?:you|we|i))\W+(?:just |also |please |you |we )*%s\b(?! (?:\w+ )?(?:it|this|that)\b.*\b(?:nothing|no)\b)"
                     r"|(?:\d|[-,.;:!?])\W*(?:set|put|make|bring|drop|lower|raise) (?:it|that|this) (?:back |down |up )?(?:to |at )?-?\.?\d|^what i (?:want|need)\b|\b(?:which|that)(?: is|'s) why i (?:want|need)\b"
                     r"|[,.;:!?]\s*(?:please |just |then |so |and |now )*%s\b" % (_VERB, _VERB, _VERB, _VERB))


def _asks_about_it(text):
    return bool(_ASKS.search(text)) and not _ORDERS.search(text) and not _AMOUNT.search(text) and not _CHOOSE.search(text)


def _question(text):
    return bool(re.match(r"^read[ -]only\b", text) or _asks_about_it(text) and (_OPENS_ASKING.match(text) or not _stated_value(text)) or
                (_ASKS_HOW_IT_IS.match(text) and not _ORDERS.search(text) and not _AMOUNT.search(text) and not _CHOOSE.search(text)) or
                (text.startswith("if ") and text.endswith("?")) or
                (_READ.match(text) and not _CHANGE.search(text)))


def _stated_value(text):
    if _EXPOSURE_IS.search(text) and not _MOVES.search(text) and not _COMPARATIVE.search(text):
        return True
    # The value and the relevant word may occur anywhere in the same message.
    if _RELATIVE.search(text) or _COMPARATIVE.search(text) or _DIRECTION.search(text):
        return False
    return bool(("exposure" in text and _TO_VALUE.search(text)) or
                (_SET.search(text) and _BARE_NUMBER.search(text)))


# Words that can only mean how bright a light is; "dark" and "dim" can describe anything.
_HOW_BRIGHT = re.compile(r"\b(?:exposures?|brightness|brighter|darker|brighten|darken|dimmer|how (?:bright|dark|dim))\b"
                         r"|\btoo (?:bright|dark|dim)\b")
_NUMBERS = re.compile(r"\b(?:values?|numbers?|levels?|stops|amounts?)\b")
# What "you choose" is followed by: nothing, or how much.
_WHAT_IS_LEFT = re.compile(r"^\W*(?:(?:yourself|for me|please|then|it)\W*)*$"
                           r"|^\W*(?:the |a |an |what |which |its |their )?(?:\w+ ){0,3}?"
                           r"(?:(?:brightness|exposures?|how (?:much|bright|dark|dim|strong|far))\b(?! (?:is|are|stays?|looks?)\b)"
                           r"|(?:amounts?|levels?|values?|numbers?|stops)\b(?! (?:of|for|is|are|stays?|looks?)\b))")
_KEEPS = re.compile(r"\b(?:keep|leave|don't touch|do not touch|don't change|do not change|without changing)\b"
                    r"[^.!?]*\b(?:exposures?|brightness|bright|dark|lights?|lighting|it|alone|as (?:it is|is))\b")
_STAYS = re.compile(r"\b(?:exposures?|brightness)\b[^.!?;]*\b(?:stays?|staying|remains?|perfect|fine|good|as (?:it is|is))\b"
                    r"|\b(?:exposures?|brightness)\b(?:'s| (?:is|are|looks?|feels?|seems?)) (?:(?!not\b|never\b)\w+ )?"
                    r"(?:ok|okay|alright|all right|great|nice|right|correct)\b(?!-|\s+(?:to|up|off|if)\b)")
# "dark grey", "a bright red wall": a colour, not a light level.
_A_COLOUR = re.compile(r"\b(?:dark|darker|bright|brighter|dim)\s+(?:\w+ish\s+)?(?:gr[ae]y|red|green|blue|brown|black|"
                       r"yellow|orange|purple|pink|white|teal|navy|colou?r\w*|wood|oak|walnut|metal|stone)\b")


def _left_to_synapse(text):
    """The artist leaves a light's brightness, and not something else, to SYNAPSE.

    Anything unclear is not left: then SYNAPSE asks for the value, which costs less than a
    light changed unasked."""
    if _KEEPS.search(text) or _STAYS.search(text):
        return False
    plain = _A_COLOUR.sub("", text)
    if not _HOW_BRIGHT.search(plain):
        return False
    for left in _CHOOSE.finditer(text):
        rest = text[left.end():]
        what = _WHAT_IS_LEFT.search(rest)
        # A bare "you choose" leaves what the words before it asked for.
        if (what and not _NOT_LEFT.search(text[:left.start()])
                and (_HOW_BRIGHT.search(what.group(0)) or _HOW_BRIGHT.search(_A_COLOUR.sub("", text[:left.start()])))):
            return True
    left = _PICK_ONE.search(text)
    if left and not _NOT_LEFT.search(text[:left.start()]):
        return True
    for left in _SUGGESTED.finditer(text):
        what = left.group("what") + " " + (left.group("noun") or "")
        if (not _NOT_LEFT.search(text[:left.start()]) and not re.search(r"\bnot\b", left.group(0))
                and (_HOW_BRIGHT.search(what) or _NUMBERS.search(what))):
            return True
    return False


def refuse_request(panel, request):
    text = _text(request)
    if not _related(panel, text) or _question(text) or _stated_value(text) or _left_to_synapse(text):
        return False
    panel._exposure_deferred = True
    return True


def accepted(panel, request):
    # A rejected connection is not a new task. Keep the hold through a read
    # about that Exposure, then release generic retries for unrelated work.
    panel._exposure_deferred = _related(panel, _text(request))


def bind(worker, request, panel=None):
    text = _text(request)
    related = _related(panel, text)
    worker._exposure_left = _left_to_synapse(text) and not _question(text)
    worker._exposure_value_turn = worker._exposure_left or (
        related and not _question(text) and _stated_value(text))
    # "make the chair darker" is the model's to do, but not by dimming a light: no
    # brightness is written on a light that was there.
    worker._exposure_dim = bool(_COMPARATIVE.search(text)) and not _how_bright(text) and not related and not _INTENSITY_IS.search(text)
    worker._exposure_refused = None
    worker._exposure_read_only = related and not worker._exposure_value_turn


def _has_field(value, depth=0, word="exposure"):
    if depth > 32:
        return True  # an opaque payload cannot prove this edit out of scope
    if isinstance(value, str):
        # Includes aliases, USD inputs, encoded LOP controls, relative parm
        # paths and the separator repairs performed by core.parm_repair.
        return word in re.sub(r"[-_\s]+", "", _text(value))
    if isinstance(value, dict):
        return any(_has_field(k, depth + 1, word) or _has_field(v, depth + 1, word)
                   for k, v in value.items())
    if isinstance(value, (tuple, list)):
        return any(_has_field(item, depth + 1, word) for item in value)
    return False


_LIGHTS_INTENSITY = re.compile(r"(?<![a-z0-9_])(?:light_?intensity|(?:xn__)?(?:inputs[:_]?)?intensity(?:_[a-z0-9]{3,4})?)(?![a-z0-9_])")


def _names_a_lights_intensity(value, depth=0):
    """A light's own Intensity, in any spelling and inside a script; not a material's emission_intensity."""
    if isinstance(value, str):
        return bool(_LIGHTS_INTENSITY.search(_text(value)))
    items = [*value, *value.values()] if isinstance(value, dict) else value
    return (depth <= 32 and isinstance(value, (dict, list, tuple))
            and any(_names_a_lights_intensity(item, depth + 1) for item in items))


def _nodes(value, depth=0):
    """Every node path named in a call's arguments."""
    if isinstance(value, str):
        return {value.rstrip("/").casefold()} if value.startswith("/") else set()
    items = value.values() if isinstance(value, dict) else value
    if depth > 32 or not isinstance(value, (dict, list, tuple)):
        return set()
    return set().union(*(_nodes(item, depth + 1) for item in items))


def _stands_in(arguments, refused):
    """Intensity on a light whose Exposure was refused, or on one we cannot tell apart."""
    named = _nodes(arguments)
    return (_has_field(arguments, word="intensity")
            and (not refused or not named or bool(named & refused)))


def _on_a_new_node(worker, arguments):
    """The set_parm call writes on a node this request made, and nowhere else: a
    parameter name with a "/" in it can reach another node."""
    covers = getattr(getattr(worker, "_request_scope", None), "covers", None)
    if not callable(covers) or not isinstance(arguments, dict):
        return False
    batch = arguments.get("parms")
    names = [arguments.get("parm") or "", *(batch if isinstance(batch, dict) else ())]
    return covers(arguments.get("node")) is True and not any("/" in str(n) for n in names)


def starting_note(text, calls, made, new=None):
    """The line that names a new light's starting Exposure when ``text`` doesn't
    give the number, or "". ``calls`` are the request's (claim_check.request_calls);
    ``made`` answers whether this request made a node."""
    start = {}      # ``new`` tells a light this request made from one that was there
    for call in calls or ():
        given, result = call.get("input"), call.get("result")
        if (call.get("name") != "houdini_set_parm" or call.get("is_error") is not False
                or not isinstance(given, dict) or not isinstance(result, dict)
                or result.get("mismatch") or not made(given.get("node"))):
            continue
        pairs = dict(given.get("parms") or {}) if isinstance(given.get("parms"), dict) else {}
        if given.get("parm") is not None:
            pairs[str(given["parm"])] = given.get("value")
        for parm, value in pairs.items():
            if (_has_field(str(parm)) and isinstance(value, (int, float))
                    and not isinstance(value, bool)):
                start[given["node"]] = value
    said = {float(n) for n in re.findall(r"-?\d+(?:\.\d+)?", text or "")}
    left = {node: value for node, value in start.items()
            if "exposure" not in _text(text) or float(value) not in said}
    if not left:
        return ""
    what = "Starting brightness" if new is None or all(map(new, left)) else "Brightness SYNAPSE chose"
    return "\n\n%s, yours to change: %s." % (what, ", ".join(
        "%s Exposure %g" % (node.rsplit("/", 1)[-1], value) for node, value in left.items()))


def blocks(worker, name, arguments):
    if name in _OBSERVE:
        return False  # normal worker policy still applies
    if getattr(worker, "_exposure_read_only", False) is True:
        return True
    if getattr(worker, "_exposure_value_turn", False) is True:
        return False
    refused = getattr(worker, "_exposure_refused", None)
    if not _has_field(arguments):
        # A dimming request: no Intensity on a light that was there, whichever light it is.
        if (getattr(worker, "_exposure_dim", False) is True and _names_a_lights_intensity(arguments)
                and name != "synapse_solaris_build_graph"
                and not (name == "houdini_set_parm" and _on_a_new_node(worker, arguments))):
            return True
        return refused is not None and _stands_in(arguments, refused)
    if name == "synapse_solaris_build_graph" and refused is None:
        return False
    if name == "houdini_set_parm" and _on_a_new_node(worker, arguments):
        return False
    worker._exposure_refused = (refused or set()) | _nodes(arguments)
    return True


def refusal(worker):
    """What a refused call is told: the whole turn is held, or only this value."""
    return STOP if getattr(worker, "_exposure_read_only", False) is True else WRITE_STOP
