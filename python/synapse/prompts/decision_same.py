"""Which older decisions a new one may replace, when its words don't say so.

"The bot was reading like a mirror, we're going 0.45 on its shine" ends "robot roughness is locked at
0.1", and shares no word with it. Code can't be sure of that, so it doesn't decide: :func:`meant` gives the
older decisions that hold the same kind of value and could be the one that is meant, and the artist is asked.

A wrong question costs attention, a missed one lets an outdated value reach the model. So an older decision
counts when both speak of the same thing, or when the new line has words of change and nothing says that it
is about something else. Words only: the scene comes in as the names of its nodes.
"""
from __future__ import annotations

import re
from typing import Iterable, List, NamedTuple

from synapse.prompts import decision_notes as notes
from synapse.prompts.decisions import signed


class Said(NamedTuple):
    id: str
    text: str
    guards: tuple = ()              # {"node", "parm", ...} of the settings it guards


class _Value(NamedTuple):
    names: str                      # words that name the setting
    looks: str                      # words for how it looks, which count only beside words of change
    parms: str                      # plain parameter names
    low: float                      # the numbers it can have
    high: float


#: A setting has one row, so that "exposure" and "intensity", or "substeps" and "iterations", are two things.
_VALUES = {
    "exposure": _Value(r"exposure|ev|stops?(?! (?:down|motion|there|it|that|using|doing|\w+ing\b))", notes._BRIGHT + r"|" + notes._DARK + r"|bright\w*|brightness|levels?|wash\w*(?: out)?|burn\w*|clip\w*|nuclear|cook\w*", r"^exposure$", -20, 30),
    "intensity": _Value(r"intensity|multiplier|gain|strength|power", r"$^", r"^intensity$", 0, 1e6),
    "warmth": _Value(r"(?:colou?r )?temp(?:erature)?|kelvins?|\d{4,5} ?k|white balance|tungsten", r"warm\w*|cool(?:er)?|cold\w*|orange|blue\w*|icy|daylight", r"temperature$", 1000, 20000),
    "roughness": _Value(r"rough(?:ness)?|gloss(?:iness)?|shin(?:e|iness)|finish|sheen|reflections?", r"matte?|mirror\w*|shiny|glossy|polish\w*|satin|dull\w*|wet|chrome\w*|glassy|plastic\w*|beat up|worn", r"rough(?:ness)?$", 0, 1),
    "coat": _Value(r"(?:clear ?)?coat(?:ing)?|clear layer|lacquer|varnish", r"$^", r"coat(?:_weight)?$", 0, 1),
    "metal": _Value(r"metal(?:ness|lic)?", r"$^", r"^metal(?:ness|lic)?$", 0, 1),
    "lens": _Value(r"lens(?:es)?|focal\w*|\d+ ?(?:mm|mil)\b|(?<!wet )(?<!like )(?<!window )glass|(?:shoot|shot|shooting|stay|staying)(?: \w+){0,2} on (?:a|an|the) \d+|(?:were|we are|now) on (?:a|an) \d{2,3}(?! ?(?:percent|samples|frames|degrees|k\b))|lensing", r"wider|tighter|longer|telephoto|punch\w* in|fish ?eye", r"^focal(?:length)?$", 8, 1200),
    "aperture": _Value(r"f-?stop|t-?stop|f ?/? ?\d+(?:\.\d+)?|aperture|iris|dof|depth of field|wide open|stop(?:ped|ping)? (?:it |the lens )?down", r"shallow\w*|deep(?:er)? focus|mush\w*|blurr\w*|bokeh|creamy|(?:in|out of) focus", r"^fstop$", 0.5, 64),
    "focus": _Value(r"(?<!in )(?<!of )focus(?: distance)?|focal distance|focal plane|sharpness|sweet spot|sharp (?:at|on|out to|plane)|\d (?:units|meters?|metres?|m) from the (?:lens|camera)", r"$^", r"^focus(?:distance)?$", 0, 1e6),
    "samples": _Value(r"samples?|sampling|spp|rays?(?: per pixel| ?/ ?px)?|noise budget|noise level", r"nois\w*|grain\w*|clean\w*|crunchy|fizz\w*", r"^(?:samplesperpixel|pathtracedsamples|samples|spp)$", 1, 100000),
    "size": _Value(r"resolution|res|frame size|\d{3,4}p|[248]k|uhd|hd|\d{3,5} ?(?:x|by) ?\d{3,5}|\d{3,5} (?:px |pixels )?(?:wide|across|tall|high)|half res|full res|deliverables?", r"$^", r"^res(?:olution)?[xy12]?$", 2, 20000),
    "width": _Value(r"(?:delivery|render|frame|image|picture|output) width|\d{3,5} ?(?:px |pixels )?(?:wide|across)", r"$^", r"^res(?:olution)?[x1]$", 64, 20000),
    "height": _Value(r"(?:delivery|render|frame|image|picture|output) height|\d{3,5} ?(?:px |pixels |lines )?(?:tall|high)", r"$^", r"^res(?:olution)?[y2]$", 64, 20000),
    "voxels": _Value(r"voxels?(?: size)?|division size|div ?size|grid (?:size|res|cells?)|res|resolution", r"chunky|blobby|lumpy", r"^(?:divsize|voxelsize|particlesep)$", 0, 10),
    "amount": _Value(r"p(?:oi)?n?ts?|copies|counts?|instances|density|how many", r"dense|denser|sparse\w*|thin\w*|busy|busier|crowded|empty|packed|too many|fewer|thick\w*|scatter\w*", r"^(?:npts|npoints|count|ncy)$", 1, 1e9),
    "seed": _Value(r"seed", r"layout|arrangement|pattern|re-?shuffl\w*|shuffl\w*", r"seed$", 0, 1e9),
    "substeps": _Value(r"sub ?-?steps?|(?:slices|steps|solves) (?:per|a|each) frame|time slic\w+", r"$^", r"substeps$", 1, 1000),
    "iterations": _Value(r"iterations?|iters?|niter|(?:constraint|solver|relaxation) passes|\d+ passes", r"stretchy|stiff\w*|rubbery", r"^niter$", 1, 100000),
    "start": _Value(r"start\w*|first frame|from frame|begins?|pre-?roll|\d{2,} ?(?:thru|through|to|till|until|-) ?\d{2,}", r"$^", r"^(?:f1|startframe)$", -10000, 1e6),
    "end": _Value(r"end\w*(?! up)|last frame|(?:to frame|(?:thru|through|till|until|up to)(?: frame)?) \d{2,}|range|out ?point|tail|(?:runs?|goes|bakes?) (?:all the way )?(?:out )?(?:to|at) \d{2,}|\d{2,} ?(?:thru|through|to|till|until|-) ?\d{2,}", r"trimm?\w*|cut|extend\w*|longer|shorter", r"^(?:f2|endframe)$", 1, 1e6),
    "engine": _Value(r"xpu|cpu|gpu|graphics card|processor|engine", r"$^", r"^engine$", 0, -1),
    "motion blur": _Value(r"motion ?blur|mblur|mo ?blur|shutter|blur on (?:moving|fast)\w*", r"smear\w*|streak\w*", r"^(?:enablemblur|motionblur|mblur|shutter\w*)$", 0, 2),
    "denoiser": _Value(r"denois\w*|(?:noise )?clean-?up(?: filter)?", r"$^", r"^(?:enable)?denoise\w*$", 0, 1),
    "scale": _Value(r"scaled?|\d+(?:\.\d+)?x|uniform|(?:original|full|life) ?size|shrink|shrunk|enlarge", r"bigger|smaller|huge|tiny|giant", r"^(?:uniform)?scale[xyz]?$", 0, 1e4),
    "place x": _Value(r"tx|(?<!\d )x(?! \d{3})|sideways|(?:screen|camera) (?:left|right)", r"$^", r"^tx$", -1e6, 1e6),
    "place y": _Value(r"ty|y|off the (?:ground|floor|deck)|hovers?|floats?|units? up", r"$^", r"^ty$", -1e6, 1e6),
    "place z": _Value(r"tz|z|depth(?! of field)|deeper|(?:push|pushed|shove|move|moved) (?:it )?back", r"$^", r"^tz$", -1e6, 1e6),
    "turn": _Value(r"r[xyz]|rotat\w*|turned|swivel\w*|heading|facing|spin|spun|yaw|degrees?|deg", r"$^", r"^r[xyz]$", -3600, 3600),
    "color": _Value(r"colou?rs?|hue|tint\w*|" + "|".join(w for w in notes._HUES if w not in ("warm", "cool", "cold", "icy", "chrome", "plain", "neutral")), r"$^", r"color[rgb]?$", 0, -1),
    "map": _Value(r"hdri?|texture|env ?map", r"$^", r"^(?:texture_?file|env_?map|file)$", 0, -1),
}
_VALUES = {name: v._replace(names=r"\b(?:%s)\b" % v.names, looks=r"\b(?:%s)\b" % v.looks) for name, v in _VALUES.items()}

