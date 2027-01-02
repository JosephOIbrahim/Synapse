"""Which change clearly breaks a decision that names no node.

Such a decision guards nothing by itself (server/decision_guard.py). ``breaks`` reads its words, and
is strict, because a "yes" stops the change and asks the artist: only a number or a choice that the
decision gives for that very setting of that very thing counts. "The box never goes shiny" does not.

Words and values only: no scene, no store, no model.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, NamedTuple, Optional

from synapse.prompts.decisions import fold


class _Kind(NamedTuple):
    parms: "re.Pattern[str]"    # plain parameter names
    names: str                  # words for the setting itself
    up: str                     # words for more of it
    down: str                   # words for less of it
    flips: bool = False         # a higher value is less of it


def _k(parms, names, up, down, flips=False):
    return _Kind(re.compile(parms), names, up, down, flips)


_BRIGHT = r"bright\w*|hot|hotter|hottest|blown(?: out)?|blow\w* out|punch\w*|strong\w*|pop\w*|intense|overexposed|glar\w+|high key|light up|lift\w*|overpower\w*|compet\w+|fight\w*|dominat\w+|harsh\w*|raised?|boost\w*|crank\w*|fill\w* (?:in|up)|start lighting"
_DARK = r"dark\w*|dim\w*|mood\w*|gloom\w*|low key|soft|softer|subtle|weak\w*|faint\w*|quiet\w*|underexposed|murky|low|lower\w*|gentle|recessive|underlit|barely there"
_KINDS: Dict[str, _Kind] = {
    "shine": _k(r"^(?:specular_|diffuse_)?rough(?:ness)?$", r"rough(?:ness)?|finish|sheen|reflect\w*|spec(?:ular)?|highlights?",
                r"shin\w*|gloss\w*|polish\w*|slick\w*|wet\w*|mirror\w*|reflective|sleek|lacquer\w*|varnish\w*|smooth\w*|waxy|glassy|buffed|gleam\w*|chrom\w+",
                r"matte?|flat|dull\w*|dry|dusty|chalky|rough\w*|satin|brushed|worn|weathered|unpolished|powdery", True),
    "coat": _k(r"^(?:coat|clearcoat|specular|sheen)(?:_weight)?$", r"coat(?:ing)?|clear ?coat|lacquer|varnish",
               r"shin\w*|gloss\w*|polish\w*|slick\w*|wet\w*|lacquer\w*|varnish\w*|clear ?coat\w*|coat\w*", r"matte?|flat|dull\w*|dry|dusty|chalky|bare|raw|uncoated"),
    "metal": _k(r"^metal(?:ness|lic)?$", r"metalness", r"metal(?:lic)?|chrom\w+|steel|iron|alumini?um|copper|brass|bronze", r"plastic\w*|wood\w*|rubber\w*|painted|non-?metal\w*|cardboard|ceramic|clay|stone"),
    "light": _k(r"^(?:light_)?(?:exposure|intensity)$", r"exposure|intensity|brightness|levels?|ev|stops?|ratio", _BRIGHT, _DARK),
    "warmth": _k(r"^(?:light_)?(?:color|)temperature$", r"temp(?:erature)?|kelvin|white balance|\d{4,5} ?k|warmth|tone|colou?r", r"cool\w*|cold\w*|blue\w*|icy|daylight|moonlight|steely",
                 r"warm\w*|orange|golden|amber|tungsten|fire ?light|candle\w*|sunset|sunny|summer\w*|cozy|yellow\w*"),
    "lens": _k(r"^focal(?:length)?$", r"lens(?:es)?|focal|mm|\d+ ?mm|fov|field of view|framing", r"long\w*|tele\w*|tight\w*|zoom\w*(?: in)?|punch\w* in|compress\w*", r"wide\w*|short\w*|fish ?eye|zoom\w* out|pull\w* back"),
    "depth": _k(r"^fstop$", r"f-?stop|aperture|dof|depth of field|depth", r"deep\w*|sharp\w*|everything in focus|all in focus|crisp|stop(?:ped)? down", r"shallow\w*|blurr?\w*|bokeh|creamy|wide open|defocus\w*|out of focus|dreamy|soft\w*|separation|isolat\w*"),
    "focus": _k(r"^focus(?:distance)?$", r"focus\w*|sharp|focal plane", r"far|back|behind", r"near\w*|front|close\w*"),
    "samples": _k(r"^(?:samplesperpixel|pathtracedsamples|samples|spp)$", r"samples?|sampling|spp|quality|render times?", r"clean\w*|noise ?free|smooth\w*|crisp|final quality|higher?", r"nois\w*|grain\w*|fast\w*|speed\w*|quick\w*|cheap\w*|rough|draft|low\w*"),
    "size": _k(r"^res(?:olution)?[xy12]?$", r"res(?:olution)?|frame size|size|format|aspect|deliver\w*|hd|uhd|4k|2k|1080p?|square|vertical|scope", r"big\w*|high\w*|full|4k|uhd", r"small\w*|low\w*|proxy|hd"),
    "blur": _k(r"^(?:enablemblur|motionblur|mblur|shutter\w*)$", r"motion ?blur|mblur|blur|shutter", r"blurr?\w*|smear\w*|streak\w*", r"crisp|sharp\w*|staccato|frozen"),
    "denoise": _k(r"^(?:enabledenoise|denoise\w*)$", r"denois\w*", r"smooth\w*|clean\w*", r"grain\w*|raw|noise"),
    "engine": _k(r"^engine$", r"xpu|cpu|gpu|engine", r"xpu|gpu", r"cpu"),
    "amount": _k(r"^(?:npts|npoints|count|ncy)$", r"count|number|amount|points|copies|density", r"dense\w*|more|many|lots|busy|busier|crowded|heavy|packed|thick\w*|full\w*|extra|double", r"sparse\w*|few\w*|less|empty|emptier|clean\w*|thin\w*|minimal|bare"),
    "pattern": _k(r"^(?:global)?seed$", r"seed|pattern|layout|arrangement|placement|scatter\w*|spread|variation|distribution", r"$^", r"$^"),
    "steps": _k(r"^(?:min|max)?substeps$|^niter$", r"sub ?-?steps?|iterations|solve\w*|quality|stab\w*", r"stable|accurate|solid|stiff\w*|higher?", r"fast\w*|speed\w*|quick\w*|cheap\w*|loose\w*|stretchy|lower?"),
    "detail": _k(r"^(?:divsize|voxelsize|particlesep)$", r"voxels?|detail|resolution|res|division", r"detail\w*|fine\w*|sharp\w*|crisp\w*|hi(?:gh)? ?-?res", r"chunky|soft\w*|blobby|coarse\w*|low ?-?res|fast\w*|quick\w*|cheap\w*", True),
    "start": _k(r"^(?:f1|startframe)$", r"start ?frame|starts? (?:at|on)|first frame|pre-?roll|range|handles?|frames? \d+|cach\w*", r"late\w*|shorter", r"earl\w*|longer"),
    "end": _k(r"^(?:f2|endframe)$", r"end ?frame|ends? (?:at|on)|last frame|range|handles?|length|duration|frames? \d+", r"late\w*|longer|extend\w*", r"earl\w*|shorter|trim\w*|cut"),
    "scale": _k(r"^(?:uniform)?scale[xyz]?$|^s[xyz]$", r"scale|size", r"big\w*|large\w*|huge|giant|taller|scaled? up|enlarge\w*", r"small\w*|tiny|little|mini\w*|scaled? down|shrink\w*|shrunk"),
    "place": _k(r"^t[xyz]?$", r"position|place|placement|spot|where|composition|framing|layout|mark|height|distance|left|right|forward|cent(?:re|er)(?:ed)?", r"$^", r"$^"),
    "turn": _k(r"^r[xyz]?$", r"rotation|angle|facing|faces|orientation|direction|turn\w*|composition|layout|pose", r"$^", r"$^"),
    "map": _k(r"^(?:texture_?file|env_?map|file)$", r"hdri?|map|texture|environment|plate", r"$^", r"$^"),
    "color": _k(r"^(?:base_?|light_?|specular_|coat_|emission_)?color[rgb]?$|^cd[rgb]?$|^tint$", r"colou?rs?|hue|tint\w*|palette|shade|grade|tone|paint\w*", r"$^", r"$^"),
    "glow": _k(r"^emission(?:_luminance)?$", r"emission|emissive|glow\w*", r"glow\w*|lit|neon|bright\w*", r"dark|off|unlit"),
}
_HUES = ("red crimson maroon orange amber gold golden yellow warm green teal cyan blue blueish bluish navy cool cold icy purple violet magenta pink "
         "silver chrome steel copper bronze brass neutral plain untinted white grey gray black desaturated brown tan").split()

#: What artists call one thing. Each word stands for the first one of its row.
_ROWS = tuple(row.split() for row in (
    "crate box boxes chest container", "robot bot droid mech android machine", "floor ground deck", "key keylight", "fill filllight", "rim backlight kicker edgelight rimlight",
    "sky dome ambient skydome hdri hdr environment env", "camera cam shotcam lens", "cloth cape fabric curtain garment drape vellum", "smoke plume pyro", "fire flame flames", "rock rocks stone stones boulder boulders pebble pebbles debris rubble",
    "sun sunlight", "light lights lighting", "table desk", "chair stool seat", "car vehicle", "tree trees", "water ocean sea", "render renders karma rendering finals final", "cache caches filecache", "wall walls", "lamp lamps",
    "character hero lead", "hair fur groom", "glass window", "scatter scattered scattering"))
_ONE = {w: row[0] for row in _ROWS for w in row}
_KNOWN = frozenset(_ONE.values())
#: What a node's type is called, when its name says nothing.
_TYPES = tuple((re.compile(kind), frozenset(words.split())) for kind, words in (
    (r"dome|envlight", "sky light"), (r"light", "light"), (r"^cam|camera", "camera shot framing"), (r"rendersettings|renderproperties|^karma|^ifd|usdrender", "render frame picture image shot"),
    (r"vellum", "cloth sim"), (r"pyro|smoke", "smoke sim"), (r"flip|fluid", "water sim"), (r"rbd|bullet", "rock sim"), (r"^filecache|^rop", "cache sim"), (r"^scatter", "scatter")))

_WORK = frozenset("""the a an our this that these those my your his her its their all every each any anything anyone nobody everyone everybody no none both of on in for to at with about as by from
    is are be was were been being am stay stays stayed staying keep keeps kept hold holds remain remains sit sits live lives go goes going gone went never always only must should will would can cant cannot wont
    we i you they it he she who which what and or but so not dont do does did just also now ever again whole entire rest show project job film sequence scene shot shots today tomorrow until till once
    level setting settings value number max min limit cap more most less least than then there here too very quite really bit little lot much look looks looked looking feel feels read reads like want wants wanted
    client director sup supervisor dp lead team producer agency approved agreed settled decided locked final signed off said says told asked likes liked loves loved hates hated note notes remember
    make makes made making get gets got getting put puts set sets change changes changed changing touch touched leave left let lets give take use uses used using one ones thing things way way same
    ok okay please pls yes yeah up down over under above below out back into onto side part kind sort done good bad nice right wrong new old last first next day days week version versions v
    because since after before when while if unless except without instead please per between through across around even still anymore any longer whatever however how why where""".split())

_NEG = r"(?:never|no|not|nothing|nobody|none|dont|don't|do not|cant|cannot|wont|won't|without|isnt|isn't|arent|aren't|avoid|hates?|hated|against|too|stop|avoid\w*|ban\w*|forbid\w*|forbidden|rejected|kill\w*|vetoed|off the table|lose|less|rather than|instead of|anything but|no more|away from|shouldnt|shouldn't|doesnt|doesn't|mustnt|mustn't|wouldnt|wouldn't|neither|nor)"
_STAYS_PUT = re.compile(
    r"\b(?:locked?|frozen|freeze|untouch\w*|hands off|off limits|(?:doesnt|does not|isnt|never) (?:mov\w+|chang\w+|budg\w+)|as (?:it )?is|as they are|the way (?:it|they)|exactly|done with|dont touch|do not touch|never touch\w*|not to be touched|nobody touch\w*|no one touch\w*|"
    r"leave|sacred|approved|signed off|final|(?:never|dont|do not|not|wont|cant|nobody|no one) (?:\w+ )?(?:mov\w+|chang\w+|budg\w+|tweak\w*|adjust\w*|mess\w*|edit\w*|swap\w*|alter\w*|play\w*|shift\w*|nudg\w+|re-?(?:shuffl\w+|arrang\w+|seed\w*|do|roll\w*|plac\w+|fram\w+|light\w*|tim\w+|siz\w+)|replac\w+)|matched to|lined up (?:to|with)|(?:picked|chosen|placed|built|made|set|done) by|by hand|built (?:for|around)|same (?:\w+ ){1,3}(?:in|for|on|across|as) (?:every|all|each)|"
    r"(?:stays?|staying|keep|keeping|remains?|sticks?|sticking|happy) (?:\w+ ){0,3}?(?:put|there|here|same|where|as|with|unchanged|the one|this)|no (?:more )?(?:changes|tweaks|swaps|swapping|moving|touching))\b")
_NUM = re.compile(r"(?<![\w.])-?(?:\d+(?:\.\d+)?|\.\d+)")


def _found(pattern: str, low: str):
    return re.search(r"\b(?:%s)\b" % pattern, low)


def _things(text: str) -> set:
    """The words that can name what a line is about, each as its row's first."""
    out = set()
    for word in re.findall(r"[a-z][a-z]+", text.replace("_", " ")):
        if word in _WORK:
            continue
        one = _ONE.get(word) or _ONE.get(word.rstrip("s"))
        out.add(one or (word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word))
    return out


