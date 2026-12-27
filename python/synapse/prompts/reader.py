"""One typed line, read against the scene: do it, ask one question, or leave it alone.

``read`` returns a ``Reading``:

``act``   exactly one action fits, every value it needs is there, and no word is left over
``ask``   one action fits, but a value is missing or something in the line was not understood
``pass``  anything else. The line goes to the model unchanged

Acting on a line that asked for nothing is worse than missing one that did, so
every doubt moves a line from ``act`` to ``ask``, or from ``ask`` to ``pass``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from synapse.scene_recipes import names
from synapse.scene_recipes.names import NODE, PRIM

from . import cache_check, cloth, commands, dive, dive_plain, evidence, fire, first_cache, groom, leftover, loose, modeling, one_light, no_change, pages, records, rig_wish, saved, scene_file, seen, shot, simulation, smoke, subnet, there_already, untested, whole, words
from .actions import ACTIONS, CONSENT, LOOK
from .words import Text
from .world import World

ACT, ASK, PASS = "act", "ask", "pass"
#: Longer than this is a brief, not a request for one action.
_LONGEST = 320
#: More unread words than this, and the line was probably about something else.
_MOST_LEFT = 4


@dataclass(frozen=True)
class Reading:
    route: str
    action: str | None = None
    values: Mapping[str, Any] = field(default_factory=dict)
    asks: str | None = None                # the value to ask for; None asks yes or no
    options: tuple[str, ...] = ()
    left: tuple[str, ...] = ()             # words that were not understood
    why: str = ""


#: A second reading can't change these.
_FINAL = ("not one short request", "it quotes someone", "the setups are switched off", "it is about later, or about another program")


def _pass(why: str) -> Reading:
    return Reading(PASS, why=why)


# -- what kind of sentence it is --------------------------------------------------

_POLITE = re.compile(
    r"\b(?:(?:can|could|will|would) (?:you|we|i|u)|would you mind|do you mind|(?:is|would) it (?:be )?possible|"
    r"any chance (?:of|you|we|i)|can this|could this|mind (?:adding|making|putting|setting|if you)|how about|please|pls|plz)\b|"
    r"\b(?:can|could) (?:(?:the|this|that|my|our) )?[\w/']+(?: [\w/']+){0,4} (?:get|have|go|be|come)\b")
_ASKS = re.compile(
    r"^(?:(?:so|ok|okay|and|but|hey|hi|hm+|um+|wait|well|also|yo|quick question|question)[ ,:-]+)*"
    r"(?:what|what's|whats|which|how|how's|why|who|who's|whose|when(?! you)|when's|where|where's|is|isn't|are|aren't|"
    r"am|was|were|do|does|did|didn't|doesn't|don't (?:you|we)|has|have (?:we|you|i)|had|should(?! (?:be|read|look|see|get)\b)|shouldn't|"
    r"would(?! you mind)|can|could|will|any idea|anyone|explain|tell me|wondering|curious|i wonder|remind me|"
    r"show me how|teach|describe|(?:talk|walk) me through|help me (?:understand|see why)|give me (?:a|the) reason)\b")
_LATER = re.compile(
    r"\b(?:tomorrow|tonight|overnight|later|tbd|next (?:week|time|month|shot)|(?:mon|tues|wednes|thurs|fri|satur|sun)day|soon|"
    r"eventually|someday|not yet|for now|hold off|wait (?:for|until|till)|until|till|unless|"
    r"once (?:i|we|you|he|she|they|it|the|this|that|layout|\w+ing)|"
    r"when (?!you (?:get|have|can)|possible|free)\w+|"
    r"(?:after|before) (?:i|we|you|he|she|they|it|the|this|that|lunch|\w+ing|dailies|review)|"
    r"afterwards?|after that|then|first (?:we|i|you)|going to|gonna|will be|planning|plan to|might|"
    r"if (?!you (?:can|could|don't mind|get|have)|possible|that's ok|it's not)\w+)\b")
_DONE = re.compile(
    r"\b(?:already|(?:i|we|he|she|they|someone|somebody|client|\w+'s) (?:just |have |has )*(?:lit|made|added|built|did|put|"
    r"set|rendered|scattered|assigned|imported|used|had|liked|said|wrote|asked|wanted|tried|got|gave|did|changed|"
    r"brought|cached)|(?:said|says|told|asked) (?:to|me|us|that)|disagree|translate|yesterday|last (?:week|time|night|version)|used to|was|were|had been|thanks for|great job|nice job)\b")
_EDITS = re.compile(
    r"\b(?:rotat|mov|shift|swap|switch|replac|delet|remov|renam|duplicat|tweak|adjust|nudg|rais|lower|increas|decreas|"
    r"reduc|bump|dim|brighten|darken|chang|edit|modif|scal|animat|doll(?:y|ies|ied)|orbit|pan|keyfram|unassign|"
    r"disconnect|flip|mirror|align|resiz|reset|clean|convert|match|copy the|undo|redo|revert|debug|compar|updat|"
    r"optimi[sz]|export|sav|hid|unhid|bypass|disabl|parent|snap|crop|blur|extrud|bevel|subdivid)(?:e|es|ed|ing|s|d|y|ies)?\b|"
    r"\bturn (?:up|down)\b|\b(?:up|down) to\b|(?<!\bset )(?<!\bput )\b(?:up|down) (?:a|by|half)\b|\btoo (?:\w+ )?\w+|"
    r"\b(?:more|less|higher|softer|harder|brighter|darker|warmer|cooler|wider|tighter|closer|bigger|smaller|rougher|"
    r"shinier|stronger|weaker|longer|shorter|faster|slower)\b(?! (?:cameras?|cams?|light rig|shots?|copies|lamps|lights|chairs)\b)")
_RENDERERS = re.compile(r"\b(?:v-?ray|arnold|redshift|render ?man|prman|octane|mantra|cycles|eevee|corona|unreal|storm|"
                        r"maya|substance|mari|zbrush|blender|nuke|c4d|cinema ?4d|katana)\b")
_OPINION = re.compile(r"\b(?:always|usually|often|never|generally|normally|typically|i (?:think|like|love|hate|prefer|wish|feel|hope)|"
                      r"looks? (?:good|great|fine|nice|better|bad|weird|off|amazing)|makes? sense|should have|could have|(?:would|might|could) (?:be|look|feel) \w+|birthday|film|boring|reads like|looks like a|what would you|tacky|honestly|overused|"
                      r"would have|maybe|not sure|worth|the client|director)\b")
_QUOTE = re.compile(r"(?<!\w)(['\"])(?=\S)((?:(?!\1(?!\w)).)*\s(?:(?!\1(?!\w)).)*)\1(?!\w)")
_NOT = re.compile(r"\b(?:no|not|don't|dont|do not|never|without|nothing|none|isn't|aren't|won't|can't|cannot|"
                  r"shouldn't|stop|avoid|minus|instead of|rather than|except|skip|leave)\b")
_RENDER_NOW = re.compile(r"\brender (?:it|this|that|the|a|an|frames?|now|out|one|all|every|\d)|\b(?:start|kick off|launch|run) (?:a |the )?render")
_CODE = re.compile(r"[{}`;]|\bimport \w+\n|==|\b(?:def|return|vex|python|wrangle|hscript|expression)\b")
#: "the crate has no light at all" says what is missing. It does not forbid it.
_LACKS = re.compile(
    r"\b(?:has|have|got|there(?:'s| is| are)|with|still|is|are)?\s*(?:no|without(?: any)?|not (?:have )?(?:a|any)|missing)\s+"
    r"(?:\w+ )?(?:lights?|lighting|cameras?|cam|materials?|shader|render (?:setup|settings)|karma(?: settings)?)(?: node)?\b"
    r"(?:\s+(?:at all|yet|on it|in here|in it|(?:on|in) (?:this|the) (?:stage|scene)|whatsoever))+|"
    r"\b(?:isn't|is not|not) (?:lit|shaded|imported)(?: yet)?\b|\bnot a single light\b|"
    r"\b(?:\S+|there) (?:has|have|is|'s|with) no (?:karma |render )?(?:settings?|setup|camera|lights?|lighting|material|shader)(?: node)?\b|"
    r"\b(?:no|not) (?:render(?:ing|s)?|need to render) (?:yet|now|though|tho|please|pls)\b|\b(?:don't|do not|no need to) render\b(?: (?:it|anything|yet))*|"
    r"\bthere's no (?:lights?|lighting|cameras?|materials?|shader|karma|render settings)\b|"
    r"\bbefore i forget\b|\b(?:nothing|not) (?:fancy|special|crazy|too fancy)\b|\bno (?:rush|hurry|fuss|frills|worries|big deal)\b|"
    r"\bnot in here\b|\b(?:nothing|not much) (?:here|there|in (?:it|here)) (?:yet)?|\bstop asking\b")

_MAKE = (r"(?:add|build|bung|chuck|create|do|drop|generate|get|give|gimme|help|i'?d like|i'?ll take|i need|i want|i'?d love|send|push|introduce|"
         r"kick|knock|lay|let'?s|make|mock|need|needs|pop|prep|prepare|put|rig|set|slap|sort|spin|stick|throw|want|"
         r"wants|we need|we want|whip|block|start|should|use|new|another|assign|apply|paint|color|shade|light|frame|"
         r"import|bring|load|pull|drag|scatter|distribute|sprinkle|spread|strew|litter|populate|fill|cover|dress|"
         r"instance|configure|initialize|throw|dump|plonk|whack|pls|please|plz)")
_WANTS = re.compile(r"\b%s\b" % _MAKE)
_STATES = re.compile(r"\b(?:is|are|was|were|has|have|comes|looks|seems|feels|goes|works|keeps|makes|gets|reads|loving|happy|love)\b|\w's\b|'(?:m|re|ve)\b|"
                     r"\b(?:i|we|they) (?:never |only |just |also )?(?:made|did|had|got|\w+ed)\b")


#: "the set lighting is flat", "the camera on set": a thing, not an order.
_NOUNS = re.compile(r"\b(the|a|this|that|our|my|on|off) (?:(?:film|movie|whole|full|main|key|fill|rim|light) )*(?:set|light|rig)\b")
_ON_SET = re.compile(r"\b(the|this|that|our|my|on|off) set\b", re.I)


def _sentences(low: str) -> list[tuple[int, int]]:
    out, start = [], 0
    for stop in re.finditer(r"(?<=[\w)\]'\"%])[.!?]+(?=\s|$)|\s-\s|;", low):
        out.append((start, stop.end()))
        start = stop.end()
    if start < len(low):
        out.append((start, len(low)))
    return [(a, b) for a, b in out if low[a:b].strip(" .!?-;")]


def is_question(low: str) -> bool:
    """A request put as a question ("can you add...") is not one."""
    low = low.strip()
    if re.match(r"(?:(?:so|and|but|hey|ok) )?(?:what(?!'s left)|where|how(?! about)|why(?! not)|when(?! you)|who|which)\b", low):
        return True
    if _POLITE.search(low):
        return bool(re.match(r"(?:can|could|would) (?:you|we|i) (?:please )?(?:tell|explain|say|describe|remind|see|use|even)\b|"
                             r"(?:can|could|will) (?:i|we) (?:use|see|even|still|ever)\b", low))
    return bool(_ASKS.match(low)) or low.endswith("?")


# -- the actions that open or read something -----------------------------------------

_THING = r"(?:node|thing|one|object|prim|bit|part)s?"
_LOOKS: tuple[tuple[str, str, str], ...] = (
    ("open_render_workspace", r"\brender[- ]?(?:workspace|wks?pa?ce?|window|dialog)\b",
     r"\b(?:open|show|bring|pull|get|see|go to|take me|launch|where|up|pls|please)\b|^\W*(?:the )?render[- ]?(?:workspace|window)\W*$"),
    ("open_saved_networks", r"\b(?:saved|stored) (?:networks?|recipes?|setups?|graphs?)\b|\bnetwork (?:library|recipes)\b|"
     r"\b(?:networks?|recipes?|setups?) (?:i|we|i've|we've|that i|that we) (?:have )?(?:saved|stored|kept)\b|\b(?:saved|stored|kept) (?:a|some|my|the) (?:networks?|setups?)\b.*\b(?:browse|look through|see|show|find|open)\b", r""),
    ("restore_session", r"\b(?:session|chat|conversation|talk|messages|thread|history)\b",
     r"\b(?:restore|reopen|recover|lost|resume|bring|get|pull|load|continue|pick)\b(?=.*\b(?:back|previous|last|old|earlier|"
     r"restore|reopen|recover|yesterday|before|restart\w*|crash\w*|resume|left off)\b)|\bback\b"),
    ("spatial_read", r"\bspatial (?:read|check|view|report)\b|\bspatial(?:ly)?\b(?=.*\bcam)|\bcamera'?s? ?(?:path|move(?:ment)?|motion|trail|travel|track)\b|"
     r"\b(?:path|move|motion) of (?:the |my )?cam(?:era)?\b|\bhow (?:near|close|far)\b.*\bcam(?:era)?\b|"
     r"\bcam(?:era)?\b.*\bhow (?:near|close|far)\b|\bcam (?:path|move|trail)\b|\bwhere (?:does|is) (?:the |my )?cam(?:era)? (?:go|going|travel)|"
     r"\bhow (?:near|close|far)\b.*\bcam_\w+|\b(?:gap|distances?|clearance|space) (?:between|from|of) (?:the |my )?cam\w*|\bcam(?:era)? clearance\b|"
     r"\bcam\w*\b.*\b(?:near|close|hit|clip|bump|intersect|touch)\w*\b.*\b(?:along|during|move|path|frame|over the shot)\b",
     r"\b(?:check|show|read|see|look|how|draw|trace|analy[sz]e|measure|where|what|review|spatial|clearance|give|get|plot|display|run)\b"),
    ("scene_report", r"\b(?:scene|file|hip|setup|stage|project|shot)\b(?: \w+)? (?:report|summary|overview|breakdown|write[- ]?up|audit|rundown)\b|"
     r"\b(?:report|summary|overview|breakdown|write[- ]?up|audit|rundown|run-?through|inventory)\b.*\b(?:scene|file|hip|setup|project|everything|shot|whole|stage)\b|"
     r"\b(?:scene|file|hip|project)\b.*\b(?:report|summary|overview|breakdown|write[- ]?up|audit|rundown)\b|"
     r"\b(?:what(?:'s| is| do we have| have we got| all is| else is)|anything)\b(?: \w+)? (?:in|inside|broken in|wrong with|wrong in) (?:this|the|my|our) (?:scene|file|hip|project)\b|"
     r"\b(?:summari[sz]e|audit|report on|document|sum up) (?:this |the |my )?(?:whole |entire )?(?:scene|file|hip|project|setup)\b|"
     r"\bwalk me through (?:it|this|everything)\b|\b(?:summari[sz]e|list(?: out)?|go (?:through|over)|walk me through) (?:everything|what's|all|what is)\b.*\b(?:here|inside|scene|file|hip)\b|"
     r"^\W*(?:full |quick )?report\W*(?:please|pls)?\W*$", r""),
    ("identify_selected", r"\b(?:selected|highlighted|picked|selection)\b|\bthis %s\b|\b(?:have|got) selected\b|\bidentify\b|\b(?:i|i've|i just) (?:clicked|picked|selected)\b" % _THING,
     r"\bwhat(?:'s| is| are| does| do|s)?\b.*\b(?:do|does|for|is|are|this|selected|selection|picked|highlighted|called)\b|"
     r"\bidentify\b|\b(?:explain|describe|label|tell me about|name) (?:the |this |my )?(?:selected|selection|highlighted|picked|this|%s)" % _THING),
)
_CACHE = r"(?:file ?caches?\d*|filecaches?\w*|cach(?:e|es|ing)\d*|sims?(?:ulation)?s?)"
_PROGRESS = re.compile(
    r"\bhow (?:far|long|much|many|is|are|'s)\b|\bhow's\b|\b(?:progress|status|percent|eta|remaining|left)\b|"
    r"\b(?:is|are|has|did)\b.*\b(?:done|finished|finish|complete|running|going|writing|through)\b|\bstill (?:going|running|writing|caching)\b|"
    r"\b(?:done|finished) (?:yet|caching)\b|\bwhere (?:is|are|'s)\b|\bcheck (?:on )?|\bwhat frame\b")
#: No cache is named. It means the cache only while there is something to tell about one.
_HOW_IS_IT = re.compile(
    r"how(?:'s| is|s) (?:it|that|this|everything|things) (?:going|coming(?: along| on)?|doing|looking|progressing)(?: so far)?|how(?:'s| is|s) it|"
    r"how are (?:we|things) (?:doing|going|looking)|how far(?: along)?(?: (?:is it|are we|did it get|has it got(?:ten)?))?|"
    r"(?:is (?:it|that|this)|are we) (?:done|finished|ready|there|still (?:going|running|writing))(?: yet)?|(?:has|did) it finish(?:ed)?(?: yet)?|"
    r"(?:done|finished) yet|(?:any |what's the |show (?:me )?(?:the )?)?(?:progress|status|eta)|how (?:long|much|many)(?: \w+)?(?: is| are)? (?:left|to go|remaining)")
_MAKES_ONE = re.compile(r"\b(?:make|animate|smooth|change|fix|add|create|build|delete|remove|slow|speed|save|keyframe|edit|"
                        r"adjust|shorten|extend|write|clear|turn off|mute|quiet|hide|close|rename|move|start a|new)\b")


def _look(text: Text, world: World) -> Reading | None:
    low = text.low
    if _NOT.search(re.sub(r"\bwhy not\b", "", low)) or re.search(
            r"\b(?:tomorrow|later|tonight|next week|once i|after (?:i|we|that|this)|before (?:i|we)|if (?:i|we|it))\b", low):
        return None
    if re.search(r"\b(?:send|push|import|bring|scatter|assign)\b.*\b(?:stage|lops?|solaris|to|on)\b", low) and not re.search(r"\b(?:chat|session|conversation)\b", low):
        return None
    if re.search(r"\b(?:show up|appear|turn up|land|come in|end up)\b.*\b(?:stage|lops?|solaris)\b", low):
        return None
    for action, about, wants in _LOOKS:
        hit = re.search(about, low)
        if not hit or (wants and not re.search(wants, low)):
            continue
        rest = re.sub(r"\bwrite[- ]?up\b|\b(?:anything|what's|something) new\b", " ", low[:hit.start()] + " " + low[hit.end():])
        if action == "scene_report":
            rest = re.sub(r"\bwrite (?:me |us |up )?(?:a |the )?", " ", rest)
        if _MAKES_ONE.search(re.sub(r"\bhow close\b|\b(?:its|the|this|my|whole) move\b", " ", rest)) or re.search(r"\b(?:how (?:do|does|can|would)|why)\b", low):
            continue
        if action == "restore_session" and re.search(r"\bsave\b", low):
            continue
        return Reading(ACT, action)
    return None


def _first_cache(text: Text, world: World) -> Reading | None:
    """One solver: offer the node after it. None: say there is nothing to cache yet."""
    sims = first_cache.solvers(world)
    if sims is None or not first_cache.asked(text.said):
        return None
    if not sims:
        return Reading(ACT, "cache_none")
    near = _cache_near(text, world, sims)
    if len(near) == 1:
        return Reading(ASK, "cache_add", {"node": near[0]})
    return Reading(ASK, "cache_add", {}, asks="node", options=near)


def _cache_near(text: Text, world: World, among: tuple[str, ...]):
    """The cache nodes the line means: named, or by the network each sits in."""
    nodes = tuple(k for k in world.things if k.kind == NODE and k.path in among)
    hits = words.mentions(text, nodes)
    if hits:
        for a, b, _ in hits:
            text.mark(a, b)
        return tuple(dict.fromkeys(p for _, _, p in hits))
    picked = tuple(p for p in world.selection if p in among)
    if picked and re.search(r"\b(?:this|selected|selection|picked)\b", text.low):
        return picked
    said = set(re.findall(r"[a-z0-9]+", text.low))
    near = tuple(p for p in among if any(
        part in said and part not in ("obj", "geo", "stage", "cache", "filecache", "sim", "the", "out", "a")
        for step in p.lower().split("/") for part in re.split(r"[_\d]+", step)))
    return near or among


_ORDERS = re.compile(r"(?:^|[.!;:,]\s*|\b(?:and|so|now|please|pls|just|then) )(?:(?:ok|okay|hey|right|so|and|now|please|pls|just|yes|also|go ahead and) )*"
                     r"(?:stop|cancel|kill|abort|halt|quit|end|interrupt|pull|run|start|kick|write|do|make|bake|begin|cache|launch|fire|save|get|recache|go|render|follow|back|no longer|don't let|let|set|only|put|turn|switch|keep|force|enable|disable|nothing|wrap|package|build|create|convert|generate|stay|lock|bring|use|allow|leave local)\b|"
                     r"\b(?:needs? (?:to|a|it|that|this|the|my|some)|want|wants|i'd like|let's|needs|sh(?:ou)?ld (?:just|only|be|stop|go|follow|use|write)|you (?:can|may)|from now on|back to|belongs?|supposed to|(?:can|could|would|will) (?:you|we|i|this|that|the)|please|pls|plz|time to)\b")


def orders(low: str) -> bool:
    """The line tells somebody to do something, and does not only mention it."""
    return bool(_ORDERS.search(low))


def _consent(text: Text, world: World) -> Reading | None:
    low = text.low
    question = is_question(low)
    blocked = bool(_LATER.search(low) or _DONE.search(low) or re.match(r"\W*(?:maybe |probably )?(?:i|we|they)(?:'ll| will)\b", low))
    local = re.search(r"\blocal[- ]?(?:only|mode)\b", low)
    private = re.search(r"\b(?:keep|make|force) (?:everything|it all|all of it|this|it) (?:on (?:this|my) (?:machine|computer|pc|workstation)|local|offline)\b|"
                        r"\bnothing (?:should |can |may |must )?(?:leaves?|leaving) (?:this|my|the) (?:machine|computer|pc|workstation)\b|"
                        r"\bnothing\b[^.;]*\b(?:may|can|should|must|gets? to)? ?(?:leaves?) (?:this|my|the) (?:machine|computer|pc|workstation|building)\b", low)
    if local or private:
        if question or blocked:
            return None
        off = re.search(r"\b(?:off|disable|leave|exit|out of|stop|end|quit|deactivate|drop|lift|allow|remove|unset|kill)\b", low.replace(private.group(), " ") if private else low)
        no = re.search(r"\b(?:don't|dont|do not|not|never|no)\b", re.sub(r"\bno (?:longer|more)\b", "off", low))
        if no and not private:
            return None
        if re.search(r"\b(?:no longer|no more|not local)\b", low):
            off = True
        if local and not off and not re.search(
                r"\b(?:on|enable|go|turn|switch|use|activate|start|set|put|stay|run|make|want|need|back)\b", low) and \
                Text(re.sub(r"local[- ]?(?:only|mode)", "", low)).left():
            return None
        return Reading(ASK if off else ACT, "local_only", {"on": not off})

    asset = re.search(r"\b(?:hda|otl|digital asset)s?\b", low)
    if asset:
        if question or blocked or _NOT.search(low) or not re.search(
                r"\b(?:make|build|create|turn|generate|wrap|package|convert|want|need|new|can i get|give|like|please|pls)\b", low):
            return None
        if re.search(r"\b(?:install|update|edit|fix|open|delete|unlock|load|existing)\b", low):
            return None
        values = {}
        name = words.new_name(text) or words.loose_name(text)
        if name:
            values["name"] = name
        if ":" in text.said:
            told = text.said.split(":", 1)[1].strip(" .,")
            values["description"] = told
        else:
            told = re.search(r"\b(?:hda|otl|digital asset)\b(?: (?:for|that|which|of|to|with))?\s+(.+)$", text.said, re.I)
            values["description"] = told.group(1).strip(" .,") if told else text.said
        return Reading(ASK, "build_hda", values)

    low = re.sub(r"\b(?:please )?(?:don't|dont|do not) let (?:it|that|this|them) (?:finish|continue|carry on|go on|keep going|complete|run)\b", "stop it", low)
    cache = re.search(r"\b%s\b" % _CACHE, low) or next(iter(words.mentions(
        text, tuple(k for k in world.things if k.path in world.caches))), None)
    if not cache:
        return None
    if _PROGRESS.search(low) and (question or not re.search(r"\b(?:stop|cancel|kill|start|run|write)\b", low)) and \
            not re.search(r"\b(?:will|would|does|do|should) (?:it|this|that|the|caching)\b|\bhow (?:do|does|can)\b", low):
        among = world.running or world.caches
        if re.search(r"\b(?:disk|space|big|size|gb|frames per)\b", low) or _LATER.search(low):
            return None
        near = _cache_near(text, world, among)
        if not among:
            return None
        return Reading(ACT, "cache_status", {"node": near[0]} if len(near) == 1 else {})
    if question or blocked:
        return None
    if re.search(r"\bupdate mode\b|\b(?:auto|manual)\w*[- ]updat", low):
        return None                                         # Houdini's own update mode
    mode = ("auto" if re.search(r"\bauto(?:matic(?:ally)?)?\b|\b(?:by|on) (?:itself|its own|themselves|their own)\b", low) else
            "manual" if re.search(r"\bmanual(?:ly)?\b(?! (?:updat\w*|range))|\bby hand\b|\bonly when i (?:say|ask|tell)", low) else
            "use_default" if re.search(r"\b(?:use|follow|back to)\b.*\bdefault\b", low) else None)
    negated = _NOT.search(re.sub(r"\b(?:stop|not? longer)\b", "", low))
    if mode and not negated:
        every = re.search(r"\b(?:all|every|each|both|everything)\b|\bcaches\b|\bcaching\b(?!.*\bthe\b)", low)
        near = _cache_near(text, world, world.caches)
        if len(near) == 1 and (not every or len(world.caches) > 1 or re.search(r"\bfilecache\d", low)):
            return Reading(ASK, "cache_mode", {"node": near[0], "mode": mode})
        if every or not world.caches:
            return Reading(ASK, "cache_mode", {"mode": mode})
        return Reading(ASK, "cache_mode", {"mode": mode}, asks="node", options=near)
    if negated or not orders(low) and len(low.split()) > 5:
        return None
    if re.search(r"\b(?:stop|cancel|kill|abort|halt|quit|end|interrupt|pull the plug)\b", low):
        if re.search(r"\b(?:at|after|on) frame \d", low):
            return None                                     # the card stops it now
        if not world.running:
            return Reading(ACT, "cache_status", {}) if world.caches else None       # it says nothing is writing
        near = _cache_near(text, world, world.running)
        if len(near) == 1:
            return Reading(ASK, "cache_stop", {"node": near[0]})
        return Reading(ASK, "cache_stop", {}, asks="node", options=near)
    if _EDITS.search(low) or re.search(r"\b(?:pause|hold|freeze|suspend|add|create|new|clear|purge|open|load|read|find|connect|path|folder|version)\b", low):
        return None
    if re.search(r"\b(?:run|start|kick|write|do|make|bake|begin|go|cache|launch|fire|save|get|need|want|recache)\b", low):
        if not world.caches:
            return None
        near = _cache_near(text, world, world.caches)
        if len(near) == 1:
            return Reading(ASK, "cache_start", {"node": near[0]})
        return Reading(ASK, "cache_start", {}, asks="node", options=near)
    return None


_TO_MODEL = re.compile(r"(?:switch|change|go|move|swap)(?: the model| models| engines?)? (?:back )?to (?:the )?(.+?)(?: model| engine)?|"
                       r"(?:use|pick|choose|select|try) (?:the )?(.+?)(?: model| engine)?(?: (?:for the next|from now).*)?")


def _pick_model(text: Text, world: World) -> Reading | None:
    """A model by its name, and only one the panel lists. Its permission step is unchanged."""
    said = _TO_MODEL.fullmatch(commands.plain(text.said))
    if not said or not world.models:
        return None
    wanted = set(re.findall(r"[a-z]+|\d+", next(g for g in said.groups() if g)))
    near = tuple(name for name in world.models
                 if wanted and wanted <= set(re.findall(r"[a-z]+|\d+", (name + " " + world.models[name][1]).lower())))
    if len(near) == 1:
        return Reading(ACT, "pick_model", {"model": near[0]})
    return Reading(ASK, "pick_model", {}, asks="model", options=near[:9]) if near else None


_RENDER = re.compile(
    r"\brender\b(?!er|ing)(?![- ]?(?:settings?|setup|workspace|wks?pa?ce?|window|node|rop|region|view|stats|farm settings|delegate|engine|pass|passes))")
_FRAMES = re.compile(r"\bframes? (\d+)(?:\s*(?:-|to|through|thru|until)\s*(\d+))?\b|\b(\d+)\s*(?:-|to)\s*(\d+)\b(?!\s*mm)")


def _render(text: Text, world: World) -> Reading | None:
    """A render always asks, twice: once to prepare it, once to start it."""
    low = text.low
    if re.search(r"\b(?:cancel|stop|kill|abort) (?:the |this |my |that )?(?:render|rendering)\b", low) and not is_question(low):
        return None if _NOT.search(re.sub(r"\bstop\b", "", low)) or _LATER.search(low) else Reading(ACT, "render_cancel")
    if re.search(r"\b(?:render|rendering)\b", low) and re.search(
            r"\bhow (?:far|long|is|are)\b|\bhow's\b|\b(?:progress|status|percent|eta)\b|\b(?:is|has)\b.*\b(?:done|finished|running)\b", low) and \
            not re.search(r"\bwould|\bwill\b|\bsettings\b|\btake\b", low):
        return Reading(ACT, "render_status")
    if not _RENDER.search(low) or is_question(low) or _LATER.search(low) or _DONE.search(low) or _OPINION.search(low) or "instead" in low:
        return None
    if _NOT.search(low) or _RENDERERS.search(low) or _EDITS.search(low):
        return None
    asks = re.match(r"\W*(?:(?:hey|ok|okay|please|pls|now|and|so|let's|lets|go ahead and|can you|could you|can we|just|quick|i want to|"
                    r"i'd like to|i need to|do|give me|start|kick off|launch|run|fire off|make|a|an|the|quick|test|draft|preview|final)[ ,]+)*render\b", low)
    if not asks:
        return None
    values: dict[str, Any] = {}
    size = words.size(text)
    if size:
        values["resolution"] = size
    samples = text.take(r"\b(\d+) samples\b|\bsamples (?:at |of |to )?(\d+)\b")
    if samples:
        values["samples"] = int(samples.group(1) or samples.group(2))
    span = _FRAMES.search(text.low)
    if span:
        text.mark(*span.span())
        first, last = span.group(1) or span.group(3), span.group(2) or span.group(4)
        values["frames"] = first if last is None else "%s-%s" % (first, last)
    text.take_all(r"\b(?:render|current|frames?|karma|xpu|cpu|shot|scene|stage|this|start|kick|run|quick|test|draft|preview|final|cam|camera|from|through)\b")
    left = text.left()
    return None if len(left) > _MOST_LEFT else Reading(ASK, "render", values, left=left)


# -- the actions that change the scene -------------------------------------------------

_NOT_SUBJECTS = re.compile(r"Camera|Light|Material|Shader|NodeGraph|Render|Settings|Scope$")
_COLOR_WORDS = "|".join(words.COLORS)
_CUES: tuple[tuple[str, str], ...] = (
    ("scatter_copies", r"\b(?:scatter|distribut|sprinkl|strew|litter|populat|instanc)\w*\b|\bspread\b|\bcopies of\b|"
                       r"\b(?:fill|cover|dress|pepper)\b.*\bwith\b|\b(?:everywhere|all over)\b"),
    ("karma_settings", r"\bkarma\b|\brender(?:er)? ?(?:settings?|setup)\b|\b(?:xpu|cpu)\b"),
    ("material", r"\b(?:materials?|shaders?|mtlx|materialx|metal(?:lic|ness)?|rough(?:ness)?|plastic|rubber|matte|glossy|chrome|"
                 r"colou?r|paint)\b|\b(?:%s)\b" % _COLOR_WORDS),
    ("light_rig", r"\blights\b|\blighting\b|\b(?:un)?lit\b|\blight(?:ing)? ?(?:rig|setup)\b|\b(?:three|3)[- ]?(?:point|pt|light)\b|"
                  r"\b(?:key|fill|dome)\b(?=.*\b(?:key|fill|dome|rim)\b)|\brim\b.*\b(?:key|fill|dome)\b|"
                  r"\blight (?:the|this|up|my|it)\b|\blight (?=/)|\blight\b.*\brig\b"),
    ("camera", r"\bcam(?:era)?s?\b|\b(?<!/)cam_\w+|\bshot\b|\bmm\b|\d\s?mm\b|\blens\b"),
)


def _parts(text: Text) -> tuple[str, str]:
    """``(asked, told)``: the sentences that ask for something, and the ones that only tell.

    Both keep their place in the line, with blanks around them. Questions are in neither.
    """
    asked, told = [" "] * len(text.low), [" "] * len(text.low)
    for start, end in _sentences(text.low):
        part = text.low[start:end]
        if is_question(part):
            text.mark(start, end)
            continue
        plain = _LACKS.sub(" ", part)
        tells = bool(re.match(r"\W*(?:(?:maybe|probably|then|and|but|so) )?(?:i|we|they|he|she)(?:'ll| will)\b(?! (?:take|need|have)\b)", part)) or (_STATES.search(plain) and "->" not in plain and plain == part
                 and not _WANTS.search(_NOUNS.sub(" ", plain)) and not _POLITE.search(plain))
        (told if tells else asked)[start:end] = part
    return "".join(asked), "".join(told)


def _guard(low: str, action: str) -> str:
    """Why this line must not start a change, or ""."""
    plain = _LACKS.sub(" ", low)
    if action == "light_rig":
        plain = re.sub(r"\b(?:no|not|without|minus|skip|except|leave|don't need|drop|lose|kill)\b(?: (?:the|a|any|out|need for|on|add|for))*\s+rim\b(?: lights?)?|"
                       r"\brim(?: light)? (?:off|not needed|no)\b", " ", plain)
    if action == "material":
        plain = re.sub(r"\b(?:no|not|non|isn't|zero|without)[- ](?:a |any )?(?:metal\w*|shiny|gloss\w*|textures?|maps?)\b", " ", plain)
        plain = re.sub(r"\blook\b", " ", plain)
    if action == "sop_import":
        plain = re.sub(r"\bmissing\b", " ", plain)
    if action == "scatter_copies":
        plain = re.sub(r"\b(?:align|match|follow)\w*\b(?=.*\b(?:surface|slope|ground|normal)s?\b)|\bmore\b|"
                       r"\b(?:not|don't|no) (?:lean\w*|tilt\w*|upright|follow\w*)", " ", plain)
    if action == "light_rig":
        plain = re.sub(r"\bfirst\b|\bafter\b(?=\s*(?:[.,;]|$))|\b(?:looks?|is|feels?) (?:too |so |really |pretty )?(?:dead|dark|flat|unlit|black)\b|"
                       r"\bdim\b(?! (?:it|this|that|the|my|our|a|down|key|fill|rim|dome)\b)", " ", plain)
    if action == "camera":
        plain = re.sub(r"\b(?:one|a) more\b|\b(?:wider|tighter|closer|longer|lower|higher) (?:cam|camera|shot|one|angle|lens)\b", " ", plain)
    for name, pattern in (("not now", _LATER), ("already done", _DONE), ("an edit", _EDITS), ("another renderer", _RENDERERS),
                          ("an opinion", _OPINION), ("a render", _RENDER_NOW), ("a no", _NOT), ("code", _CODE)):
        hit = pattern.search(plain)
        if hit:
            return "%s: %s" % (name, hit.group().strip())
    return ""


def _subjects(world: World):
    return tuple(k for k in world.things if k.kind == PRIM and not _NOT_SUBJECTS.search(k.type or ""))


def _aim(text: Text, things) -> tuple[tuple[str, ...], str]:
    """Every prim the line names, and one it points at that is not there."""
    hits = words.mentions(text, things)
    for start, end, _ in hits:
        text.mark(start, end)
    have = {k.path.lower() for k in things}
    for path in re.finditer(r"(?<![\w/.])/(?!obj/|stage\b)[a-z_]\w*(?:/\w+)*", text.low):
        if path.group() not in have and text.free(*path.span()):
            text.mark(*path.span())
            return (), text.said[path.start():path.end()]       # never swapped for a likely one
    # What the request itself names beats a remark, and a typed path beats a word.
    for better in ([h for h in hits if text.asked[h[0]:h[1]].strip()], [h for h in hits if text.said[h[0]] == "/"]):
        hits = tuple(better) or hits
    lost = text.search(r"\b(?:on|onto|for|at|of|over|around|to|see|light)\s+(?:the|this|my|that)\s+([a-z][a-z0-9_]*)\b")
    word = lost.group(1) if lost else ""
    if word in words.FILLER or word in ("shot", "stage", "scene", "whole", "camera", "render", "surface", "background", "selected"):
        word = ""
    return tuple(dict.fromkeys(p for _, _, p in hits)), word


def _whole_scene(text: Text) -> bool:
    return bool(text.take(r"\b(?:for |on |of |in |over )?(?:the |this )?(?:whole|entire|full) (?:stage|scene|set|room|thing)\b|\beverything\b"))


def _light_rig(text, world):
    no_rim = text.take(r"\b(?:no|not|without|minus|skip|except|leave|don't need|drop|lose|kill|but)\b"
                       r"(?: (?:the|a|any|out|need for|on|add|for|no|not))*\s+rim\b(?: lights?)?|\brim(?: light)? (?:off|not needed|no)\b") \
        if not re.search(r"\bbut (?:a|the|with a)? ?rim\b", text.low) else None
    rim = None if no_rim else text.take_all(r"\brim\b(?: lights?)?|\b(?:three|3)[- ]?(?:point|pt|light)s?\b")
    paths, lost = _aim(text, _subjects(world))
    everything = _whole_scene(text)
    values = {"rim": False} if no_rim else {"rim": True} if rim else {}
    text.take_all(r"\b(?:key|fill|dome|rig|lights?|lighting|lit|light(?:s|ing)? ?setup|kit|basic|classic|dead|dark|flat|unlit|"
                  r"background|off|included|including|shape|behind|product|shot|base|start|viewport|from|separate|separation|props?|studio|usual|regular|default|models?|after|soft|solaris|stage|scene)\b")
    if len(paths) == 1 and not everything:
        values["subject"] = paths[0]
    if len(paths) > 1:
        return values, "subject", paths
    if lost and not paths:
        return values, "subject", ()
    return values, None, ()


def _camera(text, world):
    values = {}
    mm = words.focal(text)
    if mm is None:                                      # "pop a 65 on the lamp"
        bare = text.take(r"\b(?:a|an|at) (\d{2,3})\b(?! (?:frames?|fps|degrees?|\w*s)\b)")
        mm = float(bare.group(1)) if bare else None
    if mm is not None:
        values["focal_length"] = mm
    have = [k.path.rsplit("/", 1)[-1] for k in world.things]
    name = words.new_name(text) or words.loose_name(text, have)
    paths, lost = _aim(text, _subjects(world))
    _whole_scene(text)
    if name:
        values["name"] = name
    text.take_all(r"\b(?:cam|camera|shot|lens|angle|close|closeup|close-up|hero|see|seeing|frame|framing|framed|prime|solaris|stage|scene|extra|second|"
                  r"pointed|pointing|aimed|props?)\b")
    if len(paths) == 1:
        values["look_at"] = paths[0]
    if len(paths) > 1:
        return values, "look_at", paths
    if lost and not paths:
        return values, "look_at", ()
    return values, None, ()


def _named_camera(text, world):
    cameras = tuple(k for k in world.things if k.kind == PRIM and k.path in world.cameras)
    hits = words.mentions(text, cameras)
    for start, end, _ in hits:
        text.mark(start, end)
    if hits:
        return tuple(dict.fromkeys(p for _, _, p in hits))
    said = {w for w in re.findall(r"[a-z0-9]+", text.rest) if w not in ("cam", "camera", "the", "a")}
    near = []
    for path in world.cameras:
        parts = set(re.split(r"[_\W]+", path.rsplit("/", 1)[-1].lower())) - {"cam", "camera", ""}
        if parts and parts <= said:
            near.append(path)
    if near:
        for path in near:
            for part in re.split(r"[_\W]+", path.rsplit("/", 1)[-1].lower()):
                text.take(r"\b%s\b" % re.escape(part))
    return tuple(near)


def _karma(text, world):
    values = {}
    res = words.size(text)
    eng = words.engine(text)
    if res:
        values["resolution"] = res
    if eng:
        values["engine"] = eng
    picked = _named_camera(text, world)
    said = text.search(r"\b(?:through|thru|via|from|use|using|look|cam(?:era)?|with) (?:the |my )?(cam_\w+)")
    text.take_all(r"\b(?:karma|rend(?:er|ers|ering|erer)|settings?|setup|config\w*|cam|camera|res|resolution|size|engine|through|thru|via|using|"
                  r"node|stage|scene|solaris|output|lops?|square)\b")
    if len(picked) == 1:
        values["camera"] = picked[0]
    elif said or len(picked) > 1 or len(world.cameras) > 1:
        return values, "camera", picked or world.cameras
    return values, None, ()


def _material(text, world):
    values = {}
    for slot, stem in (("roughness", "rough"), ("metalness", "metal")):
        amount = words.share(text, stem)
        if amount is not None:
            values[slot] = amount
    if "metalness" not in values:
        if text.take(r"\b(?:no|not|non|zero|isn't)[- ](?:a |any )?metal\w*\b"):
            values["metalness"] = 0.0
        elif text.take(r"\b(?:fully |full |all )?metal(?:lic)?\b(?! ?(?:library|x))"):
            values["metalness"] = 1.0
        elif re.search(r"\b(?:gold|silver|copper|steel|chrome|brass|bronze|iron|titanium|alumini?um)\b", text.low) and not re.search(
                r"\b(?:plastic|rubber|paint\w*|clay|ceramic|matte|wood\w*|colou?r(?:ed)?)\b", text.low):
            values["metalness"] = 1.0           # a metal by name
    triple = words.rgb(text)
    name = words.new_name(text) or words.loose_name(text, [k.path.rsplit("/", 1)[-1] for k in world.things])
    if name:
        values["name"] = name
    paths, lost = _aim(text, _subjects(world))
    shade = words.color(text)
    if triple:
        values["base_color"] = triple
    elif shade:
        values["base_color"] = shade
    text.take_all(r"\b(?:materials?|shaders?|mtlx|materialx|colou?r(?:ed)?|paint(?:ed)?|base|linear|rgb|roughness|fairly|look|bare|naked|finish|surface|"
                  r"read|reads|props?|stage|scene|solaris|solid|flat|only)\b|->|=")
    if triple or "roughness" in values:
        text.take_all(r"\b(?:plastic|rubber|copper|gold|silver|steel|matte|glossy|satin|chrome|brass|bronze|paint|clay|rough)\b")
    if shade:
        text.take_all(r"\bplastic\b")
    if len(paths) == 1:
        values["target"] = paths[0]
        return values, None, ()
    return values, "target", paths


def _sop_import(text, world):
    values = {}
    nodes = tuple(k for k in world.things if k.kind == NODE and k.path.startswith("/obj/"))
    found = text.take(r"(?<![\w/])/obj/[\w./-]*\w")
    if found:
        values["source"] = text.said[found.start():found.end()]
    spot = text.take(r"(?<![\w/])/(?!obj/)[a-z_][\w]*(?:/[\w]+)*")
    if spot:
        values["prim_path"] = text.said[spot.start():spot.end()]
    text.take_all(r"\b(?:stage|lops?|solaris|usd|import\w*|bring\w*|push\w*|send|take|through|come|source|modell?ing|plane|in|sops?|geo|geometry|models?|under|next|node|too|network|selected|selection|picked|"
                  r"prim|path|scene|obj)\b|->")
    if "source" in values:
        # "the crate, /obj/crate_geo/OUT": the word names the same thing.
        steps = set(re.split(r"[/_\d]+", (values["source"] + "/" + values.get("prim_path", "")).lower()))
        for word in re.findall(r"[a-z]+", text.rest):
            if word in steps:
                text.take(r"\b%s\b" % word)
        return values, None, ()
    out_said = re.search(r"\bout\b", text.low)
    hits = words.mentions(text, nodes)
    if hits:
        for a, b, _ in hits:
            text.mark(a, b)
        paths = tuple(dict.fromkeys(p for _, _, p in hits))
        if len(paths) == 1 and out_said and any(n.path == paths[0] + "/OUT" for n in nodes):
            paths = (paths[0] + "/OUT",)
            for word in re.split(r"[/_\d]+", paths[0].lower()):
                if len(word) > 2:
                    text.take_all(r"\b%s\b" % word)
        if len(paths) == 1:
            out = paths[0] + "/OUT"                     # the network by name means what it puts out
            return dict(values, source=out if any(n.path == out for n in nodes) else paths[0]), None, ()
        return values, "source", paths
    picked = tuple(p for p in world.selection if p.startswith("/obj"))
    if picked and re.search(r"\b(?:this|these|it|that|selected|selection|picked|current)\b", text.low):
        if len(picked) == 1:
            for word in re.split(r"[/_\d]+", picked[0].lower()):
                if len(word) > 2:
                    text.take(r"\b%s\b" % word)
            pointed = re.search(r"\b(?:this|these|selected|selection|picked|current)\b", text.low)
            return dict(values, source=picked[0]), None if pointed else "", ()      # "it" may be something else
        return values, "source", picked
    # "the crate" for /obj/crate_geo: offered, never assumed.
    near = []
    for word in re.findall(r"[a-z][a-z0-9]+", text.rest):
        if word in words.FILLER:
            continue
        for k in nodes:
            top = k.path.split("/")[2].lower()
            if k.path.count("/") == 2 and word in re.split(r"[_\d]+", top):
                out = k.path + "/OUT"
                near.append(out if any(n.path == out for n in nodes) else k.path)
                text.take(r"\b%s\b" % word)
    near = tuple(dict.fromkeys(near))
    if len(near) == 1:
        return dict(values, source=near[0]), "", ()
    return values, "source", near


def _scatter(text, world):
    values = {}
    lean = text.take(r"\b(?:lean\w*|tilt\w*|align\w*|follow\w*|conform\w*|hug\w*|match(?:es|ing|ed)?)\b(?: (?:with|to|along))?(?: the)?(?: (?:surface|slopes?|ground|normals?|terrain|mesh))?")
    stand = text.take(r"\b(?:upright|(?:standing |stand |straight )+up(?:right)?|vertical(?:ly)?|standing(?: straight)?|stand straight)\b")
    denied = lean and re.search(r"\b(?:not|don't|no|without)\s*$", text.low[:lean.start()])
    if stand or denied:
        values["upright"] = True
    elif lean:
        values["upright"] = False
    subjects = _subjects(world)
    hits = words.mentions(text, subjects)
    surface, guessed = None, False
    for bare in re.finditer(r"\b(floor|ground|table|terrain|plane|wall|desk|grid)\b", text.low):
        if not any(a <= bare.start() < b for a, b, _ in hits):
            match = names.find(bare.group(), subjects)
            if match.status == names.ONE:
                hits = tuple(sorted((*hits, (*bare.span(), match.path))))
    if len(hits) == 2 and hits[0][2] != hits[1][2]:
        verb = re.search(r"\b(?:fill|cover|populate|litter|dress|pepper)\s+(?:it|this|that)\s+(?:up )?with\b", text.low[hits[0][1]:hits[1][0]])
        surface = hits[0][2] if verb else None         # "the ground is empty, fill it with crates"
        if not verb and not re.search(r"\b(?:on|onto|over|across|around|with|of)\b", text.low):
            flat = [p for _, _, p in hits if re.search(r"(?:floor|ground|table|terrain|grid|plane|wall|desk)\w*$", p.lower())]
            surface, guessed = (flat[0], True) if len(flat) == 1 else (None, False)
    for start, end, path in hits:
        before = text.low[:start]
        if re.search(r"\b(?:on|onto|over|across|atop|on top of|covering|along|around)\s+(?:(?:the|this|that|my|whole|entire)\s+)*$", before) or \
                re.search(r"\b(?:fill|cover|populate|litter|dress|pepper|strew|sprinkle)\s+(?:(?:the|this|that|my|whole|entire)\s+)*$", before) \
                and re.search(r"\bwith\b", text.low[end:]):
            surface = surface or path
    for start, end, _ in hits:
        text.mark(start, end)
    others = tuple(dict.fromkeys(p for _, _, p in hits if p != surface))
    number = words.count(text)
    if number is not None:
        values["count"] = number
    text.take_all(r"\b(?:scatter\w*|distribut\w*|sprinkl\w*|spread|strew\w*|litter\w*|populat\w*|instanc\w*|copies|copy|fill|cover|dress|pepper|everywhere|"
                  r"random(?:ly)?|surface|em|dot|keep|throw|of|more|bunch|stage|scene|solaris|around)\b")
    if surface:
        values["surface"] = surface
    if len(others) == 1:
        values["object"] = others[0]
    if len(others) > 1:
        return values, "object", others
    if not others:
        return values, "object", ()
    if surface and guessed:
        return values, "", ()
    return values, None if surface else "surface", ()


_FILL = {"light_rig": _light_rig, "camera": _camera, "karma_settings": _karma, "material": _material,
         "sop_import": _sop_import, "scatter_copies": _scatter}
_TO_STAGE = re.compile(r"\b(?:stage|lops?|solaris|usd)\b")
_NEW = re.compile(r"\b(?:new|another|second|extra|additional|more|fresh|own)\b")


def _repair(text: Text, world: World) -> Reading | None:
    if not world.faults or not re.search(r"\b(?:fix|repair|correct|sort|heal|mend|resolve|patch)\b|\b(?:put|set) (?:it|that|this|them|\w+) (?:right|straight)\b", text.low):
        return None
    if is_question(text.low) or _LATER.search(text.low) or _DONE.search(text.low) or _NOT.search(text.low):
        return None
    nodes = tuple(k for k in world.things if k.path in world.faults)
    hits = tuple(dict.fromkeys(p for _, _, p in words.mentions(text, nodes)))
    if not hits and re.search(r"\b(?:shader|material|texture|color space|colou?rspace|map|normal|roughness)\b", text.low):
        hits = tuple(world.faults)
    if len(hits) == 1:
        return Reading(ACT, "repair_shader", {"node": hits[0]})
    return Reading(ASK, "repair_shader", {}, asks="node", options=hits) if hits else None


def _from_sops(low: str, text: Text, world: World) -> bool:
    """Geometry from SOPs, and the stage as where it goes."""
    if re.search(r"\b(?:scatter\w*|karma|materials?|shader|cam(?:era)?|lights?|lighting|dome|copies)\b", low):
        return False
    path = re.search(r"(?<![\w/])/obj/\w", low)
    if path and re.fullmatch(r"[\s,]*(?:/\S+|->|from|to|at|as|into?)(?:[\s,]+(?:/\S+|->|from|to|at|as|into?))*[\s.]*", low):
        return True
    if not (_TO_STAGE.search(low) or (path and re.search(r"\bimport\b", low))):
        return False
    if path or re.search(r"\b(?:bring|import|pull|load|get|push|send)\b", low):
        return True
    picked = [p for p in world.selection if p.startswith("/obj/")]
    if picked and re.search(r"\b(?:selected|selection|picked|this one|this geo\w*|this sop|sop)\b", low):
        return True
    return bool(words.mentions(Text(low), tuple(
        k for k in world.things if k.kind == NODE and k.path.startswith("/obj/"))))


def _spread_over(low: str, world: World) -> bool:
    """"25 lamps on the table": a number of one thing, over another."""
    if re.search(r"\bcam(?:era)?\b|\bcam_|\bmm\b|\dmm\b|\bkarma\b", low):
        return False
    hits = words.mentions(Text(low), _subjects(world))
    for (a, b, first), (c, d, second) in zip(hits, hits[1:]):
        if first != second and re.search(r"\b(?:on|onto|over|across|around|all over)\b[\sa-z]*$", low[b:c]):
            if re.search(r"(?<![\w./])\d{1,6} (?:\w+ )?$|\b(?:dozen|hundred|thousand|crowd of|army of|bunch of|loads of|lots of)\s*$", low[:a]):
                return True
    return False


def _which(low: str, told: str, text: Text, world: World) -> str | None:
    """The one setup this asks for. Two jobs in a line are left to the model."""
    if _from_sops(low, text, world) or _from_sops(low + " " + told, text, world):
        return "sop_import"
    if _spread_over(low, world):
        return "scatter_copies"
    found = [name for name, cue in _CUES if re.search(cue, low)]
    if not found:
        # "There's no camera yet. Set me one up": the remark says what is missing.
        lacks = " ".join(m.group() for m in _LACKS.finditer(text.low))
        found = [name for name, cue in _CUES if re.search(cue, lacks + " " + told)]
    if not found:
        return None
    first = found[0]
    others = set(found[1:])
    if first == "material" and "light_rig" in others and not re.search(
            r"\b(?:materials?|shaders?|paint|plastic|metal\w*|rough\w*)\b", low):
        return "light_rig" if others == {"light_rig"} else None       # "it's all black, light it"
    if first == "scatter_copies":
        others -= {"camera"} if not re.search(r"\bcam(?:era)?\b", low) else set()
        others -= {"light_rig"} if not re.search(r"\blights\b|\blighting\b", low) else set()
    if first == "karma_settings":
        others -= {"camera"}
    if first == "material" and not re.search(r"\b(?:lights|lighting|rig)\b", low):
        others -= {"light_rig"}
    if first == "light_rig" and re.search(r"\bshot\b", low) and not re.search(r"\bcam|\dmm|\d mm", low):
        others -= {"camera"}
    return None if others else first


_WRONG_FOR = {
    "light_rig": r"\b(?:soft ?box|spot ?lights?|area lights?|sun|sky|hdri?s?|ibl|portal|neon|practical|volumetric|god ?rays|gobo|mesh light|"
                 r"(?<!3 )(?<!three )(?<!3-)(?<!three-)point light|distant|exposure|intensity|color|temperature|shadows?|one light|single light|link\w*)\b",
    "camera": r"\b(?:path|jitter\w*|obj(?:ect)? level|in obj|cameras|cams|dolly|animated?|orbit\w*|handheld|frames? \d|crane|zoom|rack|turntable|stereo|\d+ ?fps|aperture|f/?\d|"
              r"viewport|follow|track\w*|projection)\b",
    "karma_settings": r"\b(?:samples?|noise|denois\w*|aovs?|passes|motion blur|dof|bounces|fireflies)\b",
    "material": r"\b(?:textures?|maps?|uvs?|glass|hdri?|displace\w*|bump|normal|transparent|emissi\w*|glow\w*|subsurface|sss|skin|velvet|"
                r"fabric|wood|marble|kicker|behind|next to|beside|in front|above|below|clear ?coat|variants?|lights?|every|all|each|both|per)\b"
                r"|\b(?:add|put|drop|append|insert) (?:a|an|another) (?!material |shader |materialx )\w+ node\b",
    "sop_import": r"\b(?:sdf|vdb|fbx|abc|alembic|file|download|asset|library|reference|sublayer|megascans?|copies|each|every|all)\b",
    "scatter_copies": r"\b(?:physics|simulat\w*|to points|in here|points?|density|grow\w*|hair|grass blades|animated?|per)\b",
}


#: "set the camera's focal length to 85" changes a camera, it doesn't build one.
_THEIR_CAMERA = re.compile(r"\b(?:the|my|our|this|that|its) (?:\w+ ){0,3}(?:cam|camera|lens|focal length)\b"
                           r"|\b(?:set|make|change|put) (?:cam|camera)\b|\b(?:cam|camera) (?:focal length|lens)\b")
#: The verb has to reach the lights: "dim moody lighting" and "lay the lights out" ask for some.
_LIGHTS_OFF = re.compile(
    r"\b(?:turn|switch|shut|kill|dim|disable|mute|hide) (?:(?:off|out|down|the|all|both|every|each|of|my|our|your|these|those|key|fill|rim|dome|area|and) )+"
    r"(?:lights?|lighting)\b|\b(?:kill|dim|disable|mute|hide) lights\b|"
    r"^(?!.*\b(?:put|lay|set|place|throw|drop|get|want|need)\b).*\b(?:lights?|lighting) (?:off|out|down)\b")
_NO_RIM = re.compile(r"\b(?:kill|lose|drop|skip|disable|hide|turn off|switch off) (?:the |any )?rim(?: lights?)?\b")
#: "great camera", "the lights": a remark, or half a thought. Nothing is asked for.
_JUST_SAYS = re.compile(
    r"\W*(?:(?:oh|wow|ok|okay|hm+|ah)\W+)?(?:(?:what an?|such an?|the|this|that|these|those|my|your)\s+(?:\w+\s+)?|"
    r"(?:(?:really|very|so|pretty)\s+)?(?:great|nice|cool|lovely|good|awesome|beautiful|amazing|perfect|sweet|ugly|bad|horrible)\s+)"
    r"(?:lights?|lighting|light rig|cam|camera|materials?|shader)\W*")
#: "i'd add a light rig" weighs an idea; "i'd like one" asks.
_WOULD = re.compile(r"\W*(?:(?:maybe|perhaps|or|well|so) )*(?:(?:i|we|you)(?:'d| would| could| might)|one could)\b"
                    r"(?! (?:like|love|want|need|appreciate|be (?:glad|happy|grateful)|you|we|i)\b)(?!\W*(?:rather|really) (?:like|want|have))")
_A_CAMERA = re.compile(r"\b(?:a|an|another|new|second|third|one more|extra)\b(?: [\w-]+){0,3} (?:cam|camera|shot)\b")


def _change(text: Text, world: World) -> Reading:
    request, told = _parts(text)
    if not request.strip():
        return _pass("nothing was asked for")
    if _LATER.search(_LACKS.sub(" ", told)) or _RENDERERS.search(told):
        return _pass("it is about later, or about another program")
    action = _which(request, told, text, world)
    if not action:
        return _pass("no single setup fits")
    if _JUST_SAYS.fullmatch(text.low) or _WOULD.match(request):
        return _pass("it remarks on it, or weighs an idea")
    if action == "light_rig" and (_LIGHTS_OFF.search(_NO_RIM.sub(" ", request)) or
                                  not re.search(r"\bl(?:ights?|it|ighting)\b", _NO_RIM.sub(" ", request)) and _NO_RIM.search(request)):
        return _pass("it turns lights off or down")
    why = _guard(request, action)
    if why:
        return _pass(why)
    wrong = re.search(_WRONG_FOR[action], request)
    if wrong:
        return _pass("the setup does not cover: %s" % wrong.group())
    aimed = _TO_STAGE.search(request) or re.search(r"(?<![\w/.])/(?!obj/)[a-z_]\w*/\w", request)
    if not world.on_stage and re.search(r"\bin here\b", _LACKS.sub(" ", request)):
        return _pass("not on the stage")
    if action == "scatter_copies" and not world.on_stage and not aimed:
        return _pass("not on the stage")
    if not world.on_stage and world.network.startswith("/obj/") and action != "sop_import" and not aimed:
        # Inside a SOP or COP network, "a grid with red points" is about that network.
        if action != "karma_settings":
            return _pass("not on the stage")
    if action == "karma_settings" and world.render_settings and not _NEW.search(request):
        return _pass("the stage has render settings, so this may be an edit")
    text.asked = request
    text.take_all(_LACKS.pattern)
    values, asks, options = _FILL[action](text, world)
    if action == "material":
        if len(values) == 0 or set(values) <= {"target"} and not re.search(r"\b(?:material|shader)\b", request):
            return _pass("nothing says what the material is")
        if values.get("target") in world.bound and not re.search(r"\b(?:new|another|second|different|own)\b", request):
            return _pass("it has a material, so this may be an edit")
    if action == "camera":
        if not values and not re.search(r"\bcam(?:era)?\b", request):
            return _pass("no camera was named")
        if re.search(r"\bcam(?:era)?\b|\bcam_", text.low) is None and not {"focal_length", "look_at"} <= set(values):
            return _pass("no camera was named")
        if world.cameras and _THEIR_CAMERA.search(request) and not _A_CAMERA.search(request):
            return _pass("it is about the camera the stage has")
        used = [p for p in world.cameras if re.search(r"\b%s\b" % re.escape(p.rsplit("/", 1)[-1].lower()), request)]
        if used:
            return _pass("it names a camera the stage has")
    made = {p.rsplit("/", 1)[-1].lower() for p in (*world.lights, *world.bound.values())}
    if any(re.search(r"\b%s\b" % re.escape(name), request) for name in made):
        return _pass("it names a light or material the stage has")
    for start, end in _sentences(text.low):          # what was only told is not an order
        if told[start:end].strip():
            text.mark(start, end)
    left = text.left() + ((text.odd,) if text.odd else ())
    if len(left) > _MOST_LEFT:
        return _pass("too much of it was not understood: " + " ".join(left))
    if action == "scatter_copies" and values.get("object") == values.get("surface") and "object" in values:
        values.pop("object")
        asks = "object"
    pointed = {"light_rig": "subject", "camera": "look_at"}.get(action)
    if pointed and not asks and pointed not in values and _POINTS.search(request):
        return Reading(ASK, action, values, pointed, (), left, "it points at something")
    if asks:
        if left and not values:
            return _pass("nothing in the scene fits")
        return Reading(ASK, action, values, asks, tuple(options), left, "a value is missing")
    if asks == "" or left:
        return Reading(ASK, action, values, None, (), left, "something was not understood")
    beside = action == "scatter_copies" and re.search(r"\b(?:around|round) (?:(?:the|this|that|my) )?(\w+)", request)
    if beside and "surface" in values and not re.search(r"(?:floor|ground|terrain|grid|field|set|room|stage)$", values["surface"].lower()) and \
            values["surface"].lower().endswith(beside.group(1)):
        values.pop("surface")                       # around a table is on the floor, not on the table
        return Reading(ASK, action, values, "surface", (), (), "around it, or on it?")
    if action == "sop_import":
        if values.get("prim_path") in {k.path for k in world.things if k.kind == PRIM}:
            return Reading(ASK, action, values, None, (), (), "something is already at %s" % values["prim_path"])
    if action == "light_rig" and world.lights:
        return Reading(ASK, action, values, None, (), (), "the stage has lights")
    if not world.read:
        return Reading(ASK, action, values, None, (), (), "the stage was not read")
    return Reading(ACT, action, values)


#: What a page or a button is called, and what a scene can hold by the same name.
_SAME_NAME = {"text_larger": r"text|font|title|logo|letter", "text_default": r"text|font|title|logo|letter", "clear_bubbles": r"bubble",
              "flow": r"tree", "wires_smooth": r"wire|cable|noodle", "wires_straight": r"wire|cable|noodle"}
_OF_THE_PANEL = re.compile(r"\b(?:panel|chat|synapse|your|network|nodes?|graph|editor)\b")


def _in_the_scene(action: str, line: str, world: World) -> bool:
    """"Make the text bigger" is about the panel, unless the scene has a text. Then it is the model's."""
    name, low = _SAME_NAME.get(action), words.norm(line).lower()
    if not name or not re.search(r"\b(?:%s)" % name, low) or _OF_THE_PANEL.search(low):
        return False
    return any(re.search(name, ("%s %s" % (k.path.rpartition("/")[2], k.type)).lower()) for k in world.things)