#: The decision came to be otherwise: it says so, or says what was wrong with how it was.
_CHANGE = re.compile(
    r"\b(?:now|from (?:now|here|today|this point) on|going forward|as of|starting today|till further notice|until further notice|instead|no longer|any ?more|actually|on second thought|"
    r"changed?|changing|replac\w*|swap\w*|switch\w*|scrap\w*|forget|ditch\w*|drop\w*|bump\w*|knock\w*|pull\w*|push\w*|raise\w*|lower\w*|thin\w*|trim\w*|cut|bring|brought|nudg\w*|crank\w*|dial\w*|dim|dimmed|open up|"
    r"(?<!never )(?<!ever )(?<!nothing )(?<!light )(?<!one )goes|going|went|gone|moves?|moving|moved|down to|up to|back to|got|still|today|new|latest|revis\w*|update\w*|was|were|wasnt|werent|felt|looked|read|reads as|too|\w+ier|more|less|should (?:look|read|feel|be)|"
    r"wants?|wanted|asked for|only needs?|settling on|landed on|lets|make it|over)\b")
#: "Never above 6", "at least 128": it leaves room, so another number beside it can hold too.
_LIMIT = re.compile(r"\b(?:never|no \w+er than|max(?:imum|es)?|min(?:imum)?|at most|at least|cap(?:s|ped)?|limit(?:s|ed)?|ceiling|(?:under|below|above|over|past|beyond) (?:exposure |roughness |intensity )?(?:-?\d\S*|the|that)|between|or (?:below|above|under|over|larger|smaller|bigger)|no (?:more|less|higher|lower|brighter|darker) than|or (?:less|more|lower|higher))\b")
#: It is about a part of the time or one case, or one thing beside the rest: "for the turntable", "except the hero".
_ASIDE = re.compile(r"\b(?:except|only (?:for|on|in)|just for|for (?:the )?(?:previews?|playblasts?|tests?|turntables?|dailies|drafts?|proxy|proxies|flipbooks?|lookdev|wedges?|now)|"
                    r"on (?:previews?|playblasts?|tests?|turntables?|drafts?)|temp(?:orary|orarily)|while (?:we|i|they|[a-z]+ing)|until (?!further|otherwise)|when(?:ever)?|if|unless)\b")