_ABOUT_LOOKS = re.compile("|".join(r"\b(?:%s)\b" % p for k in _KINDS.values() for p in (k.names, k.up, k.down) if p != "$^") + r"|\b(?:%s)\b" % "|".join(_HUES))


def _named(low: str) -> set:
    """The things a decision names, without the words that say how they look."""
    looks = {w for hit in _ABOUT_LOOKS.finditer(low) for w in re.findall(r"[a-z]+", hit.group())}
    keep = {w for w in looks if w in _ONE and w not in ("lens", "final", "finals", "rendering", "shotcam", "cam") or w in ("light",)}
    return _things(" ".join(w for w in re.findall(r"[a-z]+", low) if w not in looks or w in keep))


def _called(edit: Dict[str, Any]) -> tuple:
    """(what the node's own name says, what its type is called)."""
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", str(edit.get("node") or "").rsplit("/", 1)[-1]).lower()
    own = _things(re.sub(r"[\d_]+", " ", name)) - {"mat", "mtl", "material", "xform", "transform", "geo", "light", "solver", "settings"}
    own = {next((c for c in ("cloth", "smoke", "fire", "render", "camera") if c == w or (c == "render" and w == "karma")), w) for w in own}
    above = str(edit.get("node") or "").rsplit("/", 2)
    if len(above) == 3:
        own |= _things(re.sub(r"[\d_]+", " ", above[1].lower())) - {"mat", "obj", "stage", "geo"}
    kind = str(edit.get("type") or "").lower().split("::")[0]
    return own, next((words for form, words in _TYPES if form.search(kind)), frozenset())