def _read(line: str, world: World) -> Reading:
    if len(line or "") > _LONGEST or "\n" in (line or "").strip() or not (line or "").strip():
        return _pass("not one short request")
    file = scene_file.read(line)
    if file:
        action, values = file
        return Reading(ASK if ACTIONS[action].risk_of(values) == CONSENT else ACT, action, values,
                       "name" if values["how"] == "as" and not values.get("name") else None)
    kept = saved.read(line, world)
    if kept:
        action, values, asks, options = kept
        return Reading(ACT if ACTIONS[action].risk == LOOK else ASK, action, values, asks, options)
    kept = records.read(line, world)
    if kept:
        action, values, asks, options = kept
        return Reading(ASK if ACTIONS[action].risk == CONSENT else ACT, action, values, asks, options)
    nodes = subnet.read(line, world) if world.read else None
    if nodes is not None:
        return Reading(ACT, "subnet", nodes)
    which = simulation.read(line)
    if which:
        return Reading(ACT, "sim_setup", {"which": which})
    fur = groom.read(line)
    if fur:
        return Reading(ACT, fur)
    model = modeling.read(line)
    if model:
        return Reading(ACT, *model)
    if (world.running or world.cache_news) and _HOW_IS_IT.fullmatch(commands.plain(line)):
        return Reading(ACT, "cache_status")
    sight = seen.read(line)
    if sight:
        action, values = sight
        return Reading(ASK if ACTIONS[action].risk_of(values) == CONSENT else ACT, action, values)
    text = Text(line)
    if _QUOTE.search(text.said):
        return _pass("it quotes someone")
    command = commands.match(line)
    if command and not _in_the_scene(command.id, line, world):
        return Reading(ASK if command.risk == CONSENT else ACT, command.id)
    model = _pick_model(Text(line), world)
    if model:
        return model
    page = pages.read(line)
    if page and not _in_the_scene(page, line, world):
        return Reading(ACT, page)
    for step in (_repair, _consent, _render, _look):
        reading = step(Text(line), world)
        if reading:
            return reading
    reading = _change(text, world)
    if reading.action and not world.recipes:
        return _pass("the setups are switched off")
    return reading