_MAIN = re.compile(r"\bthe main\b(?! (?:cam\w*|char\w*|asset|render|pass|shot|output))")
_NUMBER = re.compile(r"(?<![\w.])-?(?:\d+(?:\.\d+)?|\.\d+)(?=$|[^\w.]|\.(?!\d)|mm|k\b|x\b|px|pts|spp|p\b|f\b|x\d)|(?<=\bf)\d+(?:\.\d+)?")
#: Numbers that name something, or count time: "sh040", "v3", "2 days", "take 5".
_NO_VALUE = re.compile(r"\b(?:v|sh|sq|sc|shot|scene|seq|sequence|take|day|version|houdini|cam|camera|light|pass|round) ?_?#?\d+\w*|\b\d (?:render )?passes\b|\b\d+ (?:lights?|cameras?|days?|weeks?|shots?|people|hours?|hrs?|minutes?|mins?|times(?! (?:original|its|the|as|bigger|smaller|larger))|notes?)\b|\b\d+(?:am|pm)\b")

#: Settings without a row above. A line about one of these ends no decision about another: "the key gets a softer shadow, angle 3".
_ELSE = re.compile(r"\b(?:angle|cone|spread|breathing|flares?|distortion|vignett\w*|penumbra|shadows?|falloff|diffuse|bounces|dissipat\w*|buoyan\w*|turbulen\w*|disturb\w*|shredd\w*|cooling|combustion|gravity|wind|drag|mass|friction|thickness|bend\w*|stretch stiffness|damping|"
                   r"opacity|transmission|ior|subsurface|sss|bump|displace\w*|normals?|emission|glow|grade|comp|gamma|lut|crop|letterbox|bit depth|frame ?rate|fps|speed)\b")
#: Another one of its kind, a part of it, or one case: what was decided for the thing itself still holds.
_BESIDE = re.compile(
    r"\bnot (?:on |for |in )?(?:the |our )?(?:whole|entire|rest|usual|regular|normal)\b|\b[b-d][ -]?cam(?:era)?s?\b|\bcam(?:era)? [b-d]\b"
    r"|\b(?:second|third|2nd|3rd|extra|another|additional|separate|spare) (?!thoughts?|takes?|pass|versions?|days?|rounds?|notes?|looks?|times?|weeks?|half|opinion|(?:one|two|three|\d+) )[a-z]"
    r"|\badd(?:ed|ing) (?:a|an|one|some)\b|\bwe add\b|\ba new [a-z]+(?: [a-z]+)? (?:goes|comes|gets|sits|is)\b|\btheres (?:now |also )?(?:a|an|another)\b|\bnot the main\b|\bseparate from\b"
    r"|\b(?:patch|patches|corner|strip|section|area|spot|edge|tip) (?:of|on|by|near|under)\b|\b(?:the )?rest (?:is |stays? |of it |of them )?(?:as is|as it is|the same|unchanged|stays?|holds?)\b"
    r"|\b(?:its own|alone|one more (?!stops?|notch|step|time)|just (?:those|these|this one)|(?!final|new|latest|this|current|approved|same)[a-z]+ version|only the [a-z ]{3,24}?(?:take|shot|cut|version|pass)|frames? \d+ (?:to|-|through|thru) \d+(?=,| only)|also (?:have )?an?|(?:background|foreground) (?!soft\w*|blur\w*|sharp|crisp|to|is|out|in|stays?|more|less|goes|has)[a-z]+|still for|still frame|for the pitch|poster|on top of|(?:just|only) that one|cluster|(?:turn|lookdev )arounds?|playback|playbar|viewport|timeline|breathing|turntables?|previews?|playblasts?|thumbnails?|proxies|drafts?|wedges?|witness cam\w*|fallback|exception|special case|duplicate|(?:matte|holdout|utility|id|crypto\w*) pass)\b"
    r"|\b(?:for|on|in) (?:the |our |this |that )?(?:[\w-]+ ){1,3}only\b|\b(?:cam|camera|version|variant|shot|pass) only\b|\bfor the (?:[\w-]+ )?(?:version|variant|alt|option)\b"
    r"|\b(?:on|in|for) the (?!whole|entire|next|rest|final|same|main|hero)[a-z]+ (?:shots?|sequence|scene|reel)\b|\bstays? (?:how|as) (?:it is|they are)\b")