_LIGHTS = frozenset(("light", "key", "fill", "rim", "sky", "sun", "lamp"))


def _first_named(low: str, among: set) -> str:
    """"The robot faces the box" is about the robot."""
    return next((one for w in re.findall(r"[a-z]+", low) for one in (_ONE.get(w, w), _ONE.get(w.rstrip("s"), w.rstrip("s"))) if one in among), "")


def _colors(low: str) -> tuple:
    """(wanted, ruled out) color words."""
    yes, no = [], []
    for hit in re.finditer(r"\b(?:%s)\b" % "|".join(_HUES), low):
        (no if _ruled_out(low, hit.start()) else yes).append(hit.group())
    return yes, no


def _ruled_out(low: str, at: int) -> bool:
    """A no stands before this word, in its clause."""
    start = max((m.end() for m in re.finditer(r"[;:.](?!\d)|, (?!%s\b)|\b(?:but|because|so|since|and it|and keep|and stay\w*)\b" % _NEG, low[:at])), default=0)
    before = low[start:at]
    if re.search(r"\b(?:beats?|over|trumps?|before|above|matters more than|more important than) *$", before):
        return True                                 # "quality over speed"
    noes = list(re.finditer(r"\b%s\b" % _NEG, before))
    if not noes:
        return bool(re.match(r"(?:(?!\b(?:is|are|was|were|got|gets)\b)[\w ]){0,24}\b(?:is|are|was|were|got|gets) (?:\w+ )?(?:banned|out|forbidden|off the table|rejected|a no|acceptable|allowed|unacceptable|ok|okay|killed|vetoed|a problem|wrong|not(?= *(?:$|[,.;])))(?:\b|$)", low[at:]))
    # "never touch it, it stays matte" and "nobody makes it anything but matte"
    if re.search(r"\b(?:stays?|keep|always|remains?|must be|has to be)\b(?: \w+){0,3}? *$", before[noes[-1].end():]):
        return False
    return not re.search(r"\b(?:not|never|nothing|no|nobody)\b.*\b(?:but|except|other than|less|lose)\b *$", before)


