"""Hold relative or unspecified Exposure changes before Send.

Questions are observation-only. A stated value applies to the whole turn.
"Leave the exposure" goes on to the model, which may do the rest of the line and may not
change how bright any light is that was there.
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

from synapse.core import manual_history
from synapse.prompts import restore_order, then_set

WRITE_STOP = ("This request did not make that light, and I only set an existing light's Exposure "
              "to a value you state, so its brightness was left as it is. The rest of this "
              "request can go on. Do not send this value another way; say at the end that "
              "Exposure still needs a value.")
KEEP_STOP = ("The request says to leave the exposure as it is, so this edit was not made. The rest of this "
             "request can go on. Do not change how bright a light is another way, such as through its Intensity.")
UNCLEAR_STOP = ("The request gives no new Exposure for a light, so this edit was not made. The rest of this "
                "request can go on. Do not change how bright a light is another way.")
BACK_STOP = ("The request is to go back to a saved decision, and it doesn't name Intensity with a value. So this light's "
             "Intensity was left as it is. An Exposure in stops is not an Intensity. The rest of this request can go on.")
STOP = ("I only set a light's Exposure to a value you state. Tell me the value, "
        "for example: set the key Exposure to 2. Or ask me what it is now. "
        "I did not send this edit.")
_READ = re.compile(
    r"^(?:(?:please|can you|could you|would you) )?"
    r"(?:read|show|check|verify|inspect|describe|report|tell|which|(?:what|how)(?! about\b.*\b(?:stops?|up|down|more|less|brighter|darker|dimmer|higher|lower)\b)|where|why|is|does)\b")
# These look too, unless an order follows: "find a better exposure", "list them and match the key".
_LOOKS = re.compile(r"^(?:(?:please|can you|could you|would you) )?(?:list|count|compare|print|display|locate|look up|"
                    r"find(?! (?:me )?(?:a|an|some)\b)|give me (?:a list|the exposures? (?:of|on|for|values?)))\b(?!.*\b(?:right|better|best|good|correct|proper)\b)")
_LIGHT_WORDS = r"(?:light|lights|lighting|key|fill|rim|backlight|lamp|brighter|darker|brighten|darken)"
_LIGHT = re.compile(r"\b%s\b" % _LIGHT_WORDS)
_CHANGE = re.compile(
    r"\b(?:set|adjust|change|raise|lower|increase|decrease|brighten|darken|edit|add|"
    r"reduce|apply|repeat|retry|bump|boost|turn|push|pull|reset|write|keyframe)\b")
_INTENSITY_IS = re.compile(r"\bintensity\b[^.!?;\d]{0,30}\d")      # "set the intensity to 4"
_COMPARATIVE = re.compile(r"\b(?:brighter|darker|brighten|darken)\b")
# A stop of light is counted ("two stops", "a stop and a half") or said of a light ("stop down the
# rim"). Anything else that stops is a motion: "roll up to the wall and stop there".
_STOPS = re.compile(
    r"(?<!\bf-)(?<!\bf )(?:"
    r"\b(?:\d[\d.]*|half|third|quarter|two|three|four|five|six|seven|eight|nine|ten|few|couple(?: of)?|many|several|some|more|less|fewer|extra)[ -]+stops?\b"
    r"|(?<!\bto )\b(?:an?|one|another|single|full|whole)[ -]+stop\b(?! (?:sign|motion|frame|watch|light|button)\b)"
    r"|\bto (?:an?|one) stop (?:under|over|below|above|down|up|less|more|brighter|darker|hotter|dimmer)\b"
    r"|\bstop and a (?:half|third|quarter)\b"
    r"|\bstop (?:up|down) (?:on )?(?:(?:the|my|our|this|that|all) )*%(light)s\b"
    r"|\bstop (?:(?:the|my|our|this|that|all) )*%(light)s (?:light )?(?:up|down)\b"
    r")" % {"light": r"(?:\w*_?lights?_?\d*|key|fill|rim|backlight|lamp|dome|hdri|sun|sky|kicker|exposure)"})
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
_TO_VALUE = re.compile(r"\b(?:to|at|be|make it) " + _NUMBER)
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
    return re.sub(r"(?<![\w'./-])u(?= )", "you", " ".join(unicodedata.normalize("NFKC", value or "").casefold().split()))


def plain_text(line):
    """A typed line as every pattern here reads it."""
    return _text(line).replace("\u2019", "'").replace("\u2044", "/")


# How bright a light is, in words that name neither Exposure nor a stop: "double the light on the
# fill", "dome +1 ev", "the key is too bright, take it down". The light has to be named.
_A_LIGHT = r"\b(?:key|fill|rim|backlight|back light|kicker|dome|sun|sky|hdri|bounce|\w+_lights?\d*|lights?|lighting)\b"
_NAMED = r"(?:\w+_lights?\d*|(?:key|fill|rim|kicker|dome|sun|sky|hdri|moon|bounce|practicals?|(?:top|spot|area|back) ?lights?|lights?|lighting)(?:_\w+)?(?! (?:rig|setup|linker)))"
# "Crank the sun up", "knock rim_L down a bit". Turn, raise, lift, push and move can be about where it stands.
_TURNED = re.compile(r"\b(?:crank|knock|tone|ease|bring|take|dial|punch)\b (?:back |off |up |down )?(?:on )?(?:(?:the|my|that|this|our|those) )?(?:\w+ )?%s\b(?: light\w*)?(?: (?:up|down|back)\b)?" % _NAMED)
_DIMMED = re.compile(r"\b(?:dim|dimming|dimmed|brighten|brightening|darken|darkening) (?:(?:the|my|that|this|our|those) )?(?:\w+ )?%s\b|\b%s\b.*\bdimmer\b" % (_NAMED, _NAMED))
_PLACED = re.compile(r"\b(?:up|down) to (?!\d|-|half|zero|one|two|a quarter)|\b(?:closer|height|position|rotat\w*|aim\w*|point\w*|angle|degrees?|towards?|away|onto|over|under|behind|left|right|met(?:re|er)s?|units?|cm|m|off|on(?= ?$)|around)\b")
# A line of a light, how much and which way, and nothing else: "key -1", "less fill", "rim down a touch".
_LEVEL_WORD = re.compile(
    r"(?P<light>%s)(?:'s)?\b|(?P<level>(?:up|down|more|less|brighter|darker|dimmer|hotter|bright|double|twice|triple|halve|half|quarter|crank|bump|stronger|weaker|[+-]\d[\d.]*)(?!\w))|"
    r"(?:a|an|the|my|our|that|this|bit|touch|tad|hair|little|slightly|some|lot|much|way|on|of|from|to|by|be|as|in|and|coming|come|needs?|wants?|should|must|make|give|get|me|is|it|i|we|"
    r"please|pls|plz|thanks|thank|you|just|now|so|ok|okay|hey|lets|let's|can|could|would|maybe|lovely|nice|great|like|want|stops?|one|two|three|another|light)\b|[^\w+-]|[+-](?!\d)" % _NAMED)


def _only_a_level(text):
    """Read word by word: one pattern for the whole line takes minutes on a pasted list of lights."""
    at, light, level = 0, False, False
    while at < len(text):
        hit = _LEVEL_WORD.match(text, at)
        if not hit:
            return False
        # "More lights" asks for a light, "less key" for less of one.
        light = light or hit["light"] not in (None, "light", "lights", "lighting")
        level, at = level or bool(hit["level"]), hit.end()
    return light and level


_LIGHT_LEVEL = re.compile(r"\b(?:dimmer|brightness|ev|too (?:bright|dark|dim|hot))\b"
                          r"|\b(?:double|triple|halve|half|twice|more|less) (?:as much |of )?(?:the )?light\b(?! ?(?:s\b|link|node|rig|sample|sourc|prim|colou?r|wood|gr[ae]y))")


def _light_level(text):
    plain = _A_COLOUR.sub("", text)
    turned = _TURNED.search(plain)
    if _DIMMED.search(plain) or (turned and _DIRECTION.search(turned.group()) and not _PLACED.search(plain)):
        return True
    if _only_a_level(plain.strip()):
        return True
    level = _LIGHT_LEVEL.search(plain)
    return bool(level and re.search(_A_LIGHT, plain[:level.start()] + plain[level.end():]))


# "It stops the render", "the camera's fstop up a stop": no light level. "Build ... key brighter than fill" is new light.
_NO_LEVEL = re.compile(r"\b(?:it|that|this|which|he|she) stops\b|\b(?:f-?stops?|aperture)\b|^(?:please )?(?:build|create|set up) (?:me )?(?:a|an|two|three|some|new)\b"
                       r"|\b(?:darker|brighter) (?:\w+ ){0,2}(?:textures?|maps?|materials?|shaders?|hdris?|versions?|images?)\b")


def _related(panel, text):
    if then_set.value(text) is not None or _a_light_and_its_number(text):
        return True
    if _NO_LEVEL.search(text) and "exposure" not in text:
        return False
    if "exposure" in text or _how_bright(text) or _light_level(text):
        return True
    stops = _STOPS.search(text)
    if stops and (_LIGHT.search(text) or re.search(_A_LIGHT, text) or _CHANGE.search(text) or _DIRECTION.search(text)):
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
                              r"|(?:has|have) (?:you|we|i|any\w+|some\w+)\b|has (?:the|its|that|this)\b|should (?:i|we)\b|would (?!you\b)|do (?:you think|we|i|they)\b|any (?!chance|way)|does\b)(?!.*\b(?:set it|to set|me set|i (?:said|meant|need|want)|ok exposure)\b)")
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


_OPENER = (r"(?:(?:so|and|but|or|hey|hi|hello|yo|ok|okay|well|um+|uh+|hmm+|wait|also|now|actually|honestly|curious|just curious|quick (?:one|question|q)|"
           r"right|sorry|btw|random question|dumb question|question|please|pls|maybe|just|then|again|synapse)\b\W*)*")
_MORE = r"(?:brighter|darker|dimmer|hotter|lower|higher|up|down|less|more|stops?)"
# Politely asked for, and an order all the same: "can we get the fill a stop up", "could the rim be darker".
_POLITE = re.compile(r"(?:(?:can|could|may|might) (?:we|you)\b(?!.*\b(?:without|ever|at all)\b)|(?:can|could|may) i (?:get|have|please)\b|(?:can|could|may) (?!i\b|there\b).*\b(?:be|go|get|come|have) (?!below\b|above\b|over\b|under\b|past\b|negative\b).*" + _MORE + r"\b"
                     r"|(?:will|would|won't) you\b|(?:is|would) (?:it|there) (?:be )?(?:ok|okay|possible|fine|alright|cool|any chance|a chance|a way|any way)\b|(?:what|how) about\b|what if (?:we|you|i)\b(?!.*\b(?:does|do|will|would)\b)|why (?:not|don't|dont|can't)\b(?! (?:the|my|it|this|that)\b)|should be\b|do (?!i\b|we\b|you\b|they\b|these\b|those\b|\w*lights?\b))")
_STARTS_ASKING = re.compile(r"(?:who|whos|who's|what|whats|what's|which|where|wheres|where's|when|why|how|hows|how's|is|isn't|are|aren't|was|wasn't|were|am i|do|does|doesn't|did|didn't|"
                            r"has|hasn't|have (?:i|we|you|they|any\w*|the)|will|would|wouldn't|should|shouldn't|shall|can|could|couldn't|may|might)\b(?!,)"
                            r"|(?:i(?:'m| am)? )?(?:wonder(?:ing)?|curious|not sure|unsure|asking|trying to (?:understand|work out|figure out|see))\b.*\b(?:if|whether|why|how|what|which|who)\b(?!.*\byou (?:can|could|would|might)\b)|any (?:idea|reason|way to (?:tell|know|see|check))\b"
                            r"|(?:can|could|would|will) you (?:please |just |quickly )?(?:tell|explain|show|check|say|remind|describe|confirm|look|read|list|compare)\b|(?:tell|remind|show) me\b|explain\b"
                            r"|(?:the )?(?:total|difference|diff|gap|ratio|current|combined|average)\b.*(?:\?|\b(?:between|from|of|on|for|in)\b)")
# A condition, then a question about it, with no comma between: "if I raise the key does the fill change".
_IF_THEN_ASKS = re.compile(r"(?:if|when|whenever|once|with|after|by)\b.*\b(?:does|do|did|will|would|is|are|can|could|should|what|how|which|why)\b (?!you\b)(?:the|my|our|a|an|it|its|that|this|they|i|we|there|any\w*|every\w*|other|happens?|much|\w*_?lights?\w*|key|fill|rim|dome|sun|\w+_\w+)\b")
_IS_AN_ORDER = re.compile(r"(?:(?:can|could|would|will) you (?:\w+ )??|you (?:can|could|should|must|need to|have to) (?:\w+ )?|(?:i|we) (?:want|need|would like)\b|i'd (?:like|love|prefer)\b|(?:lets|let's|go|try|go ahead and) (?:\w+ )??)?%s\b(?! (?:is|was|are|vs|versus|or)\b)|(?:i|we) (?:want|need|would like)\b|i'd (?:like|love|prefer)\b|let's\b|lets\b" % _VERB)
_TAG = re.compile(r"\b(?:right|correct|yeah|yes|no|huh|eh|or not|or no)\W*\?+\W*$")


def _only_asks(text):
    """A question, whatever change words it quotes, with no order beside it. It goes to the model with
    every write held back, so a request mistaken for a question changes nothing either."""
    asks = False
    for part in re.split(r"(?<=[?])|[!;,:]+|\.(?!\d)|\s[-\u2013\u2014]+\s", text.replace("\u2019", "'")):
        part = re.sub("^\\W*" + _OPENER, "", part.strip())
        if not part:
            continue
        if _POLITE.match(part) and not re.match(r"(?:can|could|would|will) you (?:please |just |quickly )?(?:tell|explain|show|check|say|remind|describe|confirm|look|read|list|compare)\b", part):
            return False
        # "Check it and then raise the exposure" asks and orders.
        if re.match(r"(?:(?:can|could|would|will) you |tell|show|explain|check)", part) and re.search(r"\b(?:and|then) %s\b" % _VERB, part):
            return False
        if _STARTS_ASKING.match(part) or _IF_THEN_ASKS.match(part):
            asks = True
        elif _IS_AN_ORDER.match(part):
            return False
    if asks:
        return True
    return text.rstrip().endswith("?") and bool(_TAG.search(text) or (re.search(r"\b(?:than|too|vs|versus|same as|still)\b", text) and not _AMOUNT.search(re.sub(r"\btoo\b", "", text))))


# A question that ends in the order, with nothing between: "is the key at 2 set it to 3".
_SETS_IT = re.compile(r"(?<!\bi )(?<!\bto )(?<!\bwe )(?<!\byou )(?<!\bnot )(?<!\bjust )\b(?:set|put|make|bring|drop) (?:it|that|this)(?: back)? (?:to|at)\b|\bi (?:said|need|want|meant)\b|\bable to\b|\bforget to\b|^has to\b|^have the\b")
# Told, not asked for: "exposure 3 is too bright", "I set the key exposure to 3", "if the exposure is at 3 it clips".
_TOLD = re.compile(r"^(?:%s)?(?:(?:i|we|he|she|they|someone|somebody|you)(?:'ve| have| had)? (?:just |already |only )?(?:set|changed|put|had|left|raised|lowered|got)\b"
                   r"|(?:(?:the|my|our|an?|this) )?(?:\w+ ){0,2}?exposures?(?: (?:of|at))? -?\d[\d.]* (?:is|was|looks|look|looked|feels|seems|clips|gives|makes|does|did|blows|burns)\b"
                   r"|(?:(?:the|my|our) )?(?:\w+ ){0,2}?exposures? (?:was|is|sits|got|went) (?:already |now |still )?(?:set )?(?:to |at )?-?\d)" % _OPENER)
_REMEMBERED = re.compile(r"\b(?:i|we) thought\b|\b(?:already|just saying|yesterday|this morning|last (?:night|week))\b")
_IF_ONLY = re.compile(r"^(?:%s)?(?:if|when|with|at)\b" % _OPENER)


def _only_tells(text):
    """A remark that holds a value and orders nothing. It goes on, and no exposure is written."""
    if then_set.value(text) is not None:
        return False
    if _SETS_IT.search(text) or any(_IS_AN_ORDER.match(re.sub("^\\W*" + _OPENER, "", part.strip()))
                                    for part in re.split(r"[?!;,:]+|\.(?!\d)|\b(?:and|but|then|so)\b", text)):
        return False
    return bool(_TOLD.match(text) or (_REMEMBERED.search(text) and not re.search(r"\b(?:now|too|still)\b", text)) or (_IF_ONLY.match(text) and not re.search(r"\b%s\b" % _VERB, text)))


def _question(text):
    if then_set.value(text) is not None:        # "is the rim too dark? if so raise it to 7" ends in an order
        return False
    if _only_asks(text) and not _a_light_and_its_number(text) and not (_stated_value(text) and _SETS_IT.search(text)):
        return True
    return bool(re.match(r"^read[ -]only\b", text) or _asks_about_it(text) and (_OPENS_ASKING.match(text) or not _stated_value(text)) or
                (_ASKS_HOW_IT_IS.match(text) and not _ORDERS.search(text) and not _AMOUNT.search(text) and not _CHOOSE.search(text)) or
                (text.startswith("if ") and text.endswith("?")) or
                (_READ.match(text) and not _CHANGE.search(text) and not re.search(r"\b(?:and|then) (?:please )?%s\b" % _VERB, text)) or
                (_LOOKS.match(text) and not _CHANGE.search(text) and not _ORDERS.search(text.replace("give me", "list"))) or manual_history.asks(text))


_CLAUSES = re.compile(r"[!?;,()]|\.(?!\d)|\b(?:and|but|with|while|without)\b")
_NOT_ITS_VALUE = re.compile(r"\b(?:unchanged|untouched|avoid|stop|kept|ignore|skip|nobody|as (?:it )?is|"
                            r"(?:not|never) (?:be )?(?:set|supposed|go))\b|n't\b")


def _stated_value(text):
    """The line gives the exposure its number. "Set the roughness to 0.4 with the exposure
    unchanged" has a number, and it isn't the exposure's."""
    if then_set.value(text) is not None:
        return True
    if _a_light_and_its_number(text):
        return True
    if not _has_a_value(text):
        return False
    parts = [part for part in _CLAUSES.split(text) if "exposure" in part]
    return not parts or any(re.search(r"\d", part) and not _NOT_ITS_VALUE.search(part) for part in parts)