#: "The visor on the bot", "nail heads on the box": a part, unless the first word is a setting or a look.
_PART_OF = re.compile(r"\b([a-z]{3,}) (?:on|of|by|along|around|under) (?:the|our) ([a-z]+(?: [a-z]+)?)\b")
_ON_IT = frozenset("noise glare hotspot hotspots glint glints detail look light value number setting level spec highlight highlights blur everything more less rest top front back side middle whatsoever at all passes pass layer coat coats".split())
#: What a line says it is about, when that word is no thing we know: "the barrel gets 0.2", "give the bounce card 1.5".
_ABOUT = re.compile(r"(?:^|[,.;:] ?|\b(?:rule|that|just|only|give|gives|gave|switch|switched|set|put|make|made|for|on|now|on,) )(?:the|a|an|our|his|her|its) ((?:[a-z][\w-]* ){1,4})")
_VERBS = frozenset("a an the gets get got goes go is are was sits sit stays stay needs need wants takes take carries carry has uses lives reads read runs run looks look feels feel should will has have to at from on in with for of by and still now".split())
#: Words that name no thing of their own.
_NO_THING = frozenset("""face faces shot shots frame image picture look noise sim sims simulation bake bakes edit cut farm background foreground bg fg whole number budget guy fella dude boy buddy beast monster man
    thing stuff side base main hero big small little whole new old final current latest official wooden metal tin shiny deliverable delivery studio budget schedule network subject talent hero tail layout range spacing setup
    rig mood look scene vibe feel contrast ratio balance""".split())

#: The thing itself, said with one more word.
_OF_IT = frozenset("material shader surface skin shell body paint sim solve solver render light lamp value number level prop model asset geo mesh machine friend mark spot position size".split())
_KIND_OF = frozenset("specular spec base diffuse overall total uniform pixel render frame focal depth clear motion color colour division constraint solver samples sample".split())
_SETTING = re.compile("|".join(p for v in _VALUES.values() for p in (v.names, v.looks) if "$^" not in p))

#: Another name for a light or the robot, beyond decision_notes' own.
_CALLED = tuple((re.compile(a), b) for a, b in (
    (r"\b(?:main|hero|principal|key)[ -](?:lamp|light|source)s?\b", "key"), (r"\b(?:lift|fill|bounce)(?:[ -]side)?[ -](?:lamp|light)s?\b", "fill"),
    (r"\bsecondary (?:lamp|light)s?\b|\b(?:shadow|soft|bounce)[ -]side(?:[ -](?:lamp|light)s?)?\b", "fill"),
    (r"\b(?:back|edge|hair|rim|kicker)[ -]?(?:lamp|light)s?\b|\bhalo\b", "rim"), (r"\b(?:tin|metal|steel|iron) (?:guy|man|fella|dude|boy)s?\b", "robot")))
_DIGITS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
_DIGITS.update(zip("twenty thirty forty fifty sixty seventy eighty ninety".split(), range(20, 100, 10)))
_WRITTEN = re.compile(r"\bthree quarters\b|\b(?P<n>%s)(?P<half> and a half)?\b|\bone and a half\b" % "|".join(w for w in _DIGITS if w != "one") + r"|(?<=\bat )one\b|(?<=\bto )one\b|\bhalf a (?=unit|stop)|\b(?:a )?quarter (?=of|unit|stop)")


def _digits(low: str) -> str:
    """Numbers in words, as digits: "two and a half stops", "sixty percent", "at one"."""
    def one(hit):
        if hit.group("n"):
            return "%g" % (_DIGITS[hit.group("n")] + (.5 if hit.group("half") else 0))
        return {"one": "1", "one and a half": "1.5", "three quarters": "0.75"}.get(hit.group(), "0.5 " if hit.group().startswith("half") else "0.25 ")
    return re.sub(r"(\d+(?:\.\d+)?) ?(?:percent\b|%)", lambda m: "%g percent" % (float(m.group(1)) / 100), _WRITTEN.sub(one, low))


#: They have a place each, so the thing has to be the same.
_OF_A_THING = frozenset(("place x", "place y", "place z", "turn", "scale"))

#: Not a thing in the scene that a value belongs to: there is one, or it says only what kind of thing it is.
_NOBODY = frozenset(("light", "render", "camera", "cache", "scatter"))
_LIGHTS = frozenset(("key", "fill", "rim", "sky", "sun", "lamp", "light"))
_OF_A_LIGHT, _OF_THE_CAMERA = frozenset(("exposure", "intensity", "warmth")), frozenset(("lens", "aperture", "focus"))
_OF_THE_RENDER = frozenset(("samples", "size", "width", "height", "engine", "motion blur", "denoiser"))


