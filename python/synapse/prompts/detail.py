"""A detail typed at a setup's yes or no question: "softer, and grey", "the lamp, no rim".

``reply.read`` asks here when its own words did not fit. The line is read clause by clause.
A clause that gives a value has to be understood whole. A clause that gives none may be a
reason ("it reads very flat"), and is passed over only while another clause does give one.
A question, another light, or an order for another job makes the whole line something else.

Numbers the artist typed are used as they are. "Softer" has none, so the next step is
offered with its number, and a plain yes takes it.
"""
from __future__ import annotations

import difflib
import re
from typing import Any, Mapping

from synapse.scene_recipes import names
from synapse.scene_recipes.names import NODE
from synapse.scene_recipes.values import COLORS

from . import reader, words
from .words import NUMBER, SIZES, Text

SETUPS = frozenset(("light_rig", "camera", "karma_settings", "material", "scatter_copies"))
UP, DOWN = "up", "down"
#: What a setup uses where nothing was said, so that "wider" has something to start from.
_STARTS = {"focal_length": 50.0, "roughness": 0.3, "metalness": 0.0, "resolution": (1920, 1080)}
_LENSES = (12, 14, 18, 24, 28, 35, 50, 65, 85, 100, 135, 200, 300, 400)
_HEIGHTS = (270, 360, 540, 720, 1080, 1440, 2160, 4320)
_MORE_SIZES = {"2k": (2048, 1080), "540p": (960, 540), "480p": (854, 480), "360p": (640, 360), "8k": (7680, 4320)}

#: (word, slot, which way it goes, for which setup)
_WAYS = {
    "material": (
        (r"(?:glossier|shinier|smoother|sleeker|wetter|slicker|sharper reflections?|gloss(?:y|ed)?|shin(?:y|e)|smooth|sleek|sheen|sheeny|"
         r"polish(?:ed)?|reflecti(?:ve|on|ons|vity)|mirror(?:[ -]?like|y)?|slick|wet|lacquer(?:ed|y)?|satin|specular|spec|buff(?:ed)?|smooth(?:en|ed)?(?: \w+)? out|smoothen)", "roughness", DOWN),
        (r"(?:rougher|softer|matt?er|flatter|duller|drier|chalkier|coarser|rough|matte?|dull|chalky|soft|flat|powdery|satiny|roughen(?:ed)?(?: \w+)?(?: up)?|brush(?:ed)?|sandblasted|scuffed|worn|weathered|grit(?:ty|tier)|grainy|grainier)", "roughness", UP),
        (r"(?:metal(?:lic|ness|ly)?|chrome[dy]?)", "metalness", UP),
    ),
    "camera": (
        (r"(?:longer|tighter|narrower|closer|long|tight|close|narrow|telephoto|tele|zoom(?:ed)?(?: in)?|punch(?:ed)?(?: in)?|"
         r"push(?:ed)? in|compress(?:ed|ion)?|cropped|tighten(?:ed)?(?: \w+)?(?: up)?|lengthen)", "focal_length", UP),
        (r"(?:wider|shorter|looser|wide(?:[ -]?angle)?|short|loose|zoom(?:ed)? (?:back )?out|pull(?:ed)? (?:back|out)|back (?:it |the lens |the camera )?off|fish-?eye|widen(?:ed)?(?: \w+)?(?: out| up)?|shorten|loosen(?: \w+)?(?: up)?|open (?:it )?(?:up|out))",
         "focal_length", DOWN),
    ),
    "karma_settings": (
        (r"(?:higher|bigger|larger|crisper|high(?:[ -]?res)?|big|large|huge|heavy|massive|crisp|hi-?res|upres|up-?res)", "resolution", UP),
        (r"(?:smaller|lower|lighter|tinier|small|low(?:[ -]?res)?|tiny|lo-?res|down-?res|downres|draft(?:ier)?|proxy)", "resolution", DOWN),
    ),
    "scatter_copies": (
        (r"(?:more(?! than)|denser|busier|thicker|fuller|dense|busy|crowded|cluttered|many|much|lots?|loads|a lot|crammed)", "count", UP),
        (r"(?:fewer|less|sparser|thinner|sparse|few|scarce|thin (?:it |them |em )?(?:out|down))", "count", DOWN),
    ),
    "light_rig": (),
}
_FLIP = r"(?:way |far |much |a bit |bit |a little |little |still |kinda |kind of |rather |really |just )*(?:too|less|not so|not as|not that|not too|isn't as|over(?:ly)?)(?: too| damn| bloody| fucking)?"
#: May stand round a value in the clause that gives it.
_SMALL = frozenset("""wrong oops glass innit view sitting portrait vertical landscape simple legs a an the it its it's that thats that's this these those them they be is are was to at on for of with in as and or
    make made go going gonna use using try set switch change swap put give gimme get take keep let lets let's have having do want wants wanted
    need needs i i'd id i'll we we'd me us you can could would should please pls plz thanks thx ta cheers mate just only like say maybe
    perhaps about around roughly approx more bit little touch tad hair smidge slightly slight somewhat much way far even still well
    actually instead rather then than now here one ones thing look looks looking feel feels value number lens focal length mm camera cam
    shot frame framing size res resolution render output engine karma color colour paint painted base coat finish surface material mat shader
    roughness metalness rough metal rim light lights lighting rig edge kicker subject target object copies copy count amount instances yes
    yeah yep yup ok okay sure no nah nope hmm hm um uh oh ah wait sorry fine good great cool perfect nice almost close right alright
    exactly fully full totally total completely complete entirely all pure solid plain max maximum maxed very super really proper
    properly quite pretty kinda sorta half double twice up down out off bump drop crank dial push pull bring knock lower raise back pop
    swing tone aim aimed point pointed pointing facing face focus focused look lookat towards toward over onto across through thru from via
    call called name named rename title square standing stand straight upright tho though lol haha ffs pal son please again also too as well
    there there's theres not isn't isnt ain't without got my our your new second add include included including plus side enough
    be'd bigger smaller higher lower whole any some x res'd run running round behind cut lose kill ditch skip remove loose
    definitely def obviously clearly deffo prefer preferably probably think guess reckon mean meant see feel would'd rest everything
    else same fine is'nt how bout what if why dont don't im i'm were we're were hd k prefered wanna looking after going will'd want's
    end lit em 'em soo sooo quicker faster nicer cleaner safer better cheaper worse be read reads work works plenty enough sit nicely everything zero place bg background somewhere something sort kind type ish hot hero main actual""".split())