# "Set fill to 2", "key at 2.5 please", "dome -> 0", "fill 0.75": a light, its number and nothing else.
_VALUE_WORD = re.compile(
    r"(?P<light>%s)(?:'s)?(?![\w'])|(?P<number>-?(?:\d+(?:\.\d+)?|\.\d+)(?![\w%%/]|\.\d))|(?P<to>(?:to|at|@|exactly|=|->|\u2192|:)(?!\w)|(?<=[-=])>)|"
    r"(?:a|the|my|our|its|please|pls|plz|thanks|thank|you|ta|cheers|just|now|so|ok|okay|hey|yo|lets|let's|can|could|would|we|on|i|i'd|like|want|needs?|should|must|be|"
    r"set|sett|put|putting|change|gimme|make|bring|take|get|try|have|go|goes|mind|dial|crank|drop|raise|lower|dim|brighten|bump|push|pull|up|down|back|light|level|exposure|instead|then|for|me)(?![\w'])|[\s,.;!?=>-]" % _NAMED)


# "..., it's blowing out": a reason behind the number, unless a word in it can change what is asked.
_BEHIND = re.compile(r"[,;.] (?!.*(?:\d|\?|n't\b|\b(?:nope?|not|never|except|but|only|if|when|unless|until|instead|actually|wait|by|back|%s)\b)).*$" % _NAMED)
# "... so it reads from that side", "because it's flat", "to separate him from the wall": said for the
# value just given. A word that takes the order back, or gives another one, leaves the line as it is.
_REASON = re.compile(r"[\s,;.-]+(?:just )?(?:so|because|cause|'cause|cuz|coz|bc|since|as (?:it|its|it's|the|this|that|we|i|he|she|they)|"
                     r"for (?!now\b)[a-z]+|(?:\w+ ){1,2}(?:can't|cant|cannot) (?:see|read|tell)|to (?!-?[\d.])[a-z]+|"
                     r"(?:i|we) (?:want|wanna|need|like)|(?:it|that|this)(?:'s|s| is| looks?| feels?| reads?| needs?)|looks?|feels?|too)\b(?! far\b)")