_NONE_ON_IT = re.compile(r"\b(?:no|without(?: any)?|zero) (?:clear ?)?(?:coat|lacquer|varnish)\b")


#: Only where it is: "rocks near the crate".
_BY_IT = re.compile(r"\b(?:near|beside|next to|behind|in front of|away from) (?:the|our) [a-z]+")


class _Read:
    """What one decision is about."""

    def __init__(self, said: Said, known: "set | None" = None):
        low = notes._plain_words(said.text)
        for name, plain in _CALLED:
            low = name.sub(plain, low)
        low = signed(_digits(_MAIN.sub("the key", low)))
        self.low, self.id = low, said.id
        words = _NO_VALUE.sub(" ", low)
        self.numbers = {float(n) for n in _NUMBER.findall(words)} or ({0.0} if _NONE_ON_IT.search(words) else set())
        self.named = {k for k, v in _VALUES.items() if re.search(v.names, words)}
        parms = [_plain(str(t.get("parm") or "")) for t in said.guards]
        self.named = self.named or {k for k, v in _VALUES.items() if any(re.search(v.parms, p) for p in parms)}
        self.looks = {k for k, v in _VALUES.items() if re.search(v.looks, words)}
        if "warmth" in self.looks and any(n >= 1000 for n in self.numbers):
            self.named |= {"warmth"}                    # "drops to 5 and warms to 4000"
        things = notes._things(_BY_IT.sub(" ", low))
        nodes = set().union(*(notes._called({"node": t["node"]})[0] for t in said.guards if t.get("node"))) if said.guards else set()
        self.things = (things & (notes._KNOWN | (known or set())) | nodes) - _NOBODY
        self.generic = things & _NOBODY
        self.elsewhere = bool(_ELSE.search(words)) and not self.named
        self.unknown = _unknown(low, known or set(), bool(self.things))
        if self.named == {"aperture"} and self.things & _LIGHTS:
            self.named = {"exposure"}                   # "the sky is half a stop down"
        if self.named == {"lens"} and "aperture" in self.looks and self.numbers and max(self.numbers) < 8:
            self.named = {"aperture"}                   # "2.0 on the lens, shallow is the style"
        if self.named == {"map"} and self.numbers:
            self.named = set()                          # "the hdri is washing everything, 0.2 is plenty"
        if "turn" in self.named and re.search(r"\b(?:in|on|around|about) [xyz]\b", words):
            self.named -= {"place x", "place y", "place z"}         # "turned 25 in y"
        if self.unknown == "part" and self.named and self.named <= _OF_THE_CAMERA | _OF_THE_RENDER:
            self.unknown = ""                           # "the eyes of the robot have to be crisp, focus is 2.9"
        if self.named & {"width", "height"}:
            self.named -= {"size"}                      # "the resolution is 1920 wide"
        if "size" in self.named:
            self.named |= {"width", "height"}
        if not self.named and not self.elsewhere and (self.things or self.generic) & _LIGHTS and self.numbers and "warmth" not in self.looks:
            self.named = {"warmth" if max(self.numbers) >= 1000 else "exposure"}        # "the fill goes to 2.5"
        if not self.named | self.looks and "camera" in self.generic and any(10 <= n <= 300 and n == int(n) for n in self.numbers):
            self.named = {"lens"}                                       # "35 on the camera now"
        if "voxels" in self.named and "size" in self.named:             # "res" is a picture's or a simulation's
            self.named -= {"size"} if self.things & {"smoke", "fire", "cloth", "water"} else {"voxels"}

    def fits(self, kind: str) -> bool:
        value = _VALUES[kind]
        return any(value.low <= n <= value.high for n in self.numbers)


def _unknown(low: str, known: set, part_only: bool = False) -> str:
    """The line says what it is about, and that is nothing we know, or a part of a thing: "the crate's corner brackets"."""
    for hit in _PART_OF.finditer(low):
        word, things = hit.group(1), hit.group(2).split()
        if any(t in notes._ONE or t in known for t in things) and not any(w in some for w in (word, word.rstrip("s")) for some in (notes._ONE, notes._WORK, known, _ON_IT, _OF_IT, _NO_THING, _VERBS)) \
                and not _SETTING.search(word) and not _CHANGE.search(word) and not word.endswith(("ing", "ed")):
            return "part"
    for hit in _ABOUT.finditer(low):
        noun = []
        for word in hit.group(1).split():
            if word in _VERBS:
                break
            noun.append(word.rstrip("s") if len(word) > 3 and not word.endswith("ss") else word)
        if len(noun) > 1 and _SETTING.search(noun[-1]) and noun[-2] not in _KIND_OF:
            noun.pop()                                  # "the barrel's roughness"
        while len(noun) > 1 and noun[-1] in _OF_IT and noun[-2] not in notes._ONE:
            noun.pop()                                  # "the barrel prop"
        head = noun[-1] if noun else ""
        ends = low[hit.end():].split()[:1] if len(noun) == len(hit.group(1).split()) else hit.group(1).split()[len(noun):len(noun) + 1]
        part = len(noun) > 1 and ends and ends[0] in _VERBS and any(w in notes._ONE or w in known for w in noun[:-1]) and head not in notes._ONE and head not in known \
            and head not in _NO_THING and head not in notes._WORK and head not in _OF_IT and not head[0].isdigit() and not _CHANGE.search(head) and not _SETTING.search(head)
        if part:
            return "part"
        if head and not part_only and not any(w in notes._ONE or w in known for w in noun) and head not in _NO_THING and head not in _OF_IT and head not in notes._WORK and not head[0].isdigit() \
                and not _CHANGE.search(head) and not _SETTING.search(head):
            return "unknown"
    return ""