_SETUPS = ("light_rig", "camera", "material", "sop_import", "scatter_copies", "karma_settings")


def _filled(first: Reading, line: str, world: World) -> Reading:
    """A question about a setup, with what the plainer wording adds. It never drops or changes a value."""
    plain = loose.plainer(line, world)
    again = _read(plain, world) if plain else first
    if again.action != first.action or len(again.values) <= len(first.values):
        return first
    if any(again.values.get(k) != v for k, v in first.values.items()):
        return first
    return Reading(ASK, again.action, again.values, again.asks, again.options, again.left, first.why or "it was put another way")


#: The scene, not the wording, is why these were left alone.
_STAYS = ("it quotes someone", "the setups are switched off", "not one short request", "it has a material", "the stage has render settings",
          "it names a ", "it turns lights", "it remarks on it", "another renderer", "code:")


#: "can you tell me why the lights are black" is about the lights. It isn't an order for some.
_TELL_ME = re.compile(r"\W*(?:(?:can|could|would|will) (?:you|we) )?(?:please )?(?:tell|explain|describe|say|remind)\b"
                      r"(?: (?:to )?(?:me|us))? (?:why|what|how|which|where|when|who|if|whether)\b")


#: An unread word the artist would miss if it were dropped. Shorthand ("krma", "uhd", "4 the") is not one.
_ASKS_FOR_MORE = re.compile(
    r"^(?!4$)-?(?:\d+(?:\.\d+)?[a-z]{0,3}(?<!st)(?<!nd)(?<!rd)(?<!th))$|^-\d|^\.\d|[a-z]/\d|\d[:/x-]|\d_|_|\s\S*\d|"
    r"^(?:(?!black$)(?:%s)|dark|pale|deep|warm|cool|soft|hard|bright|twice|half|double|slightly|very|shiny|glossy|"
    r"gold|silver|copper|brass|bronze|low|high|left|down)$" % "|".join(words.COLORS))