_TAKES_IT_BACK = re.compile(r"\d|\?|\b(?:but|if|unless|until|till|instead|actually|wait|except|only|nvm|never ?mind|or|maybe)\b|\b(?:as|like) (?:it|that|this) (?:is|was)\W*$|\bas (?:is|was)\b")
_ANOTHER_ORDER = re.compile(r"(?:\b(?:so|and|then|please|pls|just|now|can you|could you|let's|lets|(?:i|we)(?:'d| would)? (?:want|need|like) (?:you )?to)|[,;.])\W+(?:please |just |then |now |lets |let's |maybe |(?:can|could) you )*%s\b" % _VERB)
_FRONT_IS_MORE = re.compile(r"\d|\?|\b(?:if|when|once|after|before|unless|until|leave|keep|hold|wait|don't|dont|never|stop|should|what|how|why|who|which|was|were|had|used|or|maybe)\b")
# "Up half a stop to 6", "from 4 to 7": the last number is the value.
_WAY_THERE = re.compile(r"(?:\bby )?\b(?:an?|one|two|three|half an?|\d[\d.]*)(?: and a half)?(?: more| full)? stops?,? (?=(?:up |down )?to -?[\d.])|\bfrom -?\d[\d.]* (?=(?:up |down )?to -?[\d.])")