def several(text: str) -> bool:
    """The line gives values for more than one setting: "50mm at f/2"."""
    named = _Read(Said("", text)).named
    return len(named - {"size", "width", "height"}) + bool(named & {"size", "width", "height"}) > 1


def about_another(text: str) -> bool:
    """The line is about another one, a part, or one case only, so no decision about the thing itself ends."""
    return bool(_BESIDE.search(notes._plain_words(text)))


def _plain(parm: str) -> str:
    from synapse.server.decision_guard import _plain as plain
    return plain(parm).lower()


def _same_kind(new: _Read, old: _Read, same_thing: bool) -> bool:
    kinds = old.named or old.looks
    if new.named:
        return bool(new.named & kinds)
    if new.looks & kinds:
        return True
    # "The bot goes to 0.45": no word for the setting, and a number that the older one's could be.
    return same_thing and not new.looks and any(new.fits(k) for k in kinds)


def _one_case(low: str) -> bool:
    """What went before doesn't count: "xpu now, cpu was too slow for dailies"."""
    return any(_ASIDE.search(c) for c in re.split(r"[,;:](?!\d)", low) if not re.search(r"\b(?:was|were|too|kept)\b", c))


def _another_thing(new: _Read, old: _Read, kinds: set) -> bool:
    """Both say what they are about, and it isn't the same."""
    if new.things & old.things:
        return False
    if kinds and kinds <= _OF_THE_CAMERA | _OF_THE_RENDER:
        return False                                    # there is one of it: "noise on the robot, 320 samples now"
    if new.things and old.things:
        return True
    lights = kinds <= _OF_A_LIGHT and bool(kinds)
    return lights and any(a.things and not a.things & _LIGHTS for a in (new, old) if a.things)


def _another_engine(new: _Read, old: _Read) -> bool:
    """"Renders go through the cpu" and "lean on the graphics card: xpu"."""
    first, second = (set(re.findall(r"\b(?:xpu|cpu|processor)\b", re.sub(r"graphics card|\bgpu\b", "xpu", one.low.replace("processor", "cpu")))) for one in (new, old))
    return bool(first - second) and bool(second)


_OFF = re.compile(r"\b(?:off|no|none|without|never|disabled?|raw|crisp|skip|zero)\b")


def _another_way(new: _Read, old: _Read) -> bool:
    """A switch, on in one and off in the other."""
    switch = (new.named | new.looks) & (old.named | old.looks) & {"motion blur", "denoiser"}
    return bool(switch) and bool(_OFF.search(new.low)) != bool(_OFF.search(old.low))


_BETWEEN = re.compile(r"\bbetween (-?[\d.]*\d) ?(?:mm )?and (-?[\d.]*\d)")
_OR_MORE = re.compile(r"(-?[\d.]*\d) ?(?:mm|k|samples)? ?(?:or|and) (more|larger|bigger|higher|above|over|up|less|smaller|lower|below|under)\b")


_NOTHING_PAST = re.compile(r"\b(?:no|nothing|never|nobody|none|not|dont|cant)\b[^,;]*?\b(under|below|over|above|past|beyond) (?:[a-z]+ ){0,2}(-?[\d.]*\d)")
_AT_MOST = re.compile(r"\b(?:under|below|at most|(?:no|never) (?:more|higher|brighter|coarser|longer|wider) than|(?:max|maximum|cap|capped|ceiling|limit)(?: \w+){0,2}?(?: of| at| is)?|(?:never|not) (?:go |goes |be |gets? )?(?:above|over|past|exceed\w*)) (-?[\d.]*\d)")
_AT_LEAST = re.compile(r"\b(?:at least|(?:no|never) (?:less|lower|darker|finer|fewer|shorter|tighter) than|(?:min|minimum)(?: \w+){0,2}?(?: of| at| is)?|(?:never|not) (?:go |goes |be |gets? |drop\w* )?(?:below|under)) (-?[\d.]*\d)")