def _by_evidence(first: Reading, line: str, world: World) -> Reading:
    """What the line holds, when its wording was not understood or left something out."""
    if first.route == PASS and (first.why.startswith(_STAYS) or _TELL_ME.match(words.norm(line).lower())):
        return first
    if not any(k.path.lower().endswith("/set") for k in world.things):
        line = _ON_SET.sub(r"\1 stage", line)
    plain = evidence.order(line, world)
    again = _read(plain, world) if plain else first
    if again.action not in _SETUPS or again.asks and (first.action or not again.values):
        return first
    if first.action and (first.action != again.action or len(again.values) < len(first.values) or again.asks):
        return first
    if first.asks and again.values.get(first.asks) is None:
        return first                                    # it would drop "which one?" and build over everything
    left = again.left
    if first.why.startswith("the setup does not cover: "):
        left = (*left, first.why.partition(": ")[2])
    if first.action == again.action:                    # the rewrite drops words. A number or a look stays unused
        held = " ".join(str(v).lower() for k, v in again.values.items() if first.values.get(k) != v)
        left = (*left, *(w for w in first.left if _ASKS_FOR_MORE.search(w) and (not held or w.strip("./-") not in held)))
    return Reading(ASK, again.action, again.values, again.asks, again.options, tuple(dict.fromkeys(left)),
                   "it was put another way")