def _the_order_in(text):
    """The line without its reason, behind the value or in front of it."""
    text = _WAY_THERE.sub("", text)
    number = re.search(r"(?:^|(?<=[\s>=:]))-?(?:\d+(?:\.\d+)?|\.\d+)(?![\w%/]|\.\d)", text)
    if not number or _TOLD.match(text) or _WHETHER.match(text):
        return text
    before, behind = text[:number.start()], text[number.end():]
    asked = re.match(r"(?:hey |ok |okay |and |so )?(?:can|could|would|will) (?:you|we)\b", before)
    why = _REASON.match(behind)
    told = re.sub(r"\W+$", "", behind) if asked else behind
    if why and not _TAKES_IT_BACK.search(told) and not _ANOTHER_ORDER.search(told) and (
            re.search(r"\b(?:to|put|be|go|need|want|%s)\b|[=@]|->" % _VERB, before) or re.match(r"[\s,;.-]+(?:to|for)\b", behind) or not re.search(r"\b(?:at|is|was|of)\b", before)):
        behind = ""
    parts = re.split(r"(?:[,;.!]|\s[-\u2013\u2014]+|\bso|\band)\s+", before)
    if len(parts) == 1 and re.match(r"(?:to|for) (?!-?[\d.])", before):       # "to get some shape set the key to 6"
        parts = re.split(r"\s+(?=(?:set|put|make|bring|take|push|pull|raise|lower|drop|crank|dial|bump|boost|turn)\b)", before, maxsplit=1)
    front, order = before[:len(before) - len(parts[-1])], parts[-1]
    if front.strip() and not _FRONT_IS_MORE.search(front) and not any(re.match(r"%s\b" % _VERB, re.sub("^\\W*" + _OPENER, "", p.strip())) for p in parts[:-1]):
        named = set(re.findall(r"\b%s" % _NAMED, front)) - {"light", "lights", "lighting"}
        if re.search(r"\b%s" % _NAMED, order):
            before = order
        elif len(named) == 1 and re.search(r"\b(?:it|that|this)\b", order):
            before = re.sub(r"\b(?:it|that|this)\b", named.pop(), order, count=1)
    return before + number.group() + behind


_WHETHER = re.compile(r"(?:should|is|are|was|were|do|does|did|has|why|how|what|who|which|would (?!you\b|we\b))\b")


def _a_light_and_its_number(text):
    """One number and a named light, read word by word, so that a word about anything else ends it."""
    if _WHETHER.match(text) or re.search(r"\d %s" % _NAMED, text):       # "3 key lights" counts them
        return False
    text = _BEHIND.sub("", _the_order_in(text))
    at, seen, numbers = 0, {"light": False, "to": False}, 0
    while at < len(text):
        hit = _VALUE_WORD.match(text, at)
        if not hit:
            return False
        numbers += bool(hit["number"])
        seen["to"] = seen["to"] or bool(hit["to"])
        seen["light"] = seen["light"] or hit["light"] not in (None, "light", "lights", "lighting")
        at = hit.end()
    # "Fill down 2" is two less, "fill down to 2" is 2.
    return numbers == 1 and seen["light"] and (seen["to"] or not (
        _DIRECTION.search(text) or _MOVES.search(text) or _COMPARATIVE.search(text) or re.search(r"[-+]\d|\b(?:bring|take|get|drop|dim|crank|try|back)\b", text)))


def _has_a_value(text):
    if _a_light_and_its_number(text):
        return True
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


# One part of a line at a time: "the exposure looks good" and "raise it" say different things.
_PARTS = re.compile(r"[!?;,:]|\.(?!\d)|\s[-\u2013\u2014]+\s|\b(?:and|but|then|so|now|just|while|because|since)\b")
_EXPOSURE = r"\b(?:exposures?|brightness|light levels?)\b"
_TOUCH = (r"(?:touch|chang|alter|adjust|edit|modify|modif|mess|play|fiddl|fool|tweak|mov|rais|lower|increas|decreas|reduc|"
          r"bump|boost|drop|push|pull|set|brighten|darken|make|making|turn|crank|bring|go|cut|reset|keyframe|write)(?:e|es|s|ed|ing)?\b")