#: Not beside a bare number: "back in 20", "frame 20", "take 3".
_COUNTS_ELSE = re.compile(r"\b(?:back in|in|frames?|takes?|shot|v|versions?|scene|seed) ?%s|(?<![\w.])%s ?(?:frames?|fps|units?|met(?:er|re)s?|cm|m|degrees?|deg|"
                          r"min(?:ute)?s?|sec(?:ond)?s?|hours?|stops?|samples?|times|percent|x)\b" % (NUMBER, NUMBER))
#: The setting itself, and which way: "bring the roughness down".
_NOUNS = {"material": ((r"rough(?:ness)?", "roughness"), (r"metal(?:lic|ness)", "metalness")), "camera": ((r"focal(?: length)?|lens", "focal_length"),),
          "karma_settings": ((r"res(?:olution)?", "resolution"),), "scatter_copies": ((r"count|number|amount|copies", "count"),), "light_rig": ()}
_RAISE = r"\b(?:more|raise|increase|bump|crank|push|higher|boost|up)\b"
_LOWER = r"\b(?:less|lower|reduce|decrease|cut|knock|down|back|dial|drop|halve)\b"
#: Said of a value on screen, not asked for.
_MOANS = re.compile(r"\b(?:is|are|looks?|feels?|reads?|'s|seems?)\b.*\b(?:much|wrong|ugly|boring|off|loud|bad|meh|not|too|awful|silly|cheap)\b|\bisn'?t\b")
#: A line that is about the scene, whatever values it holds.
_ANOTHER = re.compile(r"^(?:(?:can|could) you |please |ok |now |just |lets? |let's )*(?:look through|group|parent|select|hide|unhide|delete|duplicate|move|rotate|scale|isolate|undo|save|"
                      r"go to frame|jump to)\b|\bframe \d")
#: Words of one kind of job. In a line at another kind's question they mean another job.
_KINDS = {
    "camera": r"cameras?|cams?|lens(?:es)?|focal|\d+ ?mm|fov|framing",
    "light_rig": r"lights?|lighting|lit|rig|dome|hdri|backlight|exposure|gloomy",
    "karma_settings": r"karma|render(?:s|ing|er)?|engine|res(?:olution)?|gpu|cpu|xpu|samples?|denois\w*|aovs?|frames?",
    "material": r"materials?|mats?|mtls?|shaders?|textures?|rough(?:ness)?|metal(?:lic|ness)?|displacement|uvs?",
    "scatter_copies": r"cop(?:y|ies)|scatter(?:ed|ing)?|instances?|instancing|points",
}
_ELSEWHERE = r"geo|geometry|container|bake|ao|cloth|sim|smoke|fire|fur|substeps?|cache|usd|layer|node|network|undo\w*|redo|hda|rotat\w*|scale\w*|viewport"
_FOREIGN = {kind: re.compile(r"\b(?:%s|%s)\b" % ("|".join(
    v for k, v in _KINDS.items() if k != kind and (k, kind) != ("camera", "karma_settings")), _ELSEWHERE)) for kind in _KINDS}
#: Beside a thing's name these are about the thing itself, not about what the setup is for.
_ON_IT = re.compile(r"^(?:remove|delete|cut|lose|kill|skip|drop|measure|bin|look at|check|clean|fix|raise|lower|bigger)\b|\b(?:bigger|smaller|taller|shorter|wider|higher|lower|gap|distance)\b")
_PLACES = {"subject", "look_at", "target", "object", "surface"}
_LEAD = re.compile(r"^(?:\W*\b(?:yes+|yeah+|yep|yup|ye|sure|ok(?:ay)?|k|(?:no+|nope|nah|naw)(?=\s*(?:[,.!]|$))|fine|good|great|cool|right|wait|actually|actualy|hm+|um+|uh+|oh|ah|"
                   r"sorry|almost|close|perfect|do it|go ahead|build it|go for it|alright|so|and|but|or|then|well|although|except|please|pls|also|lol|cheers|maybe)\b[ ,.!-]*)+")