#: "light this", "a camera on that": it points at something, and no prim is selectable.
_POINTS = re.compile(r"\blight (?:this|that|these|those)\b(?! (?:whole|entire|stage|scene|set|room|shot|up)\b)|"
                     r"\b(?:on|at|see|of) (?:this|that|these|those|it)\b(?! (?:whole|entire|stage|scene|set|room|shot|one|time|point)\b)")


#: "no camera yet please" wants nothing at all.
_NONE_YET = re.compile(r"\W*(?:please )?(?:no|not a|not any) [\w ]{3,30}?(?: (?:yet|now|today|here|for now|please|pls|thanks))+\W*", re.I)


#: A label or a page answers a few questions. It must not swallow the rest: "what's wrong with
#: the selected node" is a question for the model, although "what is the selected node" is not.
_LABEL_WORDS = frozenset((
    "what whats wat wats what's which who is are was am does do did doing be the a an this that these those it its they them "
    "there here my i i've ive i'm me we you your u have has got get selected selection select highlighted highlight picked "
    "pick clicked click chosen current currently now right just on of in at under cursor mouse node nodes thing things thingy "
    "one ones object objects prim prims bit part parts sel guy sop lop light camera material shader network for called name "
    "named type kind sort identify label explain describe tell say remind show about and or so ok okay hey hi hm um please "
    "pls plz can could would will want to know no not idea clue sure don't dont dunno remember forgot forget exactly actually "
    "even again something quick quickly thanks synapse supposed mean means meant").split())