_DO_NOT = r"(?:\b(?:don't|dont|dnt|do not|doesn't|never|without|not|shouldn't|mustn't|no (?:need|reason) to)\b)"
# "Don't touch it" forbids. "Don't forget to raise it" and "don't raise it too far" ask for it.
_HANDS_OFF = re.compile(_DO_NOT + r"(?: (?!(?:forget|hesitate|be|worry|stop|mind|leave|keep|only|afraid|let)\b)\w+){0,4}? " + _TOUCH + r".*"
                        r"|\b(?:no|zero) (?:\w+ )?(?:changes?|edits?)\b.*|\bnothing (?:about|on|to do with|in) .*|\bsame (?=exposure).*|\bhands off\b.*|\bexcept(?: for)?\b.*|\bnot (?:the |its |their )?" + _EXPOSURE + ".*")
_ONLY_SO_FAR = re.compile(r"\b(?:more than|too (?:much|far|high|low|many)|(?:that|so) (?:much|far)|by|unless|until|till|yet|enough)\b")
_LEAVE = re.compile(r"(?<!don't )(?<!dont )(?<!not )(?<!never )(?<!can't )(?<!cannot )(?<!won't )"
                    r"\b(?:leav(?:e|ing)|keep(?:ing)?(?! (?:on )?\w+ing\b)|hold(?:ing)?|preserv(?:e|ing)|maintain(?:ing)?|retain|lock) .*")
_RIGHT = (r"(?:right(?! (?:now|away))|good|fine|ok|okay|alright|great|perfect|nice|lovely|beautiful|approved|locked(?: down)?|final|finali[sz]ed|signed off|"
          r"correct|spot on|done|unchanged|untouched|balanced|dialled in|dialed in|nailed|settled|frozen|off[ -]limits|the same|left (?:alone|as)|"
          r"where (?:it should|i want|we want|it needs)|as (?:it )?is|not (?:the|a|my|our) (?:problem|issue))\b(?!-| (?:to|up|down|if|enough)\b)")
_ITS = _EXPOSURE + r"(?: (?:of|on|for|in) (?:\w+ ){0,2}?\w+)?"
_IS_RIGHT = re.compile(
    _ITS + r"(?:(?:'s| (?:is|are|was|were|looks?|feels?|seems?|reads?|has|have))(?: (?:been|already|now|really|all|so|totally|absolutely|pretty|about|exactly|for \w+))*)? "
    + _RIGHT + r".*|(?P<stays>" + _ITS + r"(?: (?:should|must|can|will|to))? (?:(?:be |to be )?(?:left alone|untouched|unchanged)|stays?|staying|remains?|works)\b.*|"
    + _ITS + r" (?:(?:should|must|can|may)(?: not|n't)|can't|cannot|(?:is not|isn't) to|(?:should|must|can) never) (?:be )?(?:chang|touch|mov|adjust|alter)\w*.*)")
# "Make sure the exposure is right", "until the exposure is right": that is still to be done.
_STILL_TO_DO = re.compile(r"\b(?:%s|get|make sure|ensure|want|need|until|till|if|when|once)\b|%s" % (_VERB, _DO_NOT))
_LIKED = re.compile(r"\b(?:(?<!not )(?<!isn't )(?<!aren't )(?:happy|fine|good|ok|okay|pleased) with|nothing wrong with|no (?:problems?|issues?) with|"
                    r"(?:good|great|nice|perfect)(?= exposure)|(?<!don't )(?<!dont )(?<!not )(?<!didn't )(?:like|likes|liked|love|loves|loved|approved?|approves|signed off on|locked)) .*" + _EXPOSURE + ".*")
# "Leave the exposure a stop lower", "it should stay higher": that is a change.
_YET_CHANGED = re.compile(r"\b(?:up|higher|lower|raising|lowering|increasing|decreasing|climbing|brighter|darker|going|stops?|slightly|a (?:bit|touch|little|tad)|double|half)\b|\d")
_BRIGHTENS = re.compile(
    r"\b(?:put|set|bring) (?:it|that) back\b|\bit(?:'s| is| feels| looks) (?:still |now |a bit |way )*too (?:hot|bright|dark|dim|low|high)\b|"
    r"(?:^|, |\b(?:like|want|wants|needs?|(?:could|should) be) )(?:it |that )?(?:(?:a (?:bit|touch|little|tad)|slightly|even|still|maybe|much|way) )*"
    r"(?:brighter|darker|hotter|up|down|more|less|higher|lower)(?=\s*(?:$|,|of it|please|though|would|than))|"
    r"\b(?:set|put) (?:the |my )?(?:%s )+to -?\.?\d|"
    r"\b(?:raise|lower|lift|bring|push|pull|bump|boost|brighten|darken|dim|drop|crank|dial|knock|halve|double|increase|decrease|reduce|cut|match|(?<!\w )up)\b"
    r" (?:\w+ ){0,2}?(?:it|that|this|them|everything|%s)\b(?!.*\b(?:closer|height|position|back|forward|left|right|towards?|away|onto|on|over|under|behind|metres?|meters?|units?|cm|m)\b)"
    r"|(?:^|, )(?:(?:please|still|also|maybe) )*(?:change|adjust|tweak|fix|set|edit|make) (?:it|that|this)\b(?= so\b|\s*(?:$|,))" % (_LIGHT_WORDS, _LIGHT_WORDS))
_ASKED = re.compile(r"^\W*(?:why|what|which|who|how|where|should|shall|is|are|was|were|does|do(?!n't| not)|did|has|have|can i|could i|will|if)\b")


# "Don't touch anything except the exposure" is about the exposure after all.
_ALL_BUT_IT = re.compile(r"\b(?:don't|dont|do not|nothing|never|not|leave|keep)\b.*\bexcept\b.*" + _EXPOSURE)
_GONE_WRONG = re.compile(r"\b(?:too|issue|problem|yesterday|before|earlier|last|in v\d+)\b")
_ANOTHER_VERB = re.compile(r"(?<!\bor )(?<!\bnor )(?<!\bto )(?<!\bwhen )(?<!\byou )(?<!\bi )(?<!\bwe )(?<!\bthe )\b" + _TOUCH)