_WHY = re.compile(r"^(?:but |and |so |wait |hang on )*(?:why\b(?! not)|what the|who |since when)")
_QUESTION = re.compile(
    r"^(?:but |and |so |wait |hang on |also )*(?:what(?!'?s? about| if)|which|how(?! about| bout)|who|whose|when|where|is|are|am|was|were|does|did|do(?= (?:i|we|you|they|the \w+ (?!instead|please)\w+|it|these|those)\b(?! (?:on|with|in|at|for|to)\b))|has|have we|have you|will|"
    r"should|shall|can (?:i|it do|karma|houdini|synapse)|can you (?:tell|show|explain|check|see|even|do)|could you (?:tell|show|explain|check)|"
    r"would it|won't|isn't|aren't|doesn't|any idea|tell me|show me|remind me|explain|any chance you (?:know|can tell)|whats|what's|wheres|hows|how's)\b")
_POLITE = re.compile(r"^(?:is it possible to|(?:can|could|would|will|may) (?:we|you|it|i|that|this)(?: (?:please|maybe|just|also|perhaps|instead))*(?: (?:be|have|get|go|use|make|do|try|"
                     r"mind|want|like))?|any chance (?:of|we could|you could)|what about|how about|how bout|what if (?:we|it|you)|why not|do you mind)\b ?")
#: Another job. In a clause that gives a value it is left over anyway; in one that gives none it isn't a reason.
_OTHER_JOB = re.compile(
    r"^(?:(?:can|could|would|will) you |please |just |now |then |first |let's |lets |i (?:want|need) (?:you )?to |go |and )*(?:hide|unhide|delete|undo|redo|save|"
    r"move|rotate|scale|duplicate|select|open|close|export|import|load|reload|reset|show|turn|kick|start|stop|list|check|find|fix|clean|organi[sz]e|"
    r"render|cache|simulate|sim|scatter|animate|build|create|add|assign|rename|connect|wire|play|frame|look at|switch|give|put|remove|bring|take|"
    r"make|set|change|dim|brighten|light|paint|copy|tell|explain|help|write|record|group|parent|merge|mute|solo|swap|cover|bake|lay|throw|plant|fill|spread|call|use|drop|dolly|orbit|pan)\b")
_FIRST = re.compile(r"\b(?:never|undo\w*|redo|udno|revert|put (?:\w+ ){1,3}back(?! to)|(?:go|take (?:it|that)|roll (?:it|that)) back(?! to| a)|first|before (?:that|this|you|we)|meanwhile|after (?:that|this)|while you're at it|next|afterwards|later|"
                    r"(?<!what )if|unless|once|when|until)\b")
_LIGHT_SET = re.compile(r"\b\w+_light\w*\b|\bexposure|\bintensity|\bstops?\b|\bbrighter\b|\bdimmer\b")
_LIGHT = re.compile(r"\b(?:key|fill|dome|spot|sun|area|bounce|practical)(?:[ _-]?lights?)?\b|\b\w+_light\w*\b|\bexposure|\bintensity|\bstops?\b")
_SAYS = re.compile(r"^(?:it|that|this|they|the \w+)(?:'?s|'?re)? (?!.*\b(?:too|enough|less|more|should|needs?|supposed|meant|could|not|isn'?t)\b)")
_NOT_THIS = re.compile(r"^(?:not|instead of|rather than|and not|no longer) (?:the |a |an |that |any )?")
_SPLIT = re.compile(r"\s*(?:[,;!?]|\.(?!\d)|(?<!\w)-+(?!\w)|\bbut\b|\band\b|\bcause\b|\bcuz\b|\bcoz\b|\bcos\b|\bbecause\b|\bsince\b|(?<!not )(?<!quite )\bso\b(?= (?:it|its|it's|i|we|the|that|they|you|my|everything|a|an|there|this|he|she|people|nothing|metal|rough\w*|make|use|go|give|set|try|\d+)\b)|\bwith\b(?= (?:a |an |no |the )?(?:rim|name))|"
                    r"\b(?:for|or)\b|\blike\b(?= (?:it|its|it's|a|an|the|you|we|something|in)\b)|\bplus\b|\bthough\b|\btho\b|\bthen\b|\bas (?=it\b|its\b|it's\b|the\b|i\b|we\b)|\b(?=(?:its|it's|thats|that's|this is|i want|rest is|rest)\b))\s*")
_YES = re.compile(r"\W*(?:(?:oh|ok|okay|yes+|yeah+|yep+|sure|great|perfect|cool|please|nice|lovely)\W+)*(?:yes+|ye+a*h*|mm?-?hm+|uh-?huh|thumbs up|set (?:it|that|this) up|yep+|yup+|sure+|go+|ok+|"
                  r"(?:scatter|build|fire|light|make|render|crack|ship|send|copy|do)(?: (?:it|em|them|that|this|her|him))?(?: (?:up|away|on|then|now))?|"
                  r"(?:have|go) at it|knock yourself out|(?:that|it)(?:'s|s| is)? (?:works?|fine|good|perfect|great|spot on|bang on)|spot on|bang on|"
                  r"(?:let's|lets) (?:go|do it|see it|have it|roll)|all good(?: here)?|(?:that|it|this)(?:'ll| will)(?: do| work)(?: nicely| fine| me)?|(?:make|build|do|add|set up) (?:the|those|them) (?:copies|cam(?:era)?|rig|lights|mat(?:erial)?|setup|settings|scatter)|good to go|works for me|happy with that)"
                  r"(?:\W+(?:please|pls|plz|mate|do that|do this|thanks|thx|cheers|ta|now|then|lol|boss|pal|go|do it|build it))*\W*")