_NOT_THE_WHOLE_SCENE = re.compile(
    r"\b(?:scene|file|hip|project|stage|setup|here)\b,? (?:could|might|causing|making|using|slowing|to (?:cause|make|slow)|"
    r"(?:that|which)(?: \w+)? (?:uses?|causes?|makes?|slows?|takes?|breaks?|needs?|could|might|can|would|(?:is|are|'s) (?:too|not|so|slow\w*|causing|making|using|breaking)))\b|"
    r"\b(?:what|anything|something|whatever)\b (?:\w+ )?(?:causing|making|using|slowing)\b")
_NOT_THE_PATH = re.compile(r"\b(?:lens|focal|mm|aperture|f-?stop|exposure|resolution|sensor|focus|shutter|film ?back|expression|keyframes?|keys)\b")


#: How far a cache is: "check why the collider is missing from the sim" asks for more.
_CACHE_WORDS = frozenset((
    "cache caches caching cached cache's filecache filecaches sim sims simulation simulations file files disk write writing written writes wrote run runs running going "
    "goes done finished finish finishes finishing complete completed frame frames percent percentage progress status eta remaining left far long much many "
    "still yet ready through along stuck job node until till take taking overnight bake baking baked saved smoke fire water cloth pyro flip vellum rbd grains").split())


def _answers(action: str, line: str, world: World = World(read=False)) -> bool:
    """Whether what this action shows is all the line asks for."""
    low = words.norm(line).lower()
    said = set(re.findall(r"[a-z][a-z']*", re.sub(r"(?<=[a-z])'s\b", "", low)))
    if action == "identify_selected":
        return said <= _LABEL_WORDS or pages.read(line) == action
    if action == "cache_status" and not re.search(r"\b(?:stop|kill|cancel|abort|halt|quit|end|interrupt|plug|enough)\b", low):
        names = {part for path in world.caches for part in re.split(r"[/_\d]+|(?<=[a-z])(?=\d)", path.lower())} | {p.rpartition("/")[2].lower() for p in world.caches}
        return not pages.beyond(line, _CACHE_WORDS | names)
    if action == "scene_report" and _NOT_THE_WHOLE_SCENE.search(low) or action == "spatial_read" and _NOT_THE_PATH.search(low):
        return False
    return pages.read(line) == action or pages.only(action, line)


#: The answers that SYNAPSE reads from the scene by itself. Each answers one question and nothing beside it.
_SCENE_ANSWERS = frozenset(("dive_trace", "dive_why", "dive_reach", "dive_model", "dive_learn", "cache_check", "cache_status", "render_status", "spatial_read", "scene_report"))
#: Here a plain sentence can be the complaint that is meant: "the cloth slides off the table".
_ALSO_TOLD = frozenset(("identify_selected", "groom_check", "cloth_check", "cloth_explain", "smoke_check", "smoke_explain", "model_check"))


def read(line: str, world: World) -> Reading:
    """What one typed line asks for, when that is all of the line. A rig that is only wished for is offered."""
    got = _read_whole(line, world)
    if got.route == ASK and got.action == "light_rig" and got.why == "it was put another way" and rig_wish.told(line):
        return Reading(PASS, why="it tells of a rig, and asks for none")
    if got.route == PASS and got.why != "it asks for one light":
        plain = rig_wish.wished(line, world)
        rig = _found(plain, world) if plain else got
        if rig.action == "light_rig":
            return Reading(ASK, rig.action, rig.values, rig.asks, rig.options, rig.left, "it was put another way")
    return got