def _kept_in(part):
    """The words that say to leave something as it is, up to the end of this part."""
    if _ALL_BUT_IT.search(part):
        return None
    right = _IS_RIGHT.search(part)
    if right and not (_GONE_WRONG.search(re.sub(r"\bnot (?:the|a|my|our) \w+", "", right.group())) or
                      (re.search(r"\blet\b", part[:right.start()]) if right["stays"] else _STILL_TO_DO.search(part[:right.start()]))):
        return right
    hands_off = _HANDS_OFF.search(part)
    # "Without moving the light raise the exposure": a second verb is an order of its own.
    if hands_off and not _ONLY_SO_FAR.search(hands_off.group()) and len(_ANOTHER_VERB.findall(hands_off.group())) < 2:
        return hands_off
    return next((hit for hit in (_LEAVE.search(part), _LIKED.search(part)) if hit and not _YET_CHANGED.search(hit.group())), None)


def _without_the_kept(text):
    """What the line asks for beside leaving the exposure as it is, or None when it doesn't ask that."""
    kept, rest = False, []
    text = re.sub(r"\b(everything|anything|all) but\b", r"\1 except", text.replace("\u2019", "'"))
    for part in _PARTS.split(text):
        part = " ".join((part or "").split())
        found = None if _ASKED.match(part) else _kept_in(part)
        if found:
            kept = kept or bool(re.search(_EXPOSURE, found.group())) or _how_bright(found.group())
            part = part[:found.start()]
        if not re.fullmatch(r"(?:(?:the|my|our|its|their|this|that|please|ok|okay|i|we|key|fill|rim|think|said|make|sure)\b\W*)*", part):
            rest.append(part)
    return ", ".join(rest) if kept else None


def _left_alone(text):
    """The line says to leave the exposure, and nothing else in it is about how bright a light is."""
    rest = _without_the_kept(text)
    return rest is not None and not (
        re.search(_EXPOSURE, rest) or _how_bright(rest) or re.search(r"\bstops\b|\b(?:a|one|half) stop\b", rest) or _BRIGHTENS.search(rest) or _asks_about_it(rest))


# Words that move a value. A line about exposure without any of them orders nothing.
_MOVED = re.compile(r"\b(?:%s|dimmer|hotter|tweak|more|less|higher|lower|too|better|another|different|wants?|needs?|should|make|raising (?:it|the)|"
                    r"lift|nudge|ease|tone|knock|dim|upwards?|downwards?|swap|copy|use|try|double|half|quarter|dimming|dimmed|some|to (?:zero|one|two|three|four|five|six|seven|eight|nine|ten))\b"
                    # a first word nobody knows, such as a misspelled verb, with the exposure as its object
                    r"|^(?:please |keep |just )?(?!(?:good|great|nice|same|love|like|fyi|got|any|no)\b)[a-z]+ (?:with )?(?:the |its |my |this |that )(?:\w+ )?exposures?\W*$"
                    r"|%s (?:leave|keep)\b" % (_VERB, _DO_NOT))


def _orders_a_change(text):
    return bool(_MOVED.search(text) or _CHANGE.search(text) or _COMPARATIVE.search(text) or _DIRECTION.search(text) or
                _RELATIVE.search(text) or _STOPS.search(text) or _BRIGHTENS.search(text) or re.search(r"\d", text)
                or _REPEAT.fullmatch(text))


_MAKES_ONE = re.compile(r"\b(?:add|create|build|insert|another|new|extra|one more|a second)\b")

#: "One more stop on key light" and "add a bit more light" are about what is there.
_MORE_OF_IT = re.compile(r"\b(?:stops?|ev) (?:on|to|of|in|for)\b|(?<!one )\bmore light\b")


def _for_a_new_light(text):
    """"Add one more light, a bit dimmer than the key": how bright the new one is, set against one that is there.
    Taking a line so wrong writes nothing on a light that was there: ``bind`` keeps those shut."""
    from synapse.panel import one_thing
    # "At three stops" is no second thing that the line asks for.
    text = re.sub(r" (?:at|with|of) (?:\d+(?:\.\d+)?|%s) (?:stops?|ev)(?: of exposure)?(?= *(?:$|[,.;!]))" % "|".join(_WORDS), "", text, flags=re.I)
    # "Key down 1.5 stops" reads as one light too, so the line has to say that it is a new one.
    if one_thing.one(text) != one_thing.LIGHT or not _MAKES_ONE.search(text.lower()) or _MORE_OF_IT.search(text.lower()):
        return False
    lamp = r"(?:[\w'-]+ ){0,3}?" + one_thing._LAMP + r"\b"
    rest = re.sub(r"\b(?:than|as|under|over|below|above|like|after|before|behind|beside|opposite|next to) (?:the|my|our|that|this) " + lamp,
                  " ", text.lower())
    return not re.search(r"\b(?:the|my|our|that|this|those|these|both|all|every|each|other|existing) " + lamp
                         + r"|\b(?:everything|else|others|rest|both|all of|them|overall|scene|shot|render|picture|image)\b", rest)


_NOT_JUST_BACK = re.compile(r"\d|n't\b|\b(?:not|never|no|dont|except|instead|than|unless|if|but|half|double|twice|higher|lower|hotter|more|less|from|past|away|beyond|off (?:the|our|that))\b")


def goes_back(line):
    """"Bring the key back to the approved level": the value was said when it was decided. It has to be there
    in the saved decision (decision_hold.brings_back); an amount or a comparison beside it is another value."""
    from synapse.prompts.decisions import mentions
    text = plain_text(line)
    return bool(mentions(line or "") and not _NOT_JUST_BACK.search(text) and not _AMOUNT.search(text) and not _COMPARATIVE.search(text)
                and not _question(text) and not _left_alone(text) and not _only_tells(text))


def names_this(line, node, decision):
    """Every light that the line names is this node, by its own name or in the decision's words."""
    named = {w for hit in re.findall(r"\b%s" % _NAMED, plain_text(line)) for w in re.findall(r"[a-z]+", hit)} - {"light", "lights", "lighting"}
    ours = plain_text(re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(node or "").rstrip("/").rsplit("/", 1)[-1])) + " " + plain_text(decision)
    if not named <= set(re.findall(r"[a-z]+", ours)):
        return False
    # "key2" is not "Key": a number that is part of a light's name has to be in this one's.
    numbered = re.findall(r"\b(%s)_?(\d+)\b" % _NAMED, plain_text(line))
    return all(re.search(r"%s[\s_]*(?:light[\s_]*)?0*%d(?!\d)" % (re.escape(word.rstrip("_")), int(number)), ours) for word, number in numbered)