def _side(kind: _Kind, low: str) -> tuple:
    """+1 more, -1 less or 0: the way that is wanted, and the ways that are ruled out."""
    want, bar = 0, set()
    for words, way in ((kind.up, 1), (kind.down, -1)):
        for hit in re.finditer(r"\b(?:%s)\b" % words, low):
            if _ruled_out(low, hit.start()):
                bar.add(way)
            else:
                want = want or way
    return want, bar


#: Said for one of the lights, without its name.
_SAID_FOR = tuple((re.compile(a), b) for a, b in (
    (r"\b(?:main|hero|principal) light\b", "key"), (r"\bsun(?:light)? (?=colou?r|temp)", "key "), (r"\b(?:back|edge|hair|kicker) ?light\b", "rim"),
    (r"\b(?:dark|shadow) side\b", "fill"), (r"\b(?:soft|bounce|big soft) (?=ambient)", ""),
    (r"\bshadows? (?=[^,.;]*\b(?:stays?|deep|dark|black|crushed|heavy|inky)\b)", "fill stays low, shadows "),
    (r"\bonly there (?:for|to)\b", "is there, never brighter, for")))
_THE_REST = re.compile(r"\b(?:everything|anything|every other light|all the others?|the others?|the rest)(?: else)?\b")


def _plain_words(decision: str) -> str:
    low = fold(decision)
    for said, plain in _SAID_FOR:
        low = said.sub(plain, low)
    return low