def _read_whole(line: str, world: World) -> Reading:
    got = _found(line, world)
    if got.route == PASS or commands.match(line):
        return got
    if got.action in _SCENE_ANSWERS and whole.states(line) and not (got.action == dive.WHY and no_change.tried(line)) or got.action in (*_ALSO_TOLD, *_BUILDS) and whole.holds(line):
        return _pass("it tells something, and asks nothing")
    if got.action in _BUILDS and whole.asks_how_it_is(line):
        return _pass("it asks how things are")
    there = there_already.says(line, got.action, got.values, world) if got.action in _SETUPS else ""
    if there:
        return _pass(there)
    unread = leftover.says(line, got.action, got.values, world, got.asks or "") if got.action in _SETUPS else ""
    if unread:
        return _pass("a setup would leave out: " + unread)
    if got.action == "spatial_read":                # the path and how near it comes are one picture, and _answers knows its words
        return _pass("it asks two things") if whole.asks_past_the_path(line) else got
    if (got.action in _SCENE_ANSWERS or got.action in _ALSO_TOLD or got.action == "cache_start") and whole.asks_twice(line) and (pages.read(line) != got.action or whole.COUNTS.search(line)):
        return _pass("it asks two things")
    return got


def _found(line: str, world: World) -> Reading:
    """What the line asks for, whole or in part. It never raises on odd text, and never runs anything.

    A line that says nothing plainly is read again in plainer words (``loose``), then by what
    it holds (``evidence``). What those find is always a question, never something to act on."""
    if _NONE_YET.fullmatch(line or ""):
        return _pass("a no: nothing is wanted yet")
    ours = shot.read(line or "")
    if ours:
        return Reading(ACT, ours.action, ours.values)
    light = one_light.read(line or "", world)
    if light:
        return Reading(ACT, "one_light", light)
    caches = cache_check.read(line or "", world)    # as it was typed only: plainer words could drop half of it
    if caches:
        return Reading(ACT, cache_check.ACTION, caches)
    first = _first_cache(Text(line or ""), world)
    if first is not None:
        return first
    deep = dive.read(line or "", world)
    if deep:
        return Reading(ASK if deep.asks else ACT, deep.action, deep.values, deep.asks, deep.options, deep.left)
    fabric = cloth.read(line or "", world)          # after dive, so a line it answers stays its own
    if fabric:
        return _sim(fabric, "cloth")
    blaze = fire.read(line or "", world)            # before smoke: a fire has smoke of its own
    if blaze:
        return _sim(blaze, "fire")
    plume = smoke.read(line or "", world)
    if plume:
        return _sim(plume, "smoke")
    wanted = untested.read(line or "") if world.local_model else ""
    if wanted:
        return Reading(ACT, "sim_untested", {"name": wanted})
    got = _reading(line, world)
    if got.action in _BUILDS and _only_looks(words.norm(line or "").lower()):
        return _pass("it asks to look, not to build")
    if got.action in _BUILDS and _TAKES_AWAY.match(words.norm(line or "").lower()):
        return _pass("it asks to take something away")
    if got.action in (None, "light_rig") and _wants_one_light(words.norm(line or "").lower()):
        return _pass("it asks for one light")
    if got.route != PASS and risk(got) != LOOK and not commands.match(line) and _two_jobs(line, world):
        return _pass("two jobs in one line")
    if got.route != PASS and not commands.match(line) and not _answers(got.action, line, world):
        return _pass("it asks for more than that shows")
    about = got.values.get("target") if got.action == "material" else None
    named = _nodes_named(line, world, str(about or "")) if got.action in _SETUPS else ()
    if got.action == "material" and (named or _A_NODE_SAID.search(line)):
        return _pass("it names a node, and a setup would leave that node as it is")
    if (got.action is None or got.action in _SETUPS) and _edits_a_parameter(_as_paths(words.norm(line), named).lower()):
        return _pass("it sets a parameter on a node it names")
    several = tuple(dict.fromkeys(re.findall(r"(?<![\w/])/obj/[\w./-]*\w", line or ""))) if got.action == "sop_import" else ()
    if len(several) > 1 and got.route == ASK:
        rest = {k: v for k, v in got.values.items() if k != "source"}
        return Reading(ASK, "sop_import", rest, "source", several, (), "one at a time")
    if got.route == ACT and got.action in _SETUPS and _only_mentions(words.norm(line).lower(), got):
        return Reading(ASK, got.action, got.values, None, (), (), "it was mentioned, not asked for")
    if got.action in _NEEDS_AN_ORDER and not commands.match(line) and _no_order(words.norm(line).lower()):
        return _pass("nobody asked for it")
    return got


_BUILDS = (*_SETUPS, "subnet", "sim_setup")
#: "Scrap the lights": an offer of new lights is the opposite. "Kill the lights and add a camera" also asks for work.
_TAKES_AWAY = re.compile(
    r"\W*(?:(?:hey|hi|ok|okay|so|and|now|please|pls|plz|just|then|actually|no|synapse|(?:can|could|would|will) you|let's|i want to|(?:i )?need to|i want you to)\W+)*"
    r"(?:delete|remove|scrap|ditch|kill|nuke|trash|bin|unmake|unbuild|yank|erase|wipe|lose|toss|dump|clear|get rid of|take (?:out|away|off)|throw (?:out|away)|"
    r"drop(?= (?:the|those|these|that|all)\b)(?!.*\b(?:in|on|onto|into|over|at|near|behind)\b))\b"
    r"(?!.*\b(?:add|make|build|create|put|set ?up|give|replace|instead|swap|start over|redo|new)\b)")
_LOOK_VERB = (r"(?:l(?:is|si)t|fin?d|show?|count|locate|look|search|check|inspect|identify|describe|display|print|report|review|view|compare|diff|"
              r"read|name(?= the\b)|examine|study|analy[sz]e|watch|double[- ]check|sort|filter|isolate|highlight|"
              r"select|open|see|tell|browse|go (?:to|through|over)|zoom|point out|pull up|got any|any(?! (?:chance|way)\b)|"
              r"(?:give|get|make|write|need|want) (?:me )?(?:a|the|another) (?:quick |full |short )?(?:list|count|overview|summary|names?|numbers?)|(?:have|take) a(?:nother)? (?:quick |good )?look)")
#: "List all the lights", "can you find the red material": the verb looks. "Find a way to light it" doesn't.
_LOOKS_FIRST = re.compile(
    r"\W*(?:(?:hey|hi|ok|okay|so|and|now|please|pls|plz|just|quick|quickly|synapse|first|(?:can|could|would|will) (?:you|we|i)|"
    r"(?:(?:i|we) )?(?:want|need) to|(?:(?:i'm|we're|i am) )?trying to|(?:i|we)(?:'d| would) like to|"
    r"(?:i|we)(?= (?:need|want) (?:a|the)\b)|let(?:'s| me| us)|help me)\W+)*" + _LOOK_VERB +
    r"\b(?! (?:(?:me|us) )?(?:a|some|another) (?:way|chance|spot|place|nice|good|cool|better)\b)")
#: The same line also asks for work: "find the crate and light it", "check the chair, add a camera on it".
_AND_WORKS = re.compile(
    r"(?:[,.;:!?]|\s-|\b(?:and|then|so|or|plus|also|please|to)\b)\s*(?:(?:and|then|please|just|also|now|you|i want you to|i need you to|can you|could you|let's)\W+)*"
    r"(?:add|build|make|create|put|place|drop|set(?= (?:up|me|it|its|the|a|them)\b)|light(?= (?:it|this|that|them|the|up)\b)|give(?! me (?:a|the) (?:list|count)\b)|assign|apply|"
    r"paint|colou?r(?= (?:it|this|that|them|the)\b)|scatter|spread|instance|copy|import|bring|throw|frame|shade|"
    r"(?:a|one) (?:key|new|camera|light)|key)\b|\bneeds? (?:an?|some)\b|\bthrough an? \d")


def _only_looks(low: str) -> bool:
    return bool(_LOOKS_FIRST.match(low)) and not _AND_WORKS.search(low, _LOOKS_FIRST.match(low).end())


def _sim(got: dict, kind: str) -> Reading:
    """A cloth, a smoke or a fire to build, change, check or explain, or the one question it leaves open."""
    asks, options = got["ask"], got.get("options", ())
    if got["do"] != "make":
        values = {"node": got["home"]} if got.get("home") else {}
        values.update((key, got[key]) for key in ("asked", "control", "up") if key in got)
        return Reading(ASK if asks else ACT, "%s_%s" % (kind, got["do"]), values, "node" if asks and asks != "sure" else None, options)
    values = {slot: got[key] for slot, key in (("node", "source"), ("collider", "collider"), ("pin", "pin")) if got.get(key)}
    if asks == cloth.NOTHING:
        return Reading(ACT, kind + "_make", {"nothing": True})        # the panel says to select something
    if not asks or asks == "sure":
        return Reading(ASK if asks else ACT, kind + "_make", values)
    return Reading(ASK, kind + "_make", values, "node" if asks == "source" else asks, options)


#: "The tint node", also when the scene has none: a setup is about a prim, so it can't be meant.
_A_NODE_SAID = re.compile(r"\b(?!(?:materials?|shaders?|mtlx|materialx|new|a|an|the|this|that|one|more|light|camera)\b)[a-z_]\w* (?:node|sop|lop)\b", re.I)


#: What a surface is like. A node may be called that, and "make this metal" still doesn't mean it.
_LIKE = re.compile(r"(?:metal|metallic|gold|silver|copper|brass|bronze|chrome|steel|iron|plastic|glass|wood|rubber|ceramic|clay|leather|rough|smooth|shiny|glossy|"
                   r"matte?|satin|warm|cold|cool|dark|bright|light|pale|deep|soft|hard|wet|dry|dirty|clean|worn|rusty|clear|final|hero|main|base|top|copy)\Z", re.I)


def _nodes_named(line: str, world: World, about: str = "") -> tuple[str, ...]:
    """The words of the line that name a node of the scene, and no prim. "The table" is the prim /set/table,
    whatever node made it, unless the line says "the table node". Where the line names the prim it is ``about``,
    its other words describe: "make the table top red" means no node called top."""
    parts = {re.sub(r"[\d_]+\Z", "", part.lower()) for part in about.split("/") if part}
    prim_at = [(m.start(), m.end()) for m in re.finditer(r"\w+", line) if re.sub(r"[\d_]+\Z", "", m.group().lower()) in parts
               and not _COMPARED.search(line[:m.start()])]
    prims = {part.lower() for k in world.things if k.kind == PRIM for part in k.path.split("/") if part}
    prims |= {part.rstrip("0123456789_") for part in prims}
    names = {k.path.rpartition("/")[2].lower() for k in world.things if k.kind == NODE}
    out = []
    for found in re.finditer(r"(?<![\w/.$])[A-Za-z_]\w*(?![\w/])", line):
        word = found.group().lower()
        if word not in names or word in words.COLORS or dive_plain.never_a_name(word) and not re.match(r"\s+(?:node|sop|lop)\b", line[found.end():]):
            continue
        as_node = re.match(r"\s+(?:node|sop|lop)\b", line[found.end():])
        if not as_node and _describes(line, found.start(), found.end(), prim_at):
            continue
        if word not in prims or as_node:
            out.append(found.group())
    return tuple(dict.fromkeys(out))


#: "Like the table": the table is what it should match, not what is changed.
_COMPARED = re.compile(r"\b(?:like|as|than|match|matches|matching)\s+(?:(?:the|my|on)\s+)*\Z", re.I)


def _describes(line: str, start: int, end: int, prim_at: list) -> bool:
    """Whether the word says what a thing is like, or which part of the prim, and names no node."""
    word, before, after = line[start:end], line[:start], line[end:]
    if re.search(r"[\d_]", word):
        return False
    if any(re.fullmatch(r" (?:of (?:the |my )?)?", line[end:a]) for a, _b in prim_at):
        return True                                 # "the rough table", "the base of the table"
    if _LIKE.match(word) and any(b < start for _a, b in prim_at):
        return True                                 # "the table red on top", "on the table set base color to red"
    if re.search(r"\b(?:set|make|turn|change|paint|colou?r|recolou?r|give|on|colou?r of)\s+\Z", before, re.I) and after.strip() or \
            re.match(r"\s+(?:should|needs?|must|wants?|gets?|has|is)\b", after, re.I) and not before.strip():
        return False                                # "set hero to red like the table"
    return any(b < start for _a, b in prim_at) or bool(_LIKE.match(word)) and not re.search(r"\b(?:the|my)\s+\Z", before, re.I)


def names_a_node(line: str, world: World) -> bool:
    """Whether the line is about a node of the network, which a new material would leave as it is."""
    return bool(_nodes_named(line, world) or _A_NODE_SAID.search(line))