def refuse_request(panel, request):
    """Hold an order. A line that neither asks nor orders goes on: ``bind`` keeps the model off the
    exposure there, so taking it wrong costs a sentence and never a light."""
    text = _text(request)
    if _left_alone(text) or not _orders_a_change(text) or _only_tells(text) or _for_a_new_light(text):
        return False
    if not _related(panel, text) or _question(text) or _stated_value(text) or _left_to_synapse(text) or goes_back(request):
        return False
    panel._exposure_deferred = True
    return True


def accepted(panel, request):
    # A rejected connection is not a new task. Keep the hold through a read
    # about that Exposure, then release generic retries for unrelated work.
    text = _text(request)
    panel._exposure_deferred = _related(panel, text) and not _left_alone(text) and not _for_a_new_light(text)


def bind(worker, request, panel=None):
    text = _text(request)
    new = not _left_alone(text) and not _stated_value(text) and _for_a_new_light(text)
    related = _related(panel, text) and not new
    kept = _left_alone(text)
    # An Intensity with its number in the same line was asked for. Any other would stand in for the exposure.
    worker._exposure_kept = kept and ("exposure" if _INTENSITY_IS.search(_without_the_kept(text)) else "brightness")
    worker._exposure_left = _left_to_synapse(text) and not _question(text)
    worker._exposure_value_turn = worker._exposure_left or (
        related and not kept and not _question(text) and _stated_value(text) and not _only_tells(text))
    # "make the chair darker" is the model's to do, but not by dimming a light: no
    # brightness is written on a light that was there.
    worker._exposure_dim = new or bool(_COMPARATIVE.search(text)) and not _how_bright(text) and not related and not _INTENSITY_IS.search(text)
    worker._exposure_refused, worker._exposure_left_out = None, frozenset()
    # "Put the key back to what was approved": an Exposure of 5.5 stops must not land on its Intensity.
    # Questions too: "put the key back to what we agreed and render" can read as one.
    worker._exposure_back = goes_back(request) or ("intensity" not in text and restore_order.points_back(request or ""))
    worker._intensity_said = bool(_INTENSITY_IS.search(text))
    unclear = related and not kept and not worker._exposure_value_turn and not _question(text) and (
        not _orders_a_change(text) or _only_tells(text))
    worker._exposure_unclear = unclear
    # A fraction is worked out, so its number isn't in the line.
    worker._exposure_said = None if worker._exposure_left or re.search(r"\d\s*/\s*\d", text) else _numbers_in(text)
    if worker._exposure_value_turn and then_set.value(text) is not None:
        worker._exposure_said = frozenset({then_set.value(text)})       # not the number it is checked against
    worker._exposure_read_only = related and not kept and not worker._exposure_value_turn and not unclear


def bind_to_both(worker, request, earlier, panel=None):
    """``earlier`` is the request that ``request`` answers, and the model is given both. What either
    one says to leave stays, and a number stands when either states it."""
    from types import SimpleNamespace
    first = SimpleNamespace()
    bind(first, earlier, panel)
    bind(worker, request, panel)
    for name in ("_exposure_kept", "_exposure_dim", "_exposure_unclear", "_exposure_read_only", "_exposure_back", "_intensity_said"):
        setattr(worker, name, getattr(worker, name) or getattr(first, name))
    for name in ("_exposure_value_turn", "_exposure_left"):
        setattr(worker, name, getattr(worker, name) or getattr(first, name))
    both = (worker._exposure_said, first._exposure_said)
    worker._exposure_said = None if None in both else both[0] | both[1]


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
        if call.get("name") == PLACE_LIGHT and call.get("is_error") is False and isinstance(result, dict):
            if isinstance(result.get("exposure"), (int, float)) and result.get("node"):
                start[result["node"]] = result["exposure"]
            continue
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


def _numbers_in(text):
    """The numbers a line states, with their sign: "-2" and "minus 2" are not 2."""
    text = re.sub(r"\b(?:minus|negative) (?=\.?\d)", " -", text.replace("\u2212", "-"))
    text = re.sub(r"\b(?!ev\d)(?:[a-z]\w*_[a-z]*|[a-z]{2,})\d\w*\b(?!\.\d)", " ", text, flags=re.I)        # "light1" states no 1
    text = re.sub(r"\b(?:(?:light|lamp|camera|cam) |[a-eg-su-wyz]|(?!(?:exposure|intensity|ev|by|to|at|is)-)[a-z]{2,}-)\d+\b(?!\.\d)(?= .*\d)", " ", text, flags=re.I)      # nor "light 1 to 3"
    return frozenset(round(float(n), 4) for n in re.findall(r"(?<![\w.)])-(?:\d+(?:\.\d+)?|\.\d+)|(?<!-)(?:\d+(?:\.\d+)?|\.\d+)|(?<=[\w)]-)\d+(?:\.\d+)?", text))


def _is_said(value, said):
    """``value`` can be text or a list of one, which Houdini takes as the number too."""
    while isinstance(value, (list, tuple)) and len(value) == 1:
        value = value[0]
    if isinstance(value, bool):
        return True                 # a switch, such as the exposure's own on and off
    try:
        value = float(value)
    except (TypeError, ValueError):
        return not re.search(r"\d", str(value))        # "set", the word of the control beside it
    return round(value, 4) in said


def _says(worker, arguments, word):
    """Whether each number a plain parameter write gives this setting is one the line says. A
    script or a graph can't be read that way and passes."""
    said = getattr(worker, "_exposure_said", None)
    if said is None or not isinstance(arguments, dict):
        return True
    batch = arguments.get("parms")
    pairs = [(arguments.get("parm") or arguments.get("attribute") or "", arguments.get("value")),
             *(batch.items() if isinstance(batch, dict) else ())]
    return all(_is_said(value, said) for name, value in pairs if _has_field(str(name), word=word))


def _goes_on_intensity(worker, name, arguments):
    """On an order to go back to a decision: an Intensity that nobody gave, on a light that was there."""
    return (getattr(worker, "_exposure_back", False) is True and _names_a_lights_intensity(arguments)
            and name != "synapse_solaris_build_graph"
            and not (getattr(worker, "_intensity_said", False) and _says(worker, arguments, "intensity"))
            and not (name == "houdini_set_parm" and _on_a_new_node(worker, arguments)))