def _for_this(low: str, edit: Dict[str, Any]) -> str:
    """"The key is the only warm thing, everything else stays cool" says one thing for the key, another for the rest."""
    rest = _THE_REST.search(low)
    if not rest or rest.start() == 0 or "else" not in rest.group() and "other" not in rest.group() and "rest" not in rest.group():
        return low
    first, then = low[:rest.start()], "everything" + low[rest.end():]
    if not _named(first):
        return low
    own, kind = _called(edit)
    return first if _named(first) & own or _named(first) & _LIGHTS and "light" not in kind else then


# -- clearly against it: another number, or the other choice, for the setting that it names -----

_LIGHT = r"^(?:light_)?"
#: (parameter names, the words that name the setting, what else has to hold). Closer than ``_KINDS``:
#: what isn't said outright here never stops a change.
_SETTINGS = tuple((re.compile(parms), words) for parms, words in (
    (_LIGHT + r"exposure$", r"exposure|stops?|ev|bright\w*|level"), (_LIGHT + r"intensity$", r"intensity"),
    (_LIGHT + r"(?:color|)temperature$", r"(?:colou?r )?temp\w*|kelvins?|\d{4,5} ?k"),
    (r"^focal(?:length)?$", r"lens(?:es)?|focal\w*|\d+ ?(?:mm|mil)"), (r"^fstop$", r"f-?stop|aperture|f ?/? ?\d+(?:\.\d+)?"),
    (r"^focus(?:distance)?$", r"focus\w*|focal distance"), (r"^(?:samplesperpixel|pathtracedsamples|samples|spp)$", r"(?:pixel )?samples?|spp"),
    (r"^res(?:olution)?(?:x|1)$", r"wide|width|across"), (r"^res(?:olution)?(?:y|2)$", r"tall|high|height|\d+p"),
    (r"^(?:specular_|diffuse_)?rough(?:ness)?$", r"rough(?:ness)?"), (r"^metal(?:ness|lic)?$", r"metal(?:ness|lic)"), (r"^(?:clear)?coat(?:_weight)?$", r"(?:clear ?)?coat(?:ing)?"),
    (r"^(?:min|max)?substeps$", r"sub ?-?steps?"), (r"^niter$", r"iterations?|iters?|niter"), (r"^(?:npts|npoints|count|ncy)$", r"points?|pts|copies|count|instances|rocks?|stones?|trees?|pieces"),
    (r"^(?:global)?seed$", r"seed"), (r"^(?:divsize|voxelsize)$", r"voxels?(?: size)?|division size|divsize"),
    (r"^(?:f1|startframe)$", r"start\w*|first frame|from frame|begins?"), (r"^(?:f2|endframe)$", r"end\w*|last frame|to frame|stops?|finish\w*"),
    (r"^(?:uniform)?scale$", r"scaled?"), (r"^ty$", r"height|ty|eye ?line"), (r"^tx$", r"tx"), (r"^tz$", r"tz"), (r"^ry$", r"ry|rotat\w*|rotation|degrees?|deg")))