_NO = re.compile(r"\W*(?:(?:um+|hm+|oh|ok|okay|actually|sorry|yeah)\W+)*(?:n|no+|nope|nah+|naw|mm?-?mm|don'?t|cancel|leave it|never ?mind|nvm|stop|forget it|skip it|scrap it|bin it)\b"
                 r"(?:\W+(?:no|leave|it|that|this|how|as|was|were|is|the way|way|alone|be|don'?t|do|build|make|set|up|bother|thanks|thank you|thx|cheers|ta|mate|for now|now|"
                 r"please|pls|like|just|all|good|i'?m|we'?re|fine|cancel|stop|forget|skip|about|changed my mind|the|setup|whole thing|anything|any of|actually|"
                 r"not|today|sorry|lol|old one|one))*\W*")


#: A colour the setup has no value for. Its shade would be a guess, so the line goes on.
_SHADES = re.compile(r"\b(?:teal|navy|gold(?:en)?|silver|copper|bronze|brass|cream|beige|tan|pink|magenta|cyan|turquoise|maroon|burgundy|olive|"
                     r"lime|mint|violet|lavender|lilac|indigo|crimson|scarlet|coral|salmon|peach|mustard|ochre|rust|terracotta|charcoal|slate|ivory|"
                     r"off[ -]?white|khaki|amber|aqua|mauve|plum|sage|sand|taupe|oxblood|emerald|jade|cobalt|ultramarine|walnut|oak|mahogany|"
                     r"(?:dark|light|deep|pale|bright|hot|warm|cool|dusty|muted|burnt|baby|sky|forest|midnight|racing)(?:er)? (?:%s)|\w+ish)\b" % "|".join(COLORS))
_SPELLED = {w: n for n, w in enumerate("two three four five six seven eight nine ten eleven twelve".split(), 2)}
_SPELLED.update(fifteen=15, sixteen=16)
_COUNTED = re.compile(r"\b(%s)\b" % "|".join(_SPELLED))
#: A thing named only to say where: "against the floor".
_BESIDE = r"\b(?:against|next to|near|beside|behind|above|below|under|vs|versus|between|with) (?:the |that |my |this )?$"


def _things(waiting, world):
    if waiting.action == "karma_settings":
        return tuple(k for k in world.things if k.path in world.cameras)
    return reader._subjects(world)


def _typed(said: str, things) -> "str | None":
    """"Lampp", "tabel": one slip away from the only thing it can be."""
    if len(said) < 4 or said in _SMALL or said in words.FILLER:
        return None
    called = {k.path: k.path.rsplit("/", 1)[-1].lower() for k in things}
    near = [path for path, name in called.items() if len(name) > 3 and difflib.SequenceMatcher(None, said, name).ratio() > 0.79
            and said[0] == name[0] and abs(len(said) - len(name)) < 2]
    return near[0] if len(near) == 1 else None


def _find(text: Text, things) -> list:
    """Every thing a clause names: by name, plural, or "floor" for the ground."""
    hits = [h for h in words.mentions(text, things) if text.low[h[0]:h[1]] not in _SMALL]
    for word in re.finditer(r"[a-z][a-z0-9_]+", text.low):
        start, end = word.span()
        if not text.free(start, end) or any(a < end and start < b for a, b, _ in hits):
            continue
        said = word.group()
        for one in (said, said[:-1] if said.endswith("s") else "", {"floor": "ground", "floors": "ground", "ground": "floor"}.get(said, "")):
            if len(one) < 3 or one in _SMALL and one not in ("ground", "floor") or one in ("top", "light", "node", "camera", "back"):
                continue
            match = names.find(one, things)
            if match.status == names.ONE:
                hits.append((start, end, match.path))
                break
        else:
            near = _typed(said, things)
            if near:
                hits.append((start, end, near))
    return sorted(hits)


def _camera(text: Text, things):
    """"The detail cam", "wide cam": a part of a camera's name."""
    for k in things:
        for part in re.split(r"[_\W\d]+", k.path.rsplit("/", 1)[-1].lower()):
            if len(part) > 2 and part not in ("cam", "camera"):
                found = text.search(r"\b%s\b" % re.escape(part))
                same = [o for o in things if part in re.split(r"[_\W\d]+", o.path.rsplit("/", 1)[-1].lower())]
                if found and len(same) == 1:
                    return found, k.path
    return None, None


class _Clause:
    def __init__(self, said: str):
        self.text = Text(said)
        self.exact: dict = {}
        self.ways: dict = {}
        self.number: float | None = None        # a bare one, for the slot last spoken of
        self.muddy = False
        self.shade = ""                         # a colour it has no value for
        self.two = False                        # it names two things for one place

    @property
    def slots(self) -> set:
        return set(self.exact) | set(self.ways) | ({"base_color"} if self.shade else set())