def _within(new: _Read, old: _Read) -> bool:
    """One is a limit, and the other's number keeps to it: "no light goes above 8", "the sun is at 2 now"."""
    for one, other in ((old, new), (new, old)):
        span = _BETWEEN.search(one.low)
        if span and other.numbers and not _BETWEEN.search(other.low):
            low, high = sorted(map(float, span.groups()))
            return all(low <= n <= high for n in other.numbers)
        least = _OR_MORE.search(one.low)
        if least and other.numbers and not _LIMIT.search(other.low):
            up = least.group(2) in ("more", "larger", "bigger", "higher", "above", "over", "up")
            return all(n >= float(least.group(1)) if up else n <= float(least.group(1)) for n in other.numbers)
        ruled = _NOTHING_PAST.search(one.low)
        if ruled and other.numbers and not _LIMIT.search(other.low):
            up = ruled.group(1) in ("under", "below")
            return all(n >= float(ruled.group(2)) if up else n <= float(ruled.group(2)) for n in other.numbers)
        for words, up in ((_AT_LEAST, True), (_AT_MOST, False)):
            hit = words.search(one.low)
            if hit and other.numbers and not _LIMIT.search(other.low):
                return all(n >= float(hit.group(1)) if up else n <= float(hit.group(1)) for n in other.numbers)
        limit = notes._limit(one.low, True, "") if _LIMIT.search(one.low) and not _LIMIT.search(other.low) else None
        if limit and limit[0] and other.numbers:
            side, value = limit
            return all(n <= value if side > 0 else n >= value for n in other.numbers)
    return False


def _numbered_apart(new: Said, old: Said) -> bool:
    """The two name and guard nodes that only a number tells apart: key1 and key2, spot_01 and spot_02."""
    one, other = ({t["node"] for t in said.guards if t.get("node") and t["node"].rsplit("/", 1)[-1].lower() in said.text.lower()} for said in (new, old))
    return bool(one and other) and not one & other and len({re.sub(r"_?\d+$", "", node) for node in one | other}) == 1


def meant(new: Said, older: Iterable[Said], scene: Iterable[str] = ()) -> List[str]:
    """The ids of the ``older`` standing decisions that ``new`` may replace, in their order. Empty: none could be
    meant. ``scene``: what the scene's nodes are called, so that "the floor" isn't taken for the robot."""
    older = [o for o in older if o.id != new.id]
    if not older:
        return []
    known = set(scene)
    line, which = _Read(new, known), numbered(new.text)
    change = bool(_CHANGE.search(line.low))
    if _one_case(line.low) or _BESIDE.search(line.low) or line.elsewhere or line.unknown == "part" or not (line.named or line.looks or line.numbers):
        return []
    sure, maybe = [], []
    for said in older:
        old = _Read(said, known)
        if numbered(said.text) != which or _numbered_apart(new, said):
            continue
        kinds = (line.named or line.looks) & (old.named or old.looks)
        # There is one lens and one sample count: "lens is 35" is about the one that was decided.
        same = bool(line.things & old.things) or bool(line.named & old.named & (_OF_THE_CAMERA | _OF_THE_RENDER | {"start", "end"}))
        if not _same_kind(line, old, same) or _another_thing(line, old, kinds or old.named):
            continue
        if line.unknown and not kinds & (_OF_THE_CAMERA | _OF_THE_RENDER):
            continue
        other = _another_engine(line, old) or _another_way(line, old)
        if kinds and line.numbers and not other and "percent" not in line.low and not any(
                line.fits(k) or _VALUES[k].low > _VALUES[k].high for k in kinds):
            continue                                    # "the fog density is 0.2 now" is no number of rocks
        if line.numbers and line.numbers == old.numbers or not line.numbers and not (change or other):
            continue                                    # it says the same again
        if not line.numbers and not other and not line.looks & (old.named | old.looks):
            continue                                    # "no more depth of field changes without a yes": no value in it
        if not same and (kinds & _OF_A_THING or not line.numbers and not other):
            continue
        if not change and not other and (not same or not line.named | line.looks or _LIMIT.search(line.low) or _LIMIT.search(old.low)):
            continue                                    # two rules that can both hold
        if _within(line, old):
            continue
        (sure if same else maybe).append(said.id)
    return sure or maybe


#: Words that change nothing about what is decided.
_FILLER = frozenset("""we ve were re im its thats settled settling landed sticking stick call calls called final canon official officially happy sign signed approved approves locked lock remember rule note standing decision decided
    exactly flat across forward going been say says said ask asked asks wanted picked chose chosen choose pick went replaces replace replacing instead rather no yes per request by us him her them guys everyone everybody whole""".split())


#: With these alone, a line about the same setting is a new value for it. Any other word, and the artist is asked.
_PLAIN = _FILLER | notes._WORK - frozenset("also have even one ones other old whole part side only just project film job another except unless if while when whatever between across through around first last next day days week weeks".split())


#: How much, not where to: "the key drops 2 stops", "pull 2 out of the key", "another 2 up". "Drops to 2" gives the value.
_AMOUNT = re.compile(
    r"\b(?:by|another|los(?:e|es|ing|t)|gain\w*|add(?:s|ed|ing)?|shav\w*|pull\w*|tak(?:e|es|ing)|took|knock\w*|drop\w*|bump\w*|rais\w*|lower\w*|lift\w*|push\w*|nudg\w*|trim\w*|cut\w*|(?:up|down)) "
    r"(?:(?!to\b|at\b|is\b|its\b|are\b|exposure\b|now\b)[a-z]+ ){0,3}?(?:\d+(?:\.\d+)?|\.\d+)(?![\w.]*\d)"
    r"|(?<!\bto )(?<!\bat )(?<![\w.-])-?(?:\d+(?:\.\d+)?|\.\d+) (?:(?:full )?(?:stops?|ev|units?|points?|k|kelvin|samples|mm) )?"
    r"(?:up|down|over(?! (?:the|a|an|our)\b)|out of|off(?! the\b)|more|less|hotter|brighter|dimmer|darker|lower|higher|warmer|cooler|wider|tighter|longer|rougher|smoother|bigger|smaller)\b")