def blocks(worker, name, arguments):
    worker._exposure_to_intensity = False
    if name in _OBSERVE:
        return False  # normal worker policy still applies
    if getattr(worker, "_exposure_read_only", False) is True:
        return True
    if name == PLACE_LIGHT:
        return False            # it makes a light and edits none; a value nobody gave was taken out (for_a_new_light)
    if _after_left_out(worker, arguments):
        return True
    if _goes_on_intensity(worker, name, arguments):
        worker._exposure_to_intensity = True
        return True
    if getattr(worker, "_exposure_value_turn", False) is True:
        return not _says(worker, arguments, "exposure")
    kept = getattr(worker, "_exposure_kept", False) or (getattr(worker, "_exposure_unclear", False) and "brightness")
    if kept:
        writes = _has_field(arguments) or _names_a_lights_intensity(arguments) and (
            kept == "brightness" or not _says(worker, arguments, "intensity"))
        return writes and not (name == "houdini_set_parm" and _on_a_new_node(worker, arguments))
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


# -- a new light's own exposure ------------------------------------------------------------------------

PLACE_LIGHT = "synapse_place_light"
_WORDS = {w: str(n) for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_N = r"(-?(?:\d+(?:\.\d+)?|\.\d+))"
_END = r"(?![\w%]|\.\d)"
_GIVEN = re.compile(
    r"\b(?:exposure|ev)\b(?:\s*[=:]\s*| (?:(?:of|is|at|to|be|set|set to|around|about|roughly|approximately|maybe|like|value|value of) ){0,3})" + _N + _END
    + r"|(?<![\w.])" + _N + r" ?(?:stops?|ev)\b|(?<![\w.])" + _N + _END + r" (?:of )?exposure\b")
_BRIGHT = r"(?:brighter|dimmer|darker|hotter|weaker|stronger|(?:less|more|as|half as|twice as) (?:bright|strong|hot|intense|exposure|light)|half|twice|stops?|ev|exposure)"


def _another_light():
    from synapse.panel import one_thing
    return r"(?:the|my|our|that|this) (?:[\w'-]+ ){0,2}?" + one_thing._LAMP + r"\b"


def _as_numbers(line):
    text = re.sub(r"\b(%s)\b" % "|".join(_WORDS), lambda m: _WORDS[m.group()], " ".join((line or "").lower().split()))
    return re.sub(r"\b(?:minus|negative) (?=\.?\d)", "-", text.replace("\u2212", "-"))


def _set_against(text):
    """How bright one light is beside another that is named: "2 stops under the key", "a bit dimmer than the fill"."""
    return re.search(r"\b%s(?: [\w-]+)?,? (?:than|as|of|under|over|above|below|down from|up from) %s" % (_BRIGHT, _another_light()), text)


def _exposures_given(line):
    """The exposures a line gives a new light as numbers: "exposure 5", "at 2 stops". The number of lights isn't
    one, nor what another light has, nor a distance from one."""
    out = set()
    for part in re.split(r"[;,!?\n]|\.(?!\d)|\b(?:and|but|then)\b", _as_numbers(line)):
        if re.search(_another_light() + r" (?:is|was|has|sits|stays|at|reads)\b", part):
            continue
        part = re.sub(r"\b(?:not|never|no|instead of|rather than)\b(?: [a-z]+){0,3} " + _N, " ", part)
        part = re.sub(_N + r"(?: ?(?:stops?|ev))? (?:under|over|above|below|down from|up from|brighter than|dimmer than|darker than|hotter than) " + _another_light(), " ", part)
        out |= {round(float(next(n for n in m.groups() if n)), 4) for m in _GIVEN.finditer(part)}
    return frozenset(out)


_ANSWER = re.compile(r"(?:(?:ok|okay|yes|make|it|set|to|go|with|let's|say|use|at|about|around|exposure|ev|a|just|try|be|should) )*" + _N + r"(?: ?(?:stops?|ev))?(?: (?:please|then|is fine|is good|thanks))?[.!]?")


def _answered(worker, line):
    """"4" or "make it 4", right after the model asked how bright."""
    found, before = _ANSWER.fullmatch(_as_numbers(line).replace(",", "")), getattr(worker, "_replied_before", None)
    said = before() if found and callable(before) else ""
    return {round(float(found.group(1)), 4)} if "?" in said and re.search(r"\b(?:exposure|bright\w*|stops?|ev)\b", said, re.I) else set()


def for_a_new_light(worker, arguments):
    """``(arguments, exposure left out or None)`` for a call that makes one new light. A number that isn't in the
    artist's words is left out, and the light starts at SYNAPSE's own. It stays when the artist left it to the
    model, or said how bright the light is against another one."""
    if not isinstance(arguments, dict) or arguments.get("exposure") in (None, "") or getattr(worker, "_exposure_read_only", False) is True:
        return arguments, None
    line, value = worker._asked(), arguments["exposure"]
    said = _exposures_given(line) | _answered(worker, line)
    if not isinstance(value, bool) and said and _is_said(value, said):
        return arguments, None
    if getattr(worker, "_exposure_left", False) is True:
        return arguments, None
    beside = not said and _set_against(_as_numbers(line))
    if beside and not _is_said(value, _numbers_in(_as_numbers(line))):          # the distance itself is no exposure
        return arguments, None
    return {k: v for k, v in arguments.items() if k != "exposure"}, value


def say_left_out(worker, result, value):
    """The call's answer, with what was left out. The light it made keeps its exposure for the rest of the request."""
    import json
    try:
        body = json.loads(result["content"])
        node, now = body["node"], body["exposure"]
    except (KeyError, TypeError, ValueError):
        return result                                   # refused or unread: nothing was made that could be told of
    if result.get("is_error"):
        return result
    worker._exposure_left_out = getattr(worker, "_exposure_left_out", frozenset()) | {str(node).casefold()}
    body["exposure_note"] = ("Exposure %s was left out: SYNAPSE didn't find it in the artist's words. The light starts at %s. Say so, and don't set it "
                             "another way. The artist can say: set its exposure to a number." % (value, now))
    return dict(result, content=json.dumps(body, sort_keys=True))


def _after_left_out(worker, arguments):
    """An Exposure nobody gave, sent again for the light it was just left out of."""
    made = getattr(worker, "_exposure_left_out", None)
    return bool(made) and _has_field(arguments) and bool(_nodes(arguments) & made)


def refusal(worker):
    """What a refused call is told: the whole turn is held, or only this value."""
    if getattr(worker, "_exposure_to_intensity", False) is True:
        return BACK_STOP
    if getattr(worker, "_exposure_kept", False):
        return KEEP_STOP
    if getattr(worker, "_exposure_unclear", False):
        return UNCLEAR_STOP
    return STOP if getattr(worker, "_exposure_read_only", False) is True else WRITE_STOP


def reason(worker):
    return "exposure_left_alone" if getattr(worker, "_exposure_kept", False) else "exposure_value_not_stated"