def _objects(clause: _Clause, waiting, world) -> None:
    text, action = clause.text, waiting.action
    things = _things(waiting, world)
    hits = _find(text, things)
    if action == "karma_settings" and not hits:
        found, path = _camera(text, things)
        if found:
            hits = [(*found.span(), path)]
    for start, end, path in hits:
        text.mark(start, end)
        before = text.low[:start]
        if re.search(_BESIDE, before):
            text.take(r"\b(?:against|next to|near|beside|behind|above|below|under|vs|versus|between|with)\b")
            continue
        if re.search(r"\b(?:not|instead of|rather than|than|over|isn't|from) (?:the |on the |on |a |that )?$", before) and len(hits) > 1:
            text.take(r"\b(?:not|instead of|rather than|than|over)\b")
            continue
        if action == "scatter_copies":
            slot = "surface" if re.search(r"\b(?:on|onto|over|across|along|to|cover|around|round)(?: to)? (?:the |that |my )?$", before) else "object"
        else:
            slot = {"light_rig": "subject", "camera": "look_at", "karma_settings": "camera", "material": "target"}[action]
        if clause.exact.get(slot, path) != path:
            clause.two = True
        clause.exact[slot] = path
        if re.search(r"\b(?:too|also|both|as well)\b", text.low):
            clause.two = True


def _flags(clause: _Clause, action: str) -> None:
    text = clause.text
    if action == "light_rig":
        text.take(r"\brim(?: light)?(?: is| to| =|:|=)? ?(?:false|0|no)\b") and clause.exact.update(rim=False)
        text.take(r"\b(?:skip|no|without|drop|lose) (?:the )?third(?: (?:one|light))?\b") and clause.exact.update(rim=False)
        text.take(r"\b(?:separat(?:e|ion|ed|ing)|outlin(?:e|ed|ing)|halo)\b(?: it| them)?(?: (?:from|off) the (?:bg|background|back))?") and clause.exact.update(rim=True)
        if text.take(r"\b(?:(?:just|only) )?(?:the )?two lights(?: only| is enough| will do)?\b") or text.take(r"\b(?:just|only) (?:the |a )?key(?: light)?(?: (?:and|&|\+|plus) (?:the |a )?fill(?: light)?)?\b|\b(?:just|only) (?:the )?two lights\b"):
            clause.exact["rim"] = False
            return
        text.take(r"\b(?:edge|kicker|(?:hair|back)(?= light))(?: light)?\b") and clause.exact.update(rim=True)
        off = text.take(r"\b(?:no|not|without|minus|skip|except|leave|drop|lose|kill|remove|cut|ditch|bin|scrap|nix|(?:don't|dont|do not|doesn't|doesnt) (?:want|need)|"
                        r"minus|less|hold|get rid of|take|turn)\b(?: (?:the|a|any|out|off|need|for|on|add|that|this|with|have|having|even|bother|really))* rim\b(?: lights?)?(?: (?:off|out|away))?|"
                        r"\brim(?: lights?)? (?:off|out|gone|isn't needed|not needed)\b")
        on = None if off else text.take(r"\brim\b(?: lights?)?(?: (?:on|in))?")
        if off and re.match(r"(?:take|turn|leave)\b", off.group()) and not re.search(r"\b(?:off|out|away)\b", off.group()):
            off, on = (off, None) if off.group().startswith("leave") else (None, off)
        if off or on:
            clause.exact["rim"] = bool(on)
        elif "rim" in clause.exact and re.search(r"\b(?:no|not|without|drop|lose|kill|skip|minus|ditch|off|don't)\b", text.low):
            clause.exact["rim"] = False
    if action == "scatter_copies":
        ground = r"(?: (?:with|to|along|into))?(?: (?:the|its|it's))?(?: (?:surface|slope|slopes|ground|floor|terrain|normals?|hill|contours?|angle))?"
        lean = text.take(r"\b(?:lean\w*|wonk\w*|crooked|tipp\w*(?: over)?|toppl\w*(?: over)?|fall\w* over|lopsided|skew\w*|askew|tilt\w*|follow\w*|align\w*|hug\w*|conform\w*|match(?:ing)?|sit|lie|lay|lying|slant\w*|flush)\b" + ground)
        lean = lean or text.take(r"\b(?:not|no need (?:to be|for)|don'?t (?:need|have|want)(?: to| them)*(?: be)?|without)(?: \w+)? (?:upright|vertical|straight|standing)\b")
        up = None if lean else text.take(r"\b(?:(?:standing|stand|stood|bolt|straight|dead)(?: them| em)?(?: (?:up|upright|straight|tall|vertical))+|upright|vertical(?:ly)?|straight(?: up)?|standing|plumb)\b")
        if lean and re.search(r"\b(?:no|not|don'?t|stop|without|less|never)\b", text.low[:lean.start()]):
            lean, up = None, lean
        if up or lean:
            clause.exact["upright"] = bool(up)