_SWITCHES = tuple((re.compile(parms), words) for parms, words in (
    (r"^(?:enablemblur|motionblur|mblur)$", r"motion ?blur|mblur|mo ?blur"), (r"^(?:enabledenoise\w*|denoise)$", r"denois\w*"),
    (r"^(?:light_)?enablecolortemperature$", r"(?:colou?r )?temp(?:erature)?")))
#: One camera and one render in a scene: nobody says which.
_ONLY_ONE = re.compile(r"^(?:focal|fstop|focus|samples|spp|pathtraced|res|enablemblur|motionblur|mblur|enabledenoise|denoise|engine)")
#: No fixed value, or a value that hangs on another thing's.
_LOOSE = re.compile(r"\b(?:about|around|roughly|approx\w*|ish|or so|ideally|usually|normally|mostly|probably|maybe|prefer\w*|try to|if (?:we|you|it)|unless|except\w*|until|between|somewhere|start(?:ing)? point|looked|tested|tried|used to|times|percent|half|twice|double)\b|%|\dish\b|"
                    r"\b(?:under|below|above|over|than|from|behind|off|as|to) (?:the |my |our )?(?:key|fill|rim|sky|dome|sun|other|crate|box|robot|floor)\b")
_SPAN = re.compile(r"(?<![\w.])(\d+)(?: ?(?:-|to|till|until|through|thru) ?)(\d+)(?![\w.])")