def by_amount(text: str) -> set:
    """The numbers that say by how much in a line, so that none of them is a value to guard. A value beside
    them still is one: "the key stays at 5.5, the client pushed it 1 stop"."""
    low = _digits(notes._plain_words(text))
    return {abs(float(n)) for hit in _AMOUNT.finditer(low) for n in _NUMBER.findall(hit.group())}


_NUMBERED = re.compile(r"\b([a-z]+) (?:number |no |#)?([2-9]|two|three)(?= (?:stays?|is|gets?|goes|sits?|holds?|has|takes?|runs?|lives?|material|light|lamp|at)\b.*\d| (?:%s).*\d)"
                       % "|".join(v.names for v in _VALUES.values()))


def numbered(text: str) -> set:
    """The things that a line tells apart by a number: "key 2 stays at 3" isn't about the key."""
    return {notes._ONE[w] + " " + str(_DIGITS.get(n, n)) for w, n in _NUMBERED.findall(notes._plain_words(text)) if w in notes._ONE}


def _but_for_its_numbers(text: str) -> str:
    return " ".join(_NUMBER.sub(" ", _digits(notes._plain_words(text))).split())


def called(guards: Iterable[dict]) -> set:
    """The words in the names of these settings' nodes."""
    return {w for t in guards if t.get("node") for w in notes._called({"node": t["node"]})[0]}


def ends(new: str, old: str, scene: Iterable[str] = ()) -> "bool | None":
    """What to make of a new decision that is about the very setting of an ``old`` one. True: it takes its place. None:
    ask, since a word in it could make it about something else. False: both hold."""
    from synapse.memory.decision_links import _places
    known, here, there = set(scene), _places(new), _places(old)
    if numbered(new) != numbered(old) or here and there and here != there:
        return False                                    # "key 2 stays at 3" beside "the key stays at 5.5"
    if by_amount(new) or here != there:
        return None
    line, before = _Read(Said("", new), known), _Read(Said("", old), known)
    if line.numbers and before.numbers and _but_for_its_numbers(new) == _but_for_its_numbers(old):
        return True                                     # the same words with another number, about a part of it too
    if about_another(new) or _one_case(line.low) or line.elsewhere or line.unknown or _within(line, before):
        return False
    if line.named and before.named and not line.named & before.named:
        return False                                    # "scatter rocks with seed 12" beside "rock count 650"
    if line.numbers and line.numbers == before.numbers:
        return True                                     # the same again: the newer record stands for both
    if before.numbers and not line.numbers:
        return None if line.looks else False
    if _LIMIT.search(line.low) or _LIMIT.search(before.low):
        return None
    said = " ".join(c for c in re.split(r"[;:]|, |\b(?:because|since|as the|so that|but)\b", line.low) if not re.search(r"\b(?:was|were|too)\b", c) or _NUMBER.search(c))
    told = set(re.findall(r"[a-z]{2,}", _CHANGE.sub(" ", _SETTING.sub(" ", said)))) - set(re.findall(r"[a-z]{2,}", before.low))
    odd = {w for w in told if w not in _PLAIN and notes._ONE.get(w, notes._ONE.get(w.rstrip("s"))) not in before.things | before.generic and w not in known}
    return None if odd else True


#: "0.1 or 0.5": two numbers, and the artist hasn't said which.
_EITHER = re.compile(r"\d ?(?:[a-z]+ )?or (?:[a-z]+ ){0,2}?-?\.?\d")


def value_for(new: str, old: str, guards: Iterable[dict]) -> "list[dict]":
    """The setting that ``old`` guards with the number that ``new`` gives, once the artist said that it replaces
    it. Empty unless that is beyond doubt: one setting, one new number, and no amount like "by 2"."""
    from synapse.prompts.decision_uses import _BY_AMOUNT
    guards = list(guards)
    if len(guards) != 1 or not isinstance(guards[0].get("value"), (int, float)) or isinstance(guards[0]["value"], bool):
        return []
    line, before = _Read(Said("", new)), _Read(Said("", old))
    left = line.numbers - before.numbers
    kind = next((k for k, v in _VALUES.items() if re.search(v.parms, _plain(guards[0]["parm"]))), None)
    if len(left) != 1 or kind is None or _EITHER.search(line.low) or not _VALUES[kind].low <= min(left) <= _VALUES[kind].high or _LIMIT.search(line.low) \
            or by_amount(new) or re.search(r"\b(?:by|half|twice|double|percent)\b", line.low) or _BY_AMOUNT.search(re.sub(r"\b(?:to|at) -?[\d.]+|\blower (?=the |our |it )", "", line.low)):
        return []
    return [{"node": guards[0]["node"], "parm": guards[0]["parm"], "value": min(left)}]