def _numbers(clause: _Clause, waiting) -> None:
    text, action, have = clause.text, waiting.action, clause.exact
    if action in ("camera", "material"):
        text.take(r"\b(?:don'?t|not|do not) (?:(?:re)?name|call)d?(?: \w+)? \w+\b")
        name = text.take(r"\b(?:(?:re)?name|naming|title|call|label)d?(?: (?:it|this|that|the (?:cam(?:era)?|mat(?:erial)?|shader|new one)|one|should be|is|to|as|her|him))*\s*[:=]?\s*['\"]?([a-z_][a-z0-9_]*)\b['\"]?(?![/.-]\w)")
        if name and name.group(1) not in words.FILLER:
            have["name"] = text.said[name.start(1):name.end(1)]
        elif name:
            clause.muddy = True
    if action == "camera":
        mm = words.focal(text)
        if mm is None:
            found = text.search(words._NUM)
            if found and float(found.group(1)) >= 8 and not _COUNTS_ELSE.search(text.low):
                text.mark(*found.span())
                mm = float(found.group(1)) if float(found.group(1)) <= 600 else None
        if mm is not None:
            have["focal_length"] = mm
    if action == "karma_settings":
        size = words.size(text)
        if size is None:
            found = text.take(r"(?<!\w)(%s)(?!\w)" % "|".join(_MORE_SIZES))
            size = _MORE_SIZES[found.group(1)] if found else None
        if size is None:
            found = text.take(r"(?<![\w.])(360|480|540|720|1080|1440|2160)(?![\w.])")
            size = {**SIZES, **_MORE_SIZES}[found.group(1) + "p"] if found else None
        base = tuple(waiting.values.get("resolution") or _STARTS["resolution"])
        if size is None:
            part = text.take(r"\b(half|quarter|double|twice)(?: (?:the|that|this))?(?: (?:res(?:olution)?|size))?\b")
            if part:
                by = {"half": .5, "quarter": .25}.get(part.group(1), 2)
                size = tuple(max(16, int(v * by) // 2 * 2) for v in base)
        if size:
            have["resolution"] = tuple(size)
        kind = words.engine(text)
        if kind:
            have["engine"] = kind
    if action == "material":
        text.take(r"\bhalf(?:way)?[ -]metal(?:lic)?\b") and have.update(metalness=0.5)
        text.take(r"\bzero(?: out)?(?: the)? (metal\w*|rough\w*)\b") and have.update({"metalness" if "metal" in text.low else "roughness": 0.0})
        shade = text.take(_SHADES.pattern)
        if shade:
            clause.muddy, clause.shade = True, shade.group()
        for slot, stem in (("roughness", "rough"), ("metalness", "metal")):
            amount = words.share(text, stem)
            if amount is not None:
                have[slot] = amount
        shades = []
        while True:
            shade = words.rgb(text) or words.color(text)
            if not shade:
                break
            shades.append(shade)
        kept = [s for s in shades if not (isinstance(s, str) and re.search(
            r"\b(?:not|instead of|rather than|than|isn't|isnt|over|from) (?:so |a |the |that )?%s\b" % s, text.low))]
        if shades and not kept:
            clause.muddy = True
        if len(kept) > 1:
            clause.two = True
        if kept:
            text.take(r"\b(?:not|instead of|rather than)\b")
            have["base_color"] = kept[-1]
    if action == "scatter_copies":
        text.low = _COUNTED.sub(lambda m: str(_SPELLED[m.group(1)]).ljust(len(m.group(1))), text.low)
        part = text.take(r"\b(half|double|twice|triple|quarter)(?: (?:of )?(?:that|it|as many|the number|the count|the amount|them))?\b")
        if part and waiting.values.get("count"):
            have["count"] = max(1, int(waiting.values["count"] * {"half": .5, "quarter": .25, "triple": 3}.get(part.group(1), 2)))
        elif not _COUNTS_ELSE.search(text.low):
            many = words.count(text)
            if many is not None:
                have["count"] = many
    if text.odd:
        clause.muddy = True
    if action == "material":
        found = text.search(words._NUM)
        if found and 0 <= float(found.group(1)) <= 1 and not _COUNTS_ELSE.search(text.low):
            text.mark(*found.span())
            clause.number = float(found.group(1))


def _relative(clause: _Clause, action: str) -> None:
    text = clause.text
    for noun, slot in _NOUNS[action]:
        if slot in clause.exact or not re.search(r"\b(?:%s)\b" % noun, text.low):
            continue
        if clause.number is not None:
            clause.exact[slot], clause.number = clause.number, None
        elif slot != "count" or not re.search(r"\d", text.low):
            down, up = re.search(_LOWER, text.low), re.search(_RAISE, text.low)
            if bool(up) != bool(down) or up and down and re.search(r"\bdown\b", text.low):
                clause.ways[slot] = DOWN if down else UP
        if slot in clause.slots:
            text.take_all(r"\b(?:%s)\b|%s|%s" % (noun, _RAISE, _LOWER))
    if action == "scatter_copies" and text.take(r"\b(?:(?:a |some )?(?:few|couple|bit|lot|bunch|many|loads|tons|way|some) more|more)\b(?! than)"):
        clause.ways["count"] = UP
    if action == "karma_settings" and not re.search(r"\b(?:res|size|resolution|pixels|image|frame)\b|(?:er|res)\b|\btoo\b|\bless\b|\bmore\b", text.low):
        return
    for words_, slot, way in _WAYS[action]:
        for found in text.take_all(r"\b%s\b" % words_):
            if slot in clause.exact:
                continue                                    # "wider, 24": the number says it
            said, before = found.group(), text.low[:found.start()]
            flip = re.search(r"\b%s (?:of (?:a |the )?)?$" % _FLIP, before)
            enough = re.match(r" enough\b", text.low[found.end():])
            no = re.search(r"\b(?:no|not|without|non|isn't|isnt|zero|lose the|drop the|kill the|knock the)(?: (?:a|any|very|at all|remotely|supposed to be|meant to be))*[ -]$", before)
            goes = way
            if enough:
                no = flip = None
            elif flip or no or re.search(r"\b(?:lower|reduce|cut|knock|dial|bring|tone|take|pull)\b(?!.* up\b).*$", before) and re.search(r"\b(?:down|back|off|out|lower|reduce|cut|less)\b", text.low):
                goes = DOWN if way == UP else UP
            if slot == "metalness" and (said.startswith("metal") or said.startswith("chrome")) and not flip and not enough and "more" not in before and "bit" not in before:
                clause.exact[slot] = 0.0 if no or goes == DOWN else 1.0
            elif said in ("many", "much", "heavy", "a lot", "lot") and not (flip or no or enough):
                clause.muddy = True
            else:
                clause.ways[slot] = goes
    text.take_all(r"\b(?:too|less|not|enough|way|bit|little|more|sharp|res|knock|lower|reduce|raise)\b")
    if not clause.slots and re.search(r"\b(more|less)\b", text.low) and not re.search(r"\b(?:more|less) \w{4,}", text.low):
        clause.ways["?"] = UP if re.search(r"\bmore\b", text.low) else DOWN


def _next(slot: str, now, way: str):
    """One step from today's value: the next lens, the next size, a fifth of the roughness."""
    up = way == UP
    if slot == "focal_length":
        now = float(now or _STARTS[slot])
        rest = [v for v in _LENSES if (v > now if up else v < now)]
        return float(rest[0] if up else rest[-1]) if rest else None
    if slot in ("roughness", "metalness"):
        now = _STARTS[slot] if now is None else float(now)
        new = round(min(1.0, now + 0.2) if up else max(0.0, now - (0.2 if now > 0.25 else now / 2)), 2)
        return new if new != now else None
    if slot == "resolution":
        wide, high = now or _STARTS[slot]
        rest = [v for v in _HEIGHTS if (v > high if up else v < high)]
        if not rest:
            return None
        new = rest[0] if up else rest[-1]
        return int(round(wide * new / high / 2.0)) * 2, new
    if slot == "count" and now:
        new = max(1, int(round(now * (1.5 if up else 0.6))))
        return max(new, now + 1) if up else new if new < now else None
    return None


def _clauses(low: str, said: str) -> list:
    out, at = [], 0
    for cut in _SPLIT.finditer(said):
        out.append((said[at:cut.start()], cut.group().strip()))
        at, lead = cut.end(), cut.group().strip().lower()
        out.append((lead, None)) if lead.isalpha() else None
    out.append((said[at:], ""))
    clauses, joint = [], ""
    for piece, end in out:
        if end is None:
            joint = piece
        elif piece.strip(" '\"()"):
            clauses.append((piece.strip(" '\"()"), "?" in end, joint))
            joint = ""
    return clauses


def another_job(line: str, waiting, world) -> bool:
    """"Make the table wider" beside a camera: it names a value's word and is about the scene."""
    low = " ".join(words.norm(line).lower().split())
    if _ANOTHER.search(low):
        return True
    if waiting.action == "material":
        return False
    made = re.match(r"(?:can you |please |now )*(?:make|turn|paint) (?:the |that )?(\w+) (?:a (?:bit|little) |much |way )?(\w+)$", low)
    return bool(made) and made.group(1) not in _SMALL and any(k.path.rsplit("/", 1)[-1].lower() == made.group(1) for k in world.things)


def read(line: str, waiting, world):
    """``(kind, values, stepped)``: "yes", "no", "change", "several", "shade" or None. ``stepped``: a value is a
    step SYNAPSE worked out, so the artist sees its number first."""
    said = re.sub(r"\bdidnt\b", "didn't", words.norm(line).replace("\u2026", ". "))
    said = re.sub(r"(?i)\bwa+y+\b", "way", re.sub(r"([A-Za-z])\1{2,}", r"\1\1", said))
    said = re.sub(r"(?<![\w.])(%s) ?, ?(%s) ?, ?(%s)(?![\w.]\d)" % (NUMBER, NUMBER, NUMBER), r"\1 \2 \3", said)      # three numbers are one color
    low = said.lower()
    if not low or waiting.action not in SETUPS or waiting.asks is not None or another_job(line, waiting, world):
        return None, {}, False
    if _YES.fullmatch(low) and "?" not in low:
        return "yes", {}, False
    if _NO.fullmatch(low) and "?" not in low:
        return "no", {}, False
    if waiting.action == "light_rig":
        low_ = re.sub(r"\b(?:just|only) (?:the |a )?key(?: light)?(?: (?:and|&|\+) (?:the |a )?fill(?: light)?)?\b", "", low)
        said = re.sub(r"(?i)\b(key(?: light)?) and ((?:the |a )?fill)", r"\1 & \2", said)
    else:
        low_ = low
    if waiting.action != "light_rig" and re.search(r"\brim\b", low_) or (_LIGHT_SET if waiting.action == "light_rig" else _LIGHT).search(low_) or _FIRST.search(low_):
        return None, {}, False
    good, asked, talk = [], [], 0                 # talk: words that gave no value
    before = ""
    for piece, mark, joint in _clauses(low, said):
        bare = piece.lower()
        complaint, before = re.search(r"\b(?:too|enough|less|more)\b", before), bare
        if joint == "for" and complaint:
            continue                                # "too crowded for a tabletop"
        if _WHY.match(bare):
            continue                                # "why the ground?": a complaint, and no value
        if _QUESTION.match(_LEAD.sub("", bare)) or _QUESTION.match(bare):
            return None, {}, False
        lead = _LEAD.match(bare)
        rest = piece[lead.end():] if lead else piece
        polite = _POLITE.match(rest.lower())
        rest = rest[polite.end():] if polite else rest
        if not rest.strip(" .!"):
            continue
        if mark and not polite and len(rest.split()) > 5 and not re.search(r"\b(?:no|right|yeah|ok|okay|please)$", rest.lower()):
            return None, {}, False
        clause = _Clause(rest)
        clause.not_this = bool(_NOT_THIS.match(rest.lower()))
        _flags(clause, waiting.action)
        _numbers(clause, waiting)
        _objects(clause, waiting, world)
        _relative(clause, waiting.action)
        if _SAYS.match(rest.lower()) and clause.ways:
            clause.muddy, clause.ways = True, {}    # "it reads very flat" says how it is, not what to do
        if set(clause.exact) and set(clause.exact) <= _PLACES and good and re.match(r"(?:it|that|this)(?:'?s| is) (?:a|an|the|my|our)\b", rest.lower()) and left:
            clause.exact, clause.muddy = {}, False  # "it's a steel floor"
        if clause.exact and _MOANS.search(rest.lower()):
            clause.muddy = True                     # "red is a bit much"
        foreign = bool(_FOREIGN[waiting.action].search(rest.lower()))
        if foreign and not good:
            return None, {}, False                  # it opens on another job
        if clause.two:
            return "several", {}, False
        left = [w for w in re.findall(r"[a-z0-9_%./#']*[a-z0-9_]", clause.text.rest) if w.strip("'") not in _SMALL]
        clause.only_shade = clause.shade and not left and not foreign
        clause.muddy = clause.muddy or bool(left) or foreign or bool(_PLACES & set(clause.exact) and waiting.action != "camera" and _ON_IT.search(rest.lower()))
        talk += len(rest.split()) if left or foreign else 0
        if not clause.slots and clause.number is None:
            if _OTHER_JOB.match(rest.lower()) and (left or foreign or re.search(r"\d", rest)):
                return None, {}, False
            if not joint and (len(rest.split()) < 3 and not re.search(r"\b(?:it'?s?|that'?s?|is|are|was|i'?m?|we|not?|rest|same|this)\b", rest.lower()) and left):
                return None, {}, False              # "teal": asked for, and not understood
        elif clause.muddy or clause.not_this and bool({"subject", "look_at", "target", "camera", "object", "surface", "base_color", "engine", "name", "count"} & set(clause.exact)):
            asked.append(clause)
        else:
            good.append(clause)
    exact, ways, last = {}, {}, None
    for clause in good:
        fits = clause.slots - {"?"}
        for slot, value in clause.exact.items():
            if slot in exact and exact[slot] != value and not re.search(r"\b(?:no|wait|actually|sorry|make that|i mean|scratch)\b", low):
                return "several", {}, False
            exact[slot] = value
        for slot, way in clause.ways.items():
            slot = last if slot == "?" else slot
            if slot in ("roughness", "metalness", "focal_length", "resolution", "count"):
                ways[slot] = way
                exact.pop(slot, None) if slot == "metalness" and "?" in clause.ways else None
        last = next(iter(fits), last)
        if clause.number is not None:
            slot = next((s for s in fits if s in ("roughness", "metalness")), None) or last
            if slot not in ("roughness", "metalness"):
                return None, {}, False
            exact[slot] = clause.number
            ways.pop(slot, None)
    given = set(exact) | set(ways)
    shades = [clause for clause in asked if clause.only_shade]
    if shades and "base_color" not in given and all(clause in shades or clause.slots - {"?"} <= given for clause in asked):
        return "shade", {"base_color": shades[-1].shade}, False
    if not given or any(not clause.slots - {"?"} <= given for clause in asked):
        return None, {}, False
    if talk > (6 if given <= _PLACES else 16) or len(low.split()) > 26:
        return None, {}, False                      # a story with a value somewhere in it
    out = dict(exact)
    stepped = False
    for slot, way in ways.items():
        if slot in out:
            continue
        new = _next(slot, waiting.values.get(slot), way)
        if new is not None:
            out[slot] = new
            stepped = True
    out = {k: v for k, v in out.items() if waiting.values.get(k) != v}
    return ("change", out, stepped) if out else (None, {}, False)