def _as_paths(line: str, named: tuple[str, ...]) -> str:
    """The line with each named node written as a path, which the checks for an edit know."""
    for name in named:
        line = re.sub(r"(?<![\w/.$])(?:the )?%s(?: (?:node|sop|lop)\b)?(?![\w/])" % re.escape(name), "/obj/" + name, line, flags=re.I)
    return line


#: "looks like it needs a light rig" is an impression, although "it needs a light rig" asks for one.
_IMPRESSION = re.compile(r"\b(?:(?:looks?|seems?|feels?|sounds?) (?:like|as if|as though|to)|i (?:guess|suppose|think)|apparently|probably)\b")


_ORDERS_ONE = re.compile(r"(?:^\W*|[,;:] |\b(?:please|then|and|just|guess|you) )(?:add|make|build|create|put|set up|give me|do)\b")


def _only_mentions(low: str, got: Reading) -> bool:
    """The line names a setup without an order: "there's no camera", or only "karma". The setups
    are on from the start (5.108), so that much must not build one. "35mm camera on the crate"
    says what to make, and stays an order."""
    for start, end in _sentences(low):
        part = low[start:end]
        if _IMPRESSION.search(part) and not _ORDERS_ONE.search(part):
            continue
        if _WANTS.search(_NOUNS.sub(" ", _LACKS.sub(" ", part))) or _POLITE.search(part):
            return False
        if got.values and not _LACKS.search(part) and not _STATES.search(part):
            return False
    return True


_PATH = re.compile(r"(?<![\w/.$])/(?:obj|stage|mat|out|tasks|img|shop|ch|materials?|world)(?:/[\w.-]*\w)+")
_CHANGE = r"(?:set(?! up\b)|change|adjust|tweak|switch|raise|lower|increase|decrease|reduce|reset|edit|modify|update)"
#: "set dressing is asking" opens with a thing, not an order.
_SETS = re.compile(r"(?:^|[,.;:!?] |\b(?:and|then|please|just|you|to|now|also|PATH) )%s\b(?! dressing\b)[^.;!?]*?(?:\b(?:to|parm|parameter|value)\b|=)|"
                   r"\b(?:turn|switch) (?:[\w']+ ){0,3}?(?:on|off)\b[^.;!?]*PATH|\b(?:turn|switch) PATH (?:on|off)\b" % _CHANGE)
_NEW_OR_MOVED = re.compile(r"\b(?:add|build|create|import|bring|scatter|load|get|pull|assign|new|a|an)\b|\binto\b")
_A_SETUP_NOUN = r"(?:lights?|lighting|rig|camera|cam|materials?|shader|look|karma|render settings|copies)"
_A_SETUP = re.compile(r"\b%s\b(?! (?:parm|parameter)\b)" % _A_SETUP_NOUN)
#: "set the shader's roughness on PATH to", "set scatter count of PATH to": the last word is the parameter.
_VALUE_OF = re.compile(r"\b%s (?:the )?(?!(?:the|a|an|new)\b)(?:[\w']+ ){0,3}?(?!%s\b)[\w']+ (?:of|on|for|in) (?:the )?PATH (?:to|=)" % (_CHANGE, _A_SETUP_NOUN))
#: "set PATH focalLength to 35 for a tighter shot", "on PATH set f to 1 72 1"
_VALUE_AT = re.compile(r"\b%s PATH(?:'s)?,? [a-z_]\w* (?:to |= ?)?-?\.?\d|\bPATH,? (?:please )?%s (?:the |its )?[a-z_]\w* (?:to |= ?)?-?\.?\d" % (_CHANGE, _CHANGE))
_NAME_AND_NUMBER = re.compile(r"PATH(?:'s)?,? (?!(?:in|into|to|on|onto|at|with|by|for|from|and|a|an|the)\b)[a-z_]\w* (?:to |= ?)?-?\.?\d")


#: "on PATH, PATH and PATH, set visibility to 0", "on PATH, set primpattern PATH and ..."
_VALUE_ON_ALL = re.compile(r"\bPATH,? (?:please )?%s (?:the |its |their )?[a-z_]\w* (?:to\b|PATH|/\w|=|\"|-?\.?\d)" % _CHANGE)
_LIGHT_KIND = r"(?:key|fill|rim|back|top|side|dome|overhead|strip|kicker|glow|bounce|accent|area|rect|spot|sphere|disk|distant)"
_LIGHT = r"(?:%s |[\w'.-]+ ){0,5}?(?:light(?! (?:rig|setup|kit)s?\b)|soft ?box|spotlight|kicker|(?:key|fill|rim)(?= (?:light\b(?! (?:rig|setup|kit))|for|on|at|from|behind|above|near)\b|[:,.]|$))\b" % _LIGHT_KIND
_A_LIGHT = re.compile(r"\b(?:a|an|one|another|single|new|the) (?!light(?:ing)? (?:rig|setup|kit)\b)%s" % _LIGHT)
_AN_ORDER_FOR_IT = re.compile(r"\b(?:add|make|build|create|put|place|drop|give|need|want|set ?up|get|insert|use|light(?= (?:the|this|it|my)\b[^.;,]* with (?:just |only )?(?:a|an|one)\b))\b")
_A_WHOLE_RIG = re.compile(r"\b(?:rigs?|lighting|kit|light setup|(?:three|3|two|2)[- ]?(?:point|pt|light)s?|lights)\b")
_AND_MORE = re.compile(r"(?:,| and| plus|&|/) ?(?:(?:a|an|the|one|another|some) )?(?:[\w-]+ )?(?:key|fill|rim|dome|kicker|back ?light|top ?light)\b")


def _wants_one_light(low: str) -> bool:
    """ "Add a strip light on the right, 0.2 by 3": one light, so never the rig of three."""
    plain = re.sub(r"(?<![\w/.$])/\w[\w./-]*", "PATH", low)
    if _A_WHOLE_RIG.search(plain) or not _AN_ORDER_FOR_IT.search(plain):
        return False
    return bool(_A_LIGHT.search(plain)) and not _AND_MORE.search(plain)


def _edits_a_parameter(low: str) -> bool:
    """ "set the f parameter of /obj/sim/cache to 1 72 1": a value for a node that exists,
    whatever its path or its parameter is called, so no setup."""
    plain = _PATH.sub("PATH", low)
    if _VALUE_OF.search(plain) or _VALUE_AT.search(plain):
        return True
    if _VALUE_ON_ALL.search(plain) and not _NEW_OR_MOVED.search(plain):
        return True
    if "PATH" not in plain or _NEW_OR_MOVED.search(plain) or _A_SETUP.search(plain):
        return False
    return bool(_NAME_AND_NUMBER.search(plain) or _SETS.search(plain))


_NEEDS_AN_ORDER = ("local_only", "build_hda", "cache_start", "cache_stop", "cache_mode", "render")
#: A line may say what must not happen, or what is fine as it is. Neither asks for the opposite.
_LET_BE = re.compile(r"\b(?:don't|dont|do not|never|no need|not (?:yet|now|going|the)|as (?:it|they) (?:is|are)|the way (?:it|they|things) (?:is|are)|alone|for all i care|"
                     r"always found|last (?:year|month|week|time|night)|this morning|yesterday|worth|unless|until|till|once (?:i|we|the|it|that)|after (?:i|we|the|lunch|that)|"
                     r"(?:i|we)(?:'ll| will| might| may|'m going to|'re going to)|wonder\w*|supposedly|apparently|heard|remember(?:ed)?)\b")
_LOCKS = re.compile(r"\b(?:don't|do not|never) (?:let|send|allow|upload|share|talk|use)\b|\bno (?:longer|more)\b|\b(?:don't|do not) let (?:it|that|this|them) (?:finish|continue|carry on|go on|keep going|complete|run)\b|"
                    r"\bonly\b.*\bwhen (?:i|we)\b|\bdon't want (?:it|this|that|the \w+|anything)\b")


def _no_order(low: str) -> bool:
    """For what needs a yes, even the question is unwelcome unless somebody asked for the thing."""
    plain = _LOCKS.sub(" stop ", low)
    if _LET_BE.search(plain):
        return True
    if is_question(low) and not _POLITE.search(low):
        return True
    return len(low.split()) > 5 and not orders(low)


#: Questions about a choice the line leaves open. What the line names can't settle them.
_HIS_CALL = ("around it, or on it?", "something is already at")


def _only_questions(low: str) -> bool:
    if re.search(r"\b(?:any|a) (?:chance|way)\b|^\W*(?:would you )?mind \w+ing\b", low):
        return False                        # "is there any chance ..." is a request
    return all(is_question(low[a:b]) for a, b in _sentences(low))


def _two_jobs(line: str, world: World) -> bool:
    """"cache the sim and then render": each half is its own job, and one card would drop the other."""
    jobs = set()
    clauses = re.split(r"\band then\b|\bthen\b|\band\b", words.norm(line), flags=re.I)
    for clause in clauses if len(clauses) > 1 else ():
        got = _read(clause, world) if clause.strip() else None
        if got and got.action and risk(got) != LOOK:
            jobs.add(got.action)
    return len(jobs) > 1


def _reading(line: str, world: World) -> Reading:
    first = _read(line, world)
    if first.route == ASK and first.why.startswith(_HIS_CALL):
        return first
    if first.route == ASK and first.action in _SETUPS:
        first = _filled(first, line, world)
        return _by_evidence(first, line, world) if first.asks or first.left else first
    if first.route != PASS or first.why in _FINAL[:3]:
        return first
    if first.why == "nothing was asked for" and _only_questions(words.norm(line).lower()):
        return first                        # what was asked about is not read again as an order
    plain = loose.plainer(line, world) if first.why not in _FINAL else None
    again = _read(plain, world) if plain else first
    if again.action in modeling.ACTIONS:    # "make this a glass" is about a material, not a new glass
        again = first
    if again.route != PASS and risk(again) == LOOK:
        return again
    if again.route == PASS or risk(again) == CONSENT:
        again = _by_evidence(first, line, world)
    else:
        again = Reading(ASK, again.action, again.values, again.asks, again.options, again.left, "it was put another way")
        again = _by_evidence(again, line, world)
    if again.route != PASS or first.why.startswith(_STAYS):
        return again
    plain = evidence.job(line, world)
    single = _read(plain, world) if plain else first
    if single.route == PASS or risk(single) == LOOK or single.action in modeling.ACTIONS:
        return first if single.action in modeling.ACTIONS else single
    return Reading(ASK, single.action, single.values, single.asks, single.options, (), "it was put another way")


_MIGHT = re.compile(
    "|".join("(?:%s)" % part for part in (
        *(cue for _, cue in _CUES), *(about for _, about, _ in _LOOKS), _CACHE, r"\brender", r"\bhda\b|\botl\b|\bdigital asset\b",
        r"\blocal[- ]?(?:only|mode)\b|\b(?:machine|computer|workstation|pc|offline)\b", r"\b(?:fix|repair|correct|resolve|mend|patch)\b",
        r"\b(?:stage|lops?|solaris)\b", r"(?<![\w/])/(?:obj|stage|world)\b",
        r"\b\d+ (?:\w+ ){1,3}(?:on|onto|over|across|around)\b", r"\blight\b.*\brig\b")))


def might(line: str, asked: bool = True) -> bool:
    """Whether reading the scene for this line could matter. Cheap, and errs to yes. Without ``asked``, a question in
    the artist's own words about a node or a value doesn't count: only the scene can answer it, no second call to a model."""
    low = words.norm(line or "").lower()
    return 0 < len(low) <= _LONGEST and bool(
        _MIGHT.search(low) or saved.MIGHT.search(low) or scene_file.hears(low) or subnet.MIGHT.search(low) or simulation.read(line) or groom.read(line) or modeling.read(line) or
        _HOW_IS_IT.fullmatch(commands.plain(line)) or seen.MIGHT.search(low) or records.might(line) or cache_check.MIGHT.search(low) or first_cache.asked(line) or one_light.hears(line) or asked and (cloth.hears(line) or fire.hears(line) or smoke.hears(line) or untested.read(line)) or shot.read(line) or (dive.might(line) if asked else dive.form(line) is not None) or _TO_MODEL.fullmatch(commands.plain(line)) or commands.match(line) or pages.read(line))


def risk(reading: Reading) -> str:
    return ACTIONS[reading.action].risk_of(reading.values) if reading.action else ""


def waits(reading: Reading) -> bool:
    """A yes is needed before this may run."""
    return reading.route == ASK or risk(reading) == CONSENT