def breaks(decision: str, edit: Dict[str, Any], others: Iterable[str] = ()) -> bool:
    """The decision gives a number or a choice for this very setting of this very thing, and the change
    gives it another one. Only this is asked about; a "yes" here has to be beyond doubt."""
    if edit.get("op") != "set_parm":
        return False
    low, parm = _for_this(_plain_words(decision), edit), str(edit.get("parm") or "").lower()
    if not _of_it(low, parm, edit, set(others)):
        return False
    new, now = edit.get("value"), edit.get("now")
    if parm == "engine":
        return _another_engine(low, str(new).lower())
    for parms, words in _SWITCHES:
        spot = _found(words, low) if parms.search(parm) else None
        if spot:
            off = _ruled_out(low, spot.start()) or bool(re.search(r"\b(?:off|disabled)\b", re.sub(r"\bsign\w* off\b", "", low)))
            on = bool(re.search(r"\b(?:on|enabled)\b(?! (?:this|the|that|all|every|any|a|final|it|my|our)\b)", low))
            return bool(_number(new)) if off else on and not _number(new)
    words = next((w for parms, w in _SETTINGS if parms.search(parm)), "")
    a, b = _number(new), _number(now)
    if not words or a is None or a == b:
        return False
    limit = _given(low, parm, words)
    if limit is None:
        return False
    side, value = limit
    far = lambda v: max(0.0, v - value) if side > 0 else max(0.0, value - v) if side < 0 else abs(v - value)  # noqa: E731
    if far(a) <= 1e-4 * max(1.0, abs(value)):
        return False
    return b is None or far(a) >= far(b)            # on its way back to what was decided, it is let through


def gives(decision: str, edit: Dict[str, Any], others: Iterable[str] = ()) -> bool:
    """The decision gives a number for this setting of this thing, whatever the change writes."""
    return any(breaks(decision, {**edit, "value": far, "now": None}, others) for far in (1e9, -1e9))


def _number(value: Any) -> Optional[float]:
    if isinstance(value, bool):
        return float(value)
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _another_engine(low: str, asked: str) -> bool:
    same = {"gpu": "xpu"}
    yes, no = set(), set()
    for hit in re.finditer(r"\b(?:xpu|cpu|gpu)\b", low):
        (no if _ruled_out(low, hit.start()) else yes).add(same.get(hit.group(), hit.group()))
    return asked in no or len(yes) == 1 and asked not in yes and asked in ("cpu", "xpu")


def _of_it(low: str, parm: str, edit: Dict[str, Any], others: set) -> bool:
    own, _kind = _called(edit)
    named = _named(low) | _things(low) & _KNOWN
    if named & own:
        return not named & others - {"light"} or _first_named(low, own | named & others) in own
    return bool(_ONLY_ONE.search(parm)) and not named & (others - {"camera", "render", "light"})


def _given(low: str, parm: str, words: str) -> Optional[tuple]:
    """The number for this setting, as :func:`_limit` gives it."""
    if _LOOSE.search(_SPAN.sub(" ", low)):
        return None
    span = _SPAN.search(low)
    if span:
        at = 1 if parm in ("f1", "startframe") else 2 if parm in ("f2", "endframe") else 0
        return (0, float(span.group(at))) if at and _found(r"range|frames?|caches?|sims?|runs?", low) and not re.search(r"\b%s\b" % _NEG, low[:span.start()]) else None
    if re.search(r"\b(?:no|zero|without) (?:clear ?)?coat\b", low) and "coat" in parm:
        return 0, 0.0
    said = bool(_found(words, low))
    if not said and not (parm.endswith("exposure") and not _other_kind(low, "light") and not _found("intensity", low)):
        return None
    if parm.endswith("exposure") and _found(r"intensity|kelvin|temp\w*", low):
        return None
    if parm == "fstop":
        low = re.sub(r"\bf ?/? ?(?=\d)", "", low)
    limit = _limit(low, True, parm)
    if limit is None and (_STAYS_PUT.search(low) or re.search(r"\bfor (?:the (?:whole|entire)|every|all)\b", low)):
        only = _NUM.findall(re.sub(r"(?<=\d) ?(?:mm|k)\b", "", low))
        near = re.search(r"\b(?:%s) (?:is |of |at |= ?)?(-?\d+(?:\.\d+)?)\b|\b(\d+) ?mm\b" % words, low)
        if near and len(only) == 1 and not re.search(r"\b%s\b" % _NEG, low[:near.start()]):
            return 0, float(only[0])                # "seed 3, don't touch"
    return limit


_SAID_NUMBERS = {"zero": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10", "half": "0.5", "a quarter": "0.25"}


def _limit(low: str, said: bool, parm: str) -> Optional[tuple]:
    """(+1 at most, -1 at least, 0 exactly) and its number, when the decision gives one."""
    if not _NUM.search(low):
        low = re.sub(r"\b(above|over|past|below|under|than|at|to|exceeds?) (%s)\b(?! (?:of|the|a)\b)" % "|".join(_SAID_NUMBERS), lambda m: "%s %s" % (m.group(1), _SAID_NUMBERS[m.group(2)]), low)
    found = [m for m in _NUM.finditer(re.sub(r"\b(?:v|sh|sq|sc|shot|scene|take|day|version|houdini) ?_?\d+\w*|\b\d+ (?:lights|cameras|days|weeks|shots|passes|people|hours)\b", " ", re.sub(r"(?<=\d)(?:mm|k|spp|px|fps)\b", "", low)))]
    if len(found) != 1:
        return None
    before, value = low[:low.find(found[0].group())], float(found[0].group())
    tail = low[len(before) + len(found[0].group()):]
    more, less = r"(?:above|over|past|beyond|exceed\w*|more|higher|brighter|hotter|longer|tighter|rougher)", r"(?:below|under|less|lower|darker|dimmer|fewer|wider|shorter|smoother)"
    if re.search(r"\b%s\b[^.;]*\b%s\b[^.;]*$" % (_NEG, more), before):
        return 1, value
    if re.search(r"\b%s\b[^.;]*\b%s\b[^.;]*$" % (_NEG, less), before):
        return -1, value                            # "never under 150"
    if re.search(r"\b(?:max\w*|cap\w*|ceiling|at most|up to|limit|under|below)\b[^.;]*$", before) or re.match(r"\W*(?:\w+ )?(?:max|tops|or less|at most|is the (?:cap|limit|ceiling|max))", tail):
        return 1, value
    if re.search(r"\b(?:min\w*|floor|at least|above|over)\b[^.;]*$", before) or re.match(r"\W*(?:\w+ )?(?:min\w*|or more|at least|is the (?:floor|min))", tail):
        return -1, value
    return (0, value) if re.search(r"\b(?:stays?|always|is|are|at|on|locked|keep|stick\w*|use|shoot\w*|deliver\w*|run\w*)\b", before) and not re.search(r"\b(?:not|never|no|instead of|rather than|from)\W+(?:\w+\W+)?$", before) else None


def _other_kind(low: str, name: str) -> bool:
    """The decision says which setting it means, and it is another one."""
    near = {"place": ("turn",), "turn": ("place",), "shine": ("coat",), "coat": ("shine",), "warmth": ("color",), "color": ("warmth",), "start": ("end",), "end": ("start",)}.get(name, ())
    return any(other != name and other not in near and (_found(k.names, low) or any(_side(k, low))) for other, k in _KINDS.items()) or (
        name not in ("color", "warmth") and any(_colors(low)))
