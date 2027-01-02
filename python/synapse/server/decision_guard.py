"""Which settings of the open scene a decision said in words is about.

"The key stays at 5.5" names a node and a value; the setting follows from the value it has.
:func:`find` turns such a line into the entries a saved decision guards
(memory/decision_links.py): a node, a parameter and a value, or a limit, or a whole node.

It answers only when the line leaves one reading. A subject that isn't in the scene, two nodes
that fit, an exception in the line, or a rule about how to work: nothing is guarded, and
``why`` says so. A wrong guard would stop good work with a reason nobody gave.

Runs on Houdini's main thread. Reads only.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

MANY = 32                       # settings one decision guards at most
_LONGEST = 600                  # characters; longer than what an artist says in one line


@dataclass
class Guard:
    targets: List[Dict[str, Any]] = field(default_factory=list)
    why: str = ""               # why nothing is guarded: "subject", "two", "exception", "value", "rule", "large", "later"
    options: Tuple[str, ...] = ()
    today: bool = False         # the values are those the scene has now, not said in the line
    could_be: Tuple[Dict[str, Any], ...] = ()   # the settings a light's bare number can mean: {"name", "now", "targets"}


# -- words ---------------------------------------------------------------------------------

_NUMBER_WORDS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
_NUMBER_WORDS.update(sixteen=16, twenty=20, thirty=30, fifty=50)
_SHARES = {"half": .5, "third": 1 / 3, "quarter": .25, "double": 2.0, "twice": 2.0, "triple": 3.0}
_NUM = r"-?(?:\d+(?:[.]\d+)?|[.]\d+)"


def _fold(line: str) -> str:
    from ..prompts.decisions import fold, signed
    low = fold(line).replace("colour", "color").replace("metre", "meter")
    low = re.sub(r"(?<=\d),(?=\d{3}\b)", "", low)
    low = re.sub(r"(?<=\d),(?=\d)", ".", low)
    low = re.sub(r"\b(?:at|is|to|are|be|than|of|and|above|below|over|under|past|exceed|exceeds|by|level|max|min|stay|stays|samples|substeps) (one)\b(?! (?:of|more|less|light|per)\b)",
                 lambda m: m.group(0)[:-3] + "1", low)
    low = re.sub(r"\b(%s)\b" % "|".join(w for w in _NUMBER_WORDS if w != "one"), lambda m: str(_NUMBER_WORDS[m.group(1)]), low)
    return _PLUS.sub(lambda hit: hit.group().replace("+", ""), signed(low))


#: "from -1 to +1", "+1 to +3": in a range the plus is only the sign. Elsewhere "+1" can mean one more.
_PLUS = re.compile(r"(?<![\w+])[-+]?[\d.]+ ?(?:mm|k|ev|stops?|%)? ?(?:(?:(?:all the way|up|down) )*to|and|through|thru|until|till|-|\u2013|\u2014) ?(?:(?:about|around|roughly|say) )?\+?[\d.]+")

#: (key, words that say it, parameter names without their encoding, node types it belongs to
#:  when the line names no node, unit form of its number)
_LIGHTS = r"light|sun|lamp"
_CAMERAS = r"cam"
_RENDERS = r"rendersettings|renderproperties|^karma|^ifd|usdrender"
_SETTINGS = tuple((key, re.compile(words), names, re.compile(home) if home else None) for key, words, names, home in (
    ("sensor width", r"\b(?:sensor|film ?back|filmback|back(?= (?:to|on|for|for all))|wide back|gate|aperture width)\b", ("horizontalaperture", "aperture"), _CAMERAS),
    ("focus distance", r"\bfocus(?:ed)?(?: distance)?\b", ("focusdistance", "focus"), _CAMERAS),
    ("f-stop", r"\bf ?/ ?\d|\bf ?-?stops?\b|\bf\d(?:\.\d)?\b|\baperture\b|\bt ?-?stop\b", ("fstop",), _CAMERAS),
    ("focal length", r"\bfocal(?: ?lengths?)?\b|\d ?mm\b|\b(?:lens(?:es)?(?![ -](?:flar\w+|distortion|dirt)\b)|millimet\w+)\b", ("focallength", "focal"), _CAMERAS),
    ("exposure", r"(?<![ft]-)\b(?:exposures?|ev|stops?|expo)\b", ("exposure", "light_exposure"), _LIGHTS),
    ("intensity", r"\b(?:intensity|intensities|brightness|dimmer)\b", ("intensity", "light_intensity"), _LIGHTS),
    ("color temperature", r"\b(?:color temp(?:erature)?|kelvin|temperature)\b|\b\d{4,5} ?k\b", ("colortemperature", "temperature"), _LIGHTS),
    ("roughness", r"\b(?:roughness|rough)\b", ("specular_roughness", "roughness", "rough"), ""),
    ("metalness", r"\b(?:metalness|metallic|metalic)\b", ("metalness", "metallic"), ""),
    ("coat", r"\b(?:clear ?coat|coat)\b", ("coat", "clearcoat"), ""),
    ("emission", r"\b(?:emission|emissive)\b", ("emission", "emission_luminance"), ""),
    ("transmission", r"\b(?:transmission)\b", ("transmission", "transmission_weight"), ""),
    ("ior", r"\bior\b|\bindex of refraction\b", ("specular_ior", "ior"), ""),
    ("subsurface", r"\b(?:sss|subsurface)\b(?! (?:scale|limit|bounces?))", ("subsurface", "subsurface_weight"), ""),
    ("sss scale", r"\b(?:sss|subsurface) scale\b", ("subsurface_scale",), ""),
    ("diffuse limit", r"\bdiffuse (?:limit|bounces?|depth)\b", ("diffuselimit",), _RENDERS),
    ("reflection limit", r"\breflect(?:ion)? (?:limit|bounces?|depth)\b", ("reflectlimit",), _RENDERS),
    ("refraction limit", r"\brefract(?:ion)? (?:limit|bounces?|depth)\b", ("refractlimit",), _RENDERS),
    ("volume limit", r"\bvolume (?:limit|bounces?|depth)\b", ("volumelimit",), _RENDERS),
    ("samples", r"\b(?:primary |pixel |path ?traced |render )?samples?(?: per pixel)?\b|\bspp\b", ("samplesperpixel", "pathtracedsamples", "samples"), _RENDERS),
    ("engine", r"\b(?:xpu|cpu|gpu)\b|\brender engine\b|\bengine\b", ("engine",), _RENDERS),
    ("resolution", r"\b\d{3,5} ?(?:x|by|\*) ?\d{3,5}\b|\bresolution\b|\b(?:1080p|uhd|4k|2k)\b|\brender res\b|\bres\b|\b\d{3,5} ?(?:px |pixels? )?wide by \d{3,5}\b", ("resolution",), _RENDERS),
    ("width", r"\b\d{3,5} ?(?:px |pixels? )?wide\b", ("resolutionx", "resx", "res1"), _RENDERS),
    ("substeps", r"\bsub ?-?steps?\b", ("substeps", "minsubsteps", "maxsubsteps"), r"solver"),
    ("constraint iterations", r"\bconstraint iterations\b", ("niter",), r"solver"),
    ("subdivision level", r"\b(?:subd|subdiv\w*|sub-?d)(?: levels?| iterations?)?\b|\biterations\b", ("iterations",), r"^subdivide"),
    ("particle separation", r"\b(?:particle )?separation\b|\bparticle sep\b", ("particlesep",), r"flip|particlefluid|fluid"),
    ("voxel size", r"\bvoxels?(?: ?size)?\b|\bdivision size\b", ("voxelsize", "divsize"), r"pyro|vdb|volume|smoke"),
    ("start frame", r"\b(?:start(?:s|ing)?|preroll|pre-roll|first frame|begins?)\b", ("f1", "startframe"), r"^filecache|^cache|^rop"),
    ("end frame", r"\b(?:ends?|last frame)\b", ("f2", "endframe"), r"^filecache|^cache|^rop"),
    ("count", r"\b(?:agents|points|copies|instances|count|scatter count|particles|pieces|trees|rocks|flakes|strands|hairs)\b", ("npts", "npoints", "count", "ncy"), ""),
    ("seed", r"\bseed\b", ("seed", "globalseed"), ""),
    ("scale", r"\b(?:scale|scaled)\b", ("scale", "uniformscale"), ""),
    ("color", r"\b(?:color|colors|tint|hue)\b", ("color", "base_color", "basecolor", "light_color", "cd"), ""),
    ("version", r"\bversion\b", ("version",), ""),
    ("motion blur", r"\bmotion ?blur\b", ("enablemblur", "motionblur", "mblur"), _RENDERS),
    ("denoiser", r"\bdenois(?:er|ing|e)\b", ("enabledenoise", "denoise", "denoiser", "denoisemode"), _RENDERS),
    ("texture", r"\b(?:hdri|texture file|env(?:ironment)? map)\b", ("texturefile", "texture_file", "env_map"), r"dome|env"),
))

#: What artists call a node of each type.
_CALLED = tuple((re.compile(kind), frozenset(words.split())) for kind, words in (
    (r"^cam|camera", "camera cameras cam cams"),
    (r"dome|envlight", "dome domelight domes skydome environment env hdri light lights sky"),
    (r"distant|sun", "sun sunlight distant light lights moon"),
    (r"light", "light lights lamp lamps"),
    (r"rendersettings|renderproperties|^karma|^ifd|usdrender", "render renders karma rendering finals dailies"),
    (r"vellum\w*solver", "cloth vellum sim sims solver flag flags hair"),
    (r"vellum", "cloth vellum"),
    (r"flip|particlefluid", "flip water fluid splash ocean sim sims liquid tank"),
    (r"pyro|smoke", "pyro smoke fire explosion sim sims"),
    (r"rbd|bullet", "rbd debris destruction sim sims bullet"),
    (r"^filecache|^rop", "cache caches filecache sim sims"),
    (r"^subdivide", "subd subdivide subdivision"),
    (r"^scatter", "scatter points crowd"),
    (r"grain|mpm", "grains sand mpm snow sim sims"),
    (r"ocean", "ocean waves"),
    (r"standard_surface|principled|openpbr|usdpreviewsurface", "material materials shader shaders"),
    (r"ground|grid", "ground floor"),
))
#: Said of any node, these pick none out.
_ANY_NODE = frozenset("""light lights lamp lamps camera cam cameras cams material materials mat mtl shader geo geometry obj object node nodes solver sim sims cache caches filecache
    xform transform settings setting render renders main shot master out output import merge null top the scale subd subdivide subdivision iterations scatter karma rendersettings
    asset prop model version ver color stage lop sop usd""".split())
_STOP = frozenset("""the a an our this that these those my your his her its their all every each any anything everything anyone nobody everyone everybody no none both of on in for to at
    is are be was were stay stays stayed staying keep keeps kept hold holds remain remains sit sits live lives go goes going never always only must should will we i you they it he she and or but so
    not dont do does with from by as than then just also now ever again whole entire rest show project job film sequence seq scene shot shots episode series movie season spot
    level levels limit limits cap max maximum min minimum ceiling most least more less over under above below past between somewhere number value amount setting settings size exact exactly
    remember note record log please pls decision decided agreed settled locked lock locks frozen final approved signed off sign rule policy standard house new call client director sup supervisor
    ok okay right hey btw fyi here there out up down in per one ones thing things leave alone touch touches touched change changes changed changing want wants wanted said says told use uses using used
    render renders rendered rendering run runs start starts end ends have has had get gets set sets let lets allowed exceed exceeds exceeding wider longer higher lower brighter darker tighter hotter
    dimmer bigger smaller greater fewer finer coarser hot high low bright dark strong lock forever permanently good make made day dailies finals farm everywhere anywhere throughout across
    today yesterday morning meeting sync everywhere because since bc until when after before if while once unless except mm x and""".split())
#: The whole of a thing, said another way.
_LOOK = frozenset("been has look looks everything all setup framing animation client director sup supervisor it".split())
_HERO = frozenset("main shot hero master render our key final primary".split())
_EXCEPT = re.compile(r"\b(?:except|unless|other than|apart from|excluding|besides|if|only (?:for|on|in|when)|(?:it|that) depends|depending|per shot|per light|whatever|whichever|then)\b|"
                     r"\b(?:in|on|for|during|through|until|till) (?:the |all |every |any |our )*(?:\w+ )?(?:wides?|close ?ups?|flashbacks?|(?:night|day|dusk|dawn|hero|interior|exterior|insert|low|high|first|last|second|other) (?:shots?|scenes?|setups?|version|half|part|act)|nights?|interiors?|exteriors?|inserts?|reverses?|daytime|dream)\b|"
                     r"\b(?:in|on|for|during|from) (?:shots?|scenes?|sequences?|seq|sh|frames?|act|episode) ?_?\d+|\b(?:in|on|for) (?:sh|sq|seq)_?\d+")
_WHOLE = re.compile(r"\b(?:leave|keep) (?:the |our |my |that |this )?[\w ]{1,40}? (?:alone|as is|as it is|untouched|the way it is|how it is|like it is|exactly as)\b|"
                    r"\b(?:dont|do not|never|nobody|no one|noone|not to|not be|not|cant|cannot|wont) (?:ever |to )?(?:be )?(?:touch|move|change|edit|mess with|adjust|tweak|modify)(?:es|s|ed|d|ing)?\b|"
                    r"\b(?:is|are|its|stays?|been|and|was|now) (?:now |officially |all )?(?:locked|frozen|final|approved|signed off|off limits|hands off|untouchable|as is|untouched)\b|\block(?:ed)? (?:the|off|down|in)\b|\bfreeze the\b|"
                    r"\b(?:locked|frozen|final|approved|off limits)[.!]*$|\bhands off\b")

# bounds
_UP = r"above|over|past|beyond|exceed(?:s|ing)?|more|higher|brighter|hotter|greater|bigger|larger|longer|tighter|stronger|exceeding|north of"
_DOWN = r"below|under|less|lower|darker|dimmer|smaller|fewer|wider|shorter|finer|beneath|south of"
_NOT = r"never|no|not|nothing|nobody|none|dont|do not|cant|cannot|wont|must not|mustnt|shouldnt|without|isnt|arent|doesnt|noone|avoid|refuse"
_BANNED = r"banned|forbidden|not allowed|rejected|no go|too (?:hot|much|bright|high|wide)|off limits|out"
_HIGH = re.compile(
    r"\b(?:%s)\b(?:(?! \d)[^.;,\d]){0,60}?\b(?:%s)\b(?: than| of)?(?: a)? ?(?:[a-z ]{0,14}?)(%s)|"
    r"\b(?:at most|maximum(?: of| is)?|max(?:es)?(?: out)?(?: at| is| of)?|ceiling(?: is| of| at)?|cap(?:s|ped)?(?: is| of| at| it at)?|tops(?: out)?(?: at)?|up to|limit(?:ed)?(?: is| of| to| at)?|(?:stays?|stay|keep\w*|sits?|remains?|is|are|be|to)(?: \w+){0,4}? (?:under|below|beneath))[ :]*(?:\w+ )?(%s)|"
    r"(%s)(?: ?[a-z/%%]+)?(?: [a-z/%%]+){0,3} (?:is |as |are )?(?:the |our |a )?(?:hard |absolute |upper )?(?:max(?:imum)?|cap|ceiling|limit|most|highest|tops|or (?:less|under|below|lower|fewer)|at most)\b|"
    r"\b(?:anything|everything|all|whatever) (?:%s) (%s)\b.*\b(?:%s)\b" % (_NOT, _UP, _NUM, _NUM, _NUM, _UP, _NUM, _BANNED))
_LOW = re.compile(
    r"\b(?:%s)\b(?:(?! \d)[^.;,\d]){0,60}?\b(?:%s)\b(?: than| of)?(?: a)? ?(?:[a-z ]{0,14}?)(%s)|"
    r"\b(?:at least|minimum(?: of| is)?|min(?: is| of)?|floor(?: is| of| at)?|(?:stays?|stay|keep\w*|sits?|remains?|is|are|be|to)(?: \w+){0,4}? above)[ :]*(?:\w+ )?(%s)|"
    r"(%s)(?: ?[a-z/%%]+)?(?: [a-z/%%]+){0,3} (?:is |as |are )?(?:the |our |a )?(?:hard |absolute |lower )?(?:min(?:imum)?|floor|least|lowest|or (?:more|above|higher|over)|at least)\b|"
    r"\b(?:anything|everything|all|whatever) (?:%s) (%s)\b.*\b(?:%s)\b" % (_NOT, _DOWN, _NUM, _NUM, _NUM, _DOWN, _NUM, _BANNED))
_RANGE = re.compile(r"\b(?:between|from|anywhere from|somewhere from|somewhere between)? ?(%s) ?(?:mm|k|%%)? ?(?:and|to|-|–|through) ?(%s)(?![\w.]*\d)" % (_NUM, _NUM))
_RANGE_OPENS = re.compile(r"\b(?:between|from|range|anywhere|somewhere|outside|within|inside|lives?|sits?)\b|\bstays? (?=%s)" % _NUM)
#: "from 35 to 50 mm", "from -10 all the way to 10": both numbers whole, each with its unit.
_WHOLE_NUM = r"(%s)(?!\d|[.]\d) ?(%%|(?:mm|cm|m|k|ev|px|deg|spp|fps|x)\b|samples?\b|stops?\b|degrees?\b|meters?\b)?" % _NUM
_FROM_TO = re.compile(r"\bfrom (?:(?:about|around|roughly|say) )?(?:f ?/ ?)?%s(?: ?(?:(?:(?:all the way|up|down) )*to|through|thru|until|till|\u2013|\u2014) ?|-| - )(?:(?:about|around|roughly|say) )?(?:f ?/ ?)?%s"
                      % (_WHOLE_NUM, _WHOLE_NUM))
#: "between 50 and 80%": the sign counts for both.
_BOTH_PERCENT = re.compile(r"(\b(?:between|within|inside|outside|stays?) %s) (and|to) (?=%s ?%%)" % (_NUM, _NUM))
_SHARE = re.compile(r"\b(half|a third|one third|third|a quarter|quarter|double|twice|triple|same as|equal to|matches|match)(?: of| as| the| that of| exposure| intensity)* (?:the |our )?([a-z]\w*)(?: (?:light|exposure|intensity))?")
_TWO_SIZES = re.compile(r"\b(\d{3,5}) ?(?:x|by|\*|(?:px |pixels? )?wide by) ?(\d{3,5})\b")
#: "2048 wide" is the render's width only when the line is about what gets rendered or delivered.
_OUTPUT = re.compile(r"\b(?:render(?:s|ed|ing)?|finals|frames?|plates?|deliver\w*|goes out|karma)\b")
_NOT_OUTPUT = re.compile(r"\b(?:textures?|hdris?|(?:the|our) set|slap|prox(?:y|ies)|playblasts?|viewport)\b")
_SIZES = {"1080p": (1920, 1080), "uhd": (3840, 2160)}
#: Numbers that name something, and values that were left behind.
_NOT_VALUES = re.compile(r"\b(?:seq(?:uence)?|sc(?:ene)?|sh(?:ot)?|ep(?:isode)?|take|act|reel|frame range|v|ver|version|houdini|day|week|round|take) ?#?\d+\w*|\b(?:camera|cam|light) ?#?\d+(?![\d.]*\.\d)\w*|\bv\d+\b|\bsh_?\d+\w*|\b\d{1,2}(?::\d\d)? ?(?:am|pm)\b|"
                         r"\b(?:not|tested|tried|was|were|used to be|previously|no longer) (?:the )?%s ?(?:mm|k|%%)? to %s(?!\d|[.]\d)|"
                         r"\b(?:not|from|instead of|rather than|tested|tried|was|were|used to be|previously|no longer|down from|up from|than the old|over the old) (?:the )?%s(?!\d|[.]\d)(?: ?(?:mm|and %s))?(?! (?:is|to)\b)" % (_NUM, _NUM, _NUM, _NUM))
_VERB = re.compile(r"\b(?:stays?|is|are|was|remains?|keeps?|holds?|sits?|lives?|goes|go|never|always|must|gets?|has to|have to|will|should|at|under|over|above|below|between|maxes|tops|caps?|exceeds?|starts?|ends?|needs?|uses?|renders?|runs?)\b")


def _types(node) -> str:
    """The type's own name: no namespace, no version, lower case."""
    parts = node.type().name().lower().split("::")
    words = [p for p in parts if not re.fullmatch(r"[\d.]+", p)]
    return words[-1] if words else parts[0]


def _tokens(name: str) -> List[str]:
    name = re.sub(r"(?<=[a-z])(?=[A-Z])", "_", name)
    return [t for t in re.split(r"[^a-z]+", name.lower()) if len(t) > 1 or t in ("a", "b", "c")]


def _called(kind: str) -> frozenset:
    return next((words for form, words in _CALLED if form.search(kind)), frozenset())


def _same(word: str, token: str) -> bool:
    """"lights" and "light", "moonlight" and "moon", "keylight" and "key"."""
    if word == token or word.rstrip("s") == token.rstrip("s") and len(token) > 2:
        return True
    short, long = sorted((word, token), key=len)
    return len(short) > 2 and long.startswith(short) and long[len(short):] in (
        "light", "cam", "camera", "lights", "er", "y", "mat", "material", "geo", "sim", "tank", "ing")


def _plain(name: str) -> str:
    """A parameter's name without USD's encoding, its component or its case."""
    usd = re.fullmatch(r"xn__(?:inputs|karma)?(\w+?)_[a-z0-9]{2,4}", name)
    return (usd.group(1) if usd else name).lower()


def _value(parm) -> Any:
    try:
        return parm.eval()
    except Exception:  # noqa: BLE001 -- a parameter that can't be read isn't guarded
        logger.debug("a parameter was not read", exc_info=True)
        return None


class _Scene:
    def __init__(self, nodes: Iterable[Any]):
        self.nodes = [n for n in nodes]
        self.parms: Dict[str, Dict[str, list]] = {}

    @staticmethod
    def _kind(node) -> str:
        """Nodes of one type share their parameters, except where some were added by hand."""
        try:
            return node.path() if node.spareParms() else "type " + node.type().nameWithCategory()
        except Exception:  # noqa: BLE001 -- then each node is read by itself
            logger.debug("a node type was not read", exc_info=True)
            return node.path()

    def of(self, node) -> Dict[str, list]:
        """{plain name: [parameter names]} of one node; vectors hold several."""
        path = self._kind(node)
        if path not in self.parms:
            found: Dict[str, list] = {}
            for parm in node.parms():
                name = parm.name()
                if name.endswith("_control") or "_control_" in name:
                    continue
                found.setdefault(_plain(name), []).append(name)
                part = re.fullmatch(r"(\w*?)_?([rgbxyzw]|[123])", _plain(name))
                usd = re.fullmatch(r"xn__(?:inputs)?(\w+?)_zta([rgb])", name)
                if usd:
                    found.setdefault(usd.group(1).lower(), []).append(name)
                elif part and part.group(1) and (part.group(2) in "xyrgb" or part.group(2) in "123"):
                    found.setdefault(part.group(1), []).append(name)
            self.parms[path] = found
        return self.parms[path]

    def setting(self, node, names) -> list:
        has = self.of(node)
        for name in names:
            if name in has:
                return [p for p in dict.fromkeys(has[name]) if node.parm(p) is not None]
        return []


# -- the subject ---------------------------------------------------------------------------

def _words_of(low: str) -> List[str]:
    return re.findall(r"[a-z][a-z]+|\b[abc]\b", low)


def _subject(low: str, said: str) -> List[str]:
    """The words the decision is about: what stands before its verb, and after "on", "for" or "of"."""
    heard = []
    head = _VERB.split(low, maxsplit=1)[0]
    heard += _words_of(head)
    for hit in re.finditer(r"\b(?:on|for|of|over|to|with|let|leave|touch\w*|keep|hold|lock|freeze|move|change|edit) (?:the |our |all |every |any |each |my )*((?:[a-z_]+ ?){1,4})", low):
        heard += _words_of(re.split(r"\b(?:is|are|stays?|at|alone|go|goes|to|because|so|as|and|under|over|above|below)\b", hit.group(1))[0])
    drop = set(_words_of(said))
    return [w for w in dict.fromkeys(heard) if w not in _STOP and w not in drop]


def _named(scene: _Scene, low: str, nodes: list, said: str) -> Tuple[list, str]:
    """``(nodes the line names, why not)``. By name first, then by kind."""
    line = _words_of(low.replace("_", " "))
    raw = set(re.findall(r"[a-z][\w]*", low))
    exact = [n for n in nodes if n.name().lower() in raw and re.search(r"\d|_|cam", n.name()) and n.name().lower() not in _STOP | _ANY_NODE]
    if len(exact) == 1:
        return exact, ""
    drop = set(_words_of(said))
    scored = []
    for node in nodes:
        own = [t for t in _tokens(node.name()) if t not in _ANY_NODE]
        up = node.path().rsplit("/", 2)
        above = [t for t in _tokens(up[-2]) if t not in _ANY_NODE] if len(up) == 3 else []
        hits = [t for t in own if any(_same(w, t) for w in line if w not in drop and w not in _STOP)]
        inside = [t for t in above if any(_same(w, t) for w in line if w not in drop and w not in _STOP)]
        generic = [t for t in _tokens(node.name()) if t in _ANY_NODE and any(_same(w, t) for w in line if w not in drop)]
        if hits or inside:
            scored.append((len(hits) * 4 + len(inside) * 3 + min(len(generic), 3) * .5 + (bool(set(line) & _called(_types(node)))) * .5
                           , node, hits, own))
    subject = _subject(low, said)
    if scored:
        best = max(s[0] for s in scored)
        top = [s for s in scored if s[0] == best]
        _, node, hits, own = top[0]
        if len(top) == 1:
            strange = [w for w in _before(low, hits, drop) if not any(_same(w, t) for t in own) and w not in _called(_types(node))
                       and w not in _HERO | _ANY_NODE | _LOOK]
            left = [t for t in own if t not in hits]
            return ([], "subject") if strange and left else ([node], "")
        apart = [set(s[2]) for s in top]
        if len(top) == sum(bool(a) for a in apart) == len(set().union(*apart)) and re.search(r"\b(?:and|or|nor|both)\b|[&+/]", low):
            return [s[1] for s in top], ""          # "the rim or the fill": each by its own name
        general = _general(low, [t for s in top for t in s[2]])
        return ([s[1] for s in top], "") if general else ([], "two")
    kinds = [n for n in nodes if set(line) - drop & _called(_types(n)) & set(subject + line) and
             any(w in _called(_types(n)) for w in line if w not in drop)]
    if kinds:
        words = {w for n in kinds for w in _called(_types(n))}
        strange = [w for w in subject if w not in words and w not in _HERO and w not in _ANY_NODE and _next_to(low, w, words)]
        if strange:
            return [], "subject"
        if len(kinds) == 1 or _general(low, words):
            return kinds, ""
        return [], "two"
    return [], "subject" if subject else "none"


def _before(low: str, hits: list, drop: set) -> list:
    """The word right before each named one, when it narrows it down: "villain" in "the villain metal"."""
    words, out = _words_of(low), []
    for i, word in enumerate(words[1:], 1):
        if any(_same(word, t) for t in hits) and words[i - 1] not in _STOP and words[i - 1] not in drop:
            out.append(words[i - 1])
    return out


def _next_to(low: str, word: str, words: set) -> bool:
    return bool(re.search(r"\b%s (?:%s)\b" % (re.escape(word), "|".join(map(re.escape, words))), low))


def _general(low: str, words) -> bool:
    """Every one of them is meant: "all lights", "no light", "lights never"."""
    group = "|".join(sorted({re.escape(w) for w in words}, key=len, reverse=True))
    if re.search(r"\b(?:all|every|each|any|no|both|everything|anything|nothing|nobody)\b(?: \w+){0,3}? (?:%s)s?\b" % group, low):
        return True
    return bool(re.search(r"(?<!the )(?<!our )(?<!this )(?<!that )\b(?:%s)s\b" % group, low))


# -- the value -----------------------------------------------------------------------------

#: By how much, not to what: "up 1 stop", "10% hotter".
_BY = (r"stops?|ev|%|percent|degrees?|notch(?:es)?|mm|k|units?")
_RELATIVE = re.compile(
    r"\bby (?:about |around |another )?(?:an? )?{n}|\b(?:up|down) (?:by |about |around |another )*(?:an? )?{n} ?(?:{by})?(?! ?(?:to|as)\b)|"
    r"\b(?:add|adding|take|taking|plus|minus|another|extra) (?:another |an? )?{n}|"
    r"{n} ?(?:{by}) (?:up|down|more|less|brighter|darker|dimmer|hotter|cooler|warmer|lower|higher|over|under|above|below|wider|tighter|off)\b|"
    r"\b(?:bump|raise|lower|drop|push|pull|bring|cut|increase|decrease|reduce|dim|brighten|darken|open|close|stop)\b(?:(?! (?:to|at|under|below|above|over|and)\b)[^.;,\d])*? {n} ?(?:stops?|ev|%|percent)\b".format(n=_NUM, by=_BY))
#: "2 below the fill": by how much, beside another light. Nothing is read from such a line.
_THAN_ANOTHER = re.compile(
    r"(?<!at )(?<!at -)(?<![\w.-])%s ?(?:%s)? ?(?:below|under|above|over|(?:less|more|brighter|dimmer|darker|hotter|lower|higher|warmer|cooler) than) (?:the |our |its )?"
    r"(?:key|fill|rim|back|kicker|sun|dome|sky|other|rest|ambient|practical|light|lamp|cam)\w*" % (_NUM, _BY))
#: A clause that turns its number down: "never 9", "hates it at 5.5", "9 is banned".
_REFUSED = re.compile(r"\b(?:never|not|no|dont|do not|cant|cannot|wont|nobody|no one|nothing|off|avoid|without|hates?|hated|banned|ban|forbid\w*|forbidden|rejected|rejects|refus\w+|killed|vetoed|too (?:hot|much|bright|high|low|wide|dark|dim|strong|weak|rough|shiny|tight|long|short)|again|off limits|wrong|out)\b")
#: Said with a "no" and still the value: "nothing but 35", "never touch the key at 5.5".
_HELD_ANYWAY = re.compile(r"\b(?:nothing|anything|none|no \w+|never|no one|nobody|not)(?: \w+){{0,3}} (?:but|except|other than|besides) (?:the |a )?{n}|"
                          r"\b(?:never|not|dont|do not|nobody|no one|cant|cannot|wont)\b(?: \w+){{0,3}}? (?:touch\w*|chang\w+|mov(?:e|es|ed|ing)|edit\w*|leaves?|deviates?|drifts?|stray|budge|adjust\w*|tweak\w*|mess\w*|alter\w*)\b|"
                          r"\b(?:not up for|no (?:debate|discussion|exceptions?|matter|more changes)|not (?:changing|moving|negotiable))\b|\bsign\w* (?:\w+ )?off\b|\b(?:locked|stays?|is|are|at|to) (?:\w+ )?{n},? (?:and )?(?:not|never|no)\b".format(n=_NUM))
_WENT = re.compile(r"\b(?:move[sd]?|moving|went|goes|go|going|chang\w+|bring\w*|brought|rais\w+|lower\w*|drop\w*|bump\w*|came|up|down|switch\w*|took|push\w*|pull\w*)\b[^.;,]*? from (?:f ?/ ?)?{n} ?[a-z%]* to (?:f ?/ ?)?({n})( ?%)?".format(n=_NUM))
#: How many there are, not what one is set to.
_HOW_MANY = re.compile(r"(?<![\d.])\d+ (?:(?:key|fill|rim|area|dome|practical|extra|more|separate|different|motivated) )?(?:lights|lamps|cameras|cams|materials|shaders|textures|nodes|layers|passes|aovs|artists|people|takes|shots|sources|versions|renders|caches|sims|days|hours|weeks|minutes|gb|tb)\b")


def _clause(text: str, at: int) -> str:
    """The clause of ``text`` that holds position ``at``."""
    start = max((m.end() for m in re.finditer(r"[;.:](?!\d)|,(?!\d)|\bbut\b", text[:at])), default=0)
    end = re.search(r"[;.:](?!\d)|,(?!\d)|\bbut\b", text[at:])
    return text[start:at + end.start() if end else len(text)]


_NEVER_NEGATIVE = ("f-stop", "focal length", "samples", "color temperature", "width", "height")


def _from_to(low: str, key: str) -> Optional[Dict[str, Any]]:
    """The span of "from A to B", {} when it can't be told, None when the line has none."""
    said = _FROM_TO.search(low)
    if not said:
        return None
    a, unit_a, b, unit_b = said.groups()
    if "%" in (unit_a, unit_b) and unit_a != unit_b and any(0 < abs(float(n)) <= 1 for n, u in ((a, unit_a), (b, unit_b)) if u != "%"):
        return {}                               # "from 0.2 to 40%": two scales
    a, b = sorted((float(a), float(b)))
    units = {u.rstrip("s") for u in (unit_a, unit_b) if u}
    told = _clause(low, said.start())
    if a == b or len(units) > 1 or (_REFUSED.search(told) and not _HELD_ANYWAY.search(told)):
        return {}
    if units == {"k"} and (key != "color temperature" or a < 100):
        return {}                               # "from 1k to 2k"
    if units == {"%"}:
        a, b = a / 100, b / 100
    before, after = low[:said.start()], low[said.end():]
    rest = _NOT_VALUES.sub(" ", _HOW_MANY.sub(" ", before + " " + after))
    times = re.match(r" ?(?:am|pm|frames?|days?|hours?|weeks?|minutes?|seconds?)\b", after)
    if times or re.search(r"(?<![\w.-])%s(?![\w.]*\w)" % _NUM, rest):
        # Two amounts. Only a span like "at 3 from 1001 to 1100" is known to be about something else.
        if times or not before.strip() or re.search(r"(?<![\w./-])%s ?(?:mm|k|%%|ev|stops?)? $" % _NUM, before):
            other = _amount(rest, key) if re.search(_NUM, rest) else {}
            return other if "value" in other and (times or not a <= other["value"] <= b) else {}
        return {}
    return {"low": a, "high": b}


def _amount(low: str, key: str) -> Dict[str, Any]:
    """{"value": x} or {"low"/"high": x}, or {} when the line gives none that a change can be compared with."""
    amount = _amount_said(low, key)
    if key in _NEVER_NEGATIVE and any(x < 0 for x in amount.values()):
        return {}
    return amount


def _amount_said(low: str, key: str) -> Dict[str, Any]:
    if key == "resolution":
        size = _TWO_SIZES.search(low)
        pair = (int(size.group(1)), int(size.group(2))) if size else next((s for w, s in _SIZES.items() if re.search(r"\b%s\b" % w, low)), None)
        return {"value": pair} if pair else {}
    if key == "engine":
        said = re.findall(r"(?<!not )(?<!no )(?<!never )(?<!than )\b(xpu|cpu)\b", low)
        if re.search(r"\b(?:never|not|no|dont)\b(?: \w+){0,3} (?:cpu|xpu)\b", low):
            said = [{"cpu": "xpu", "xpu": "cpu"}[re.search(r"\b(?:never|not|no|dont)\b(?: \w+){0,3}? (cpu|xpu)\b", low).group(1)]]
        elif not said and re.search(r"\bgpu\b", low):
            said = ["xpu"]
        return {"value": said[0]} if len(set(said)) == 1 else {}
    if _RELATIVE.search(low) or _THAN_ANOTHER.search(low):
        return {}
    went = _WENT.search(low)
    if went:
        if re.search(r"\b(?:never|not|dont|cant|cannot|wont|nobody|no one)(?: \w+){0,3} $", low[:went.start()]):
            return {}                           # "never goes from 2 to 3"
        return {"value": float(went.group(1)) / (100 if went.group(2) else 1)}
    span = _from_to(low, key)
    if span is not None:
        return span
    low = _BOTH_PERCENT.sub(r"\1% \2 ", low)
    if key == "width":
        low = re.sub(r"\b(go(?:es)?) out\b", r"\1", low)     # delivered, not turned down
    bare = _NOT_VALUES.sub(" ", _HOW_MANY.sub(" ", low) if key != "count" else low)
    bare = re.sub(r"(%s) ?%%" % _NUM, lambda m: "%g" % (float(m.group(1)) / 100), bare)
    if key == "f-stop":
        bare = re.sub(r"\bf ?[/-]? ?(?=\d)", " ", re.sub(r"(?<![/.\d])(?<!f )(?<!f-)(?<!stop )\b\d{2,3} ?(?:mm)? ?(?:-|\u2013|to) ?\d{2,3} ?mm\b|\b\d+(?:[.]\d+)? ?mm\b", " ", bare))     # "a 35mm at f/2.8", "24-70mm f/2.8": that is the lens
        bare = re.sub(r" {2,}", " ", bare)      # "between f/4 and f/11"
    if key == "color temperature":
        bare = re.sub(r"(?<=\d) ?k\b", "", bare)
    bare = re.sub(r"(?<=\d) ?(?:mm|spp|fps|deg|cm|m|stops?|samples|x)\b", " ", bare)
    span = _RANGE.search(bare)
    if span and _RANGE_OPENS.search(bare[:span.end()]):
        a, b = sorted((float(span.group(1)), float(span.group(2))))
        if a != b:
            return {"low": a, "high": b}
    out = {}
    for name, form in (("high", _HIGH), ("low", _LOW)):
        hit = form.search(bare)
        if hit:
            out[name] = float(next(g for g in hit.groups() if g is not None))
    if key in _NEVER_NEGATIVE and re.search(r"(?<![\w.)])-\.?\d", bare):
        return {}
    if out:
        return out if len(out) == 1 or out["low"] < out["high"] else {}
    plus = re.search(r"(?<!\w)(?<![a-z]-)(%s)(?![\w.]*\d)(?!\w)" % _NUM, bare)
    if plus:
        told = _clause(bare, plus.start(1))
        after = _clause(bare, plus.start(1)) != bare and re.search(r"\b(?:never|not|dont) again\b|\b(?:is|are|its|thats) (?:banned|forbidden|rejected|out)\b", bare[plus.end():])
        if (_REFUSED.search(told) or after) and not _HELD_ANYWAY.search(told):
            return {}                           # a value to stay away from: nothing here can compare with that
        return {"value": float(plus.group(1))}
    if re.search(r"\b(?:off|disabled|no)\b", low) and not re.search(r"\b(?:signed|sign|signs|hands)(?: (?:it|that|this|them))? off\b|\boff limits\b", low):
        return {"value": 0.0}
    if re.search(r"\b(?:stays?|is|are|remains?|always|keep\w*|leave) (?:\w+ )?(?:on|enabled)\b(?! \w)", low):
        return {"value": 1.0}
    return {}


def _unused(low: str) -> bool:
    """The line has a number that no value was taken from: one to stay away from."""
    return bool(re.search(r"(?<![\w.])%s(?![\w.]*\w)" % _NUM, _NOT_VALUES.sub(" ", low))) and not _RELATIVE.search(low)


def _fits(now: Any, amount: Dict[str, Any]) -> bool:
    from ..memory.decision_links import stands
    return isinstance(now, (int, float)) and stands(amount, now)


def _entry(node, name: str, amount: Dict[str, Any], now: Any) -> Dict[str, Any]:
    whole = isinstance(now, int) and not isinstance(now, bool)
    tidy = {k: int(v) if whole and isinstance(v, float) and v == int(v) else v for k, v in amount.items()}
    return {"node": node.path(), "parm": name, **tidy}


def in_scene(hou, decision: str, work: str = "") -> Guard:
    """:func:`find` in the open scene. A scene too large to list whole may hold a second
    node of that name, so nothing is guarded there."""
    from ..panel.prompt_world import _nodes
    nodes, whole, _ = _nodes(hou)
    return find(nodes, decision, work) if whole else Guard(why="large")


# -- the whole -----------------------------------------------------------------------------

_BEFORE, _DONE = "before", "done"
#: Kept out of the work that the same line asks for.
_KEEP_OUT = re.compile(r"\b(?:leave|without (?:touching|moving|changing)|(?:dont|do not|never) (?:ever )?(?:touch|move|change|edit)|hands off|off limits)\b")


def find(nodes: Iterable[Any], decision: str, work: str = "") -> Guard:
    """The settings ``decision`` is about among ``nodes``, or why there are none. ``work``: the
    line also asks for work, which is still to run ("before") or has run ("done"). Values the
    work changes are read when it is done, or the guard would stop what was asked for."""
    if len(decision or "") > _LONGEST:
        return Guard(why="rule")
    low = _fold(decision)
    guard = _find(_Scene(nodes), low)
    if work != _BEFORE or not guard.targets:
        if work == _BEFORE and _RELATIVE.search(low):
            return Guard(why="later")
        return Guard(why="value") if guard.targets and guard.today and work != _DONE and _RELATIVE.search(low) else guard
    if guard.today and not (_KEEP_OUT.search(low) and not re.search(r"\b(?:it|that|then|after|afterwards|once|there)\b", low)):
        return Guard(why="later")
    return guard


#: The other value, when it was for a preview or a test: ", the 64 is only for previews".
_THE_OTHER = re.compile(r"[,;] ?(?:and |but )?(?:the )?%s(?: ?[a-z]+)? (?:is|was|are|were) (?:only|just) (?:for )?(?:(?:a|the|our) )?(?:\w+ )?(?:previews?|playblasts?|tests?|temp)\b[^.,;]*" % _NUM)
#: "The move has to stop at 48", "full stop": not a stop of anything.
_HALT = re.compile(r"\b(?:(?<=to )|(?<=to a )|(?<=must )|(?<=will )|(?<=always )|(?<=full ))stop\b(?! of\b)")
#: A stop is a camera's when the line calls it the camera's or the lens's, or is about a camera and names no light.
_A_LIGHT = r"(?:light|lamp|key|fill|rim|sun|dome|ceiling|exposure|ev|brightness|intensity)s?\b"
_ITS_STOP = re.compile(r"\b(lens|camera|\w*cam)(?:s)? stop\b(?! (?:on|of|for) (?:the |our )?(?:\w+ )?%s)" % _A_LIGHT)
_A_STOP = re.compile(r"(?:(?<=\bthe )|(?<=\bour )|(?<=\bat )|(?<=\bat a )|(?<=\bon a )|(?<=\d ))stop\b")
_A_CAMERA = re.compile(r"\b(?:camera|lens|\w*cam)s?\b")


def _stops(scene: _Scene, low: str) -> str:
    """The line with a camera's stop written as an f-stop."""
    low = _HALT.sub("halt", low)
    low = _ITS_STOP.sub(lambda m: "f-stop" if m.group(1) == "lens" else m.group(1) + " f-stop", low)
    lights = [n for n in scene.nodes if re.search(_LIGHTS, _types(n))]
    if _A_CAMERA.search(low) and not re.search(r"\b" + _A_LIGHT, low) and not _named(scene, low, lights, "")[0]:
        low = _A_STOP.sub("f-stop", low)
    return low


def _find(scene: _Scene, low: str) -> Guard:
    low = _stops(scene, _THE_OTHER.sub("", low))
    low = re.split(r"\b(?:because|bc|cause|otherwise|so that|reason being)\b", low)[0]
    if _EXCEPT.search(low):
        return Guard(why="exception")
    parts = [p.strip() for p in re.split(r"[;.](?!\d)|,(?!\d)|\band\b(?! %s)" % _NUM, low) if p.strip()]
    numbered = [p for p in parts if re.search(_NUM, _NOT_VALUES.sub(" ", p))]
    several = [p for p in numbered if _named(scene, p, scene.nodes, "")[0]]
    if len(several) > 1:                        # "key at 5 and fill at 2"
        shared = next((s for s in _SETTINGS if s[1].search(low)), None)
        return _each(_one(scene, p if shared is None or any(s[1].search(p) for s in _SETTINGS) else "%s %s" % (p, _shared_word(shared, low))) for p in several)
    keys = [next((s[0] for s in _SETTINGS if s[1].search(p)), "") for p in numbered]
    if len(numbered) > 1 and len(set(keys)) == len(keys) and all(keys):     # "the lens at 35 and the f-stop at 2.8"
        return _each(_one(scene, p if p in several or not several else "%s on the %s" % (p, _named(scene, several[0], scene.nodes, "")[0][0].name().lower().replace("_", " ")))
                     for p in numbered)
    pair = re.match(r"(.+?) and (.+?) ((?:are|stay|both) .+)", low)
    if pair and _WHOLE.search(low) and not re.search(_NUM, low):    # "the camera and the key are locked"
        return _each(_one(scene, "%s %s" % (thing, re.sub(r"^are\b", "is", pair.group(3)))) for thing in pair.group(1, 2))
    return _one(scene, low)


def _each(found) -> Guard:
    """All of them, or none: a decision half guarded reads as guarded."""
    found = list(found)
    missing = next((g for g in found if not g.targets), None)
    return missing or Guard(targets=[t for g in found for t in g.targets][:MANY], today=any(g.today for g in found))


def _shared_word(setting, low: str) -> str:
    return setting[1].search(low).group(0)


def _one(scene: _Scene, low: str) -> Guard:
    seen, unsure, absent = "", Guard(why="rule"), False
    if _PLACED.search(low) and not re.search(_NUM, low):
        return _placement(scene, low)
    for key, words, names, home in _SETTINGS:
        said = words.search(low)
        if not said or (seen and key in ("scale", "version", "start frame", "end frame", "count", "color")):
            continue
        if key != "sensor width" and "wide" in said.group(0) and (_NOT_OUTPUT.search(low) or not (_OUTPUT.search(low) or any(
                n.name().lower() in low for n in scene.nodes if _sizes(scene, n)))):
            continue
        holders = [n for n in scene.nodes if (key == "resolution" and _sizes(scene, n)) or scene.setting(n, names)]
        if not holders:
            absent = absent or key in _PROPERTIES
            continue
        seen = key
        guard = _setting(scene, low, key, words, names, home, holders)
        if guard.targets:
            return guard
        if unsure.why == "rule":
            unsure = guard
    if seen:
        return unsure
    labelled = _by_label(scene, low)
    if labelled is not None:
        return labelled
    guard = _by_value(scene, low)
    if (absent or _NO_SETTING.search(low)) and any(t.get("whole") for t in guard.targets):
        return Guard(why="rule")                # "the key color is locked", and no color here: not all of the key
    return guard


_PROPERTIES = frozenset(("color", "intensity", "exposure", "color temperature", "roughness", "f-stop", "focal length", "focus distance", "sensor width", "scale", "texture", "seed", "samples"))
_NO_SETTING = re.compile(r"\b(?:softness|size|spread|cone|falloff|shadows?|gobo|texture|color|name|path|angle|direction|height|distance|speed|timing|curves?|displacement|bump|normals?|uvs?)\b")
_PLACED = re.compile(r"\b(?:position|placement|transforms?|xforms?|rotation|location|translation|where it (?:is|sits))\b")


def _placement(scene: _Scene, low: str) -> Guard:
    """"The key's position is locked": where it is, and nothing else of it."""
    if not _WHOLE.search(low) and not re.search(r"\b(?:stays?|remains?|keep)\b", low):
        return Guard(why="value")
    said = _PLACED.search(low).group(0)
    found, why = _named(scene, low.replace(said, " "), scene.nodes, said)
    if len(found) != 1:
        return Guard(why=why if why in ("two", "subject") else "two" if found else "subject")
    node, out = found[0], []
    has = {name for names in scene.of(node).values() for name in names}
    for name in ("tx", "ty", "tz", "rx", "ry", "rz"):
        now = _value(node.parm(name)) if name in has else None
        if now is not None and (said not in ("rotation",) or name[0] == "r"):
            out.append(_entry(node, name, {"value": now}, now))
    return Guard(targets=out, today=True) if out else Guard(why="rule")


def _sizes(scene: _Scene, node) -> list:
    has = scene.of(node)
    for pair in (("resolutionx", "resolutiony"), ("resx", "resy"), ("res1", "res2")):
        if all(p in has for p in pair):
            return [has[p][0] for p in pair]
    return []


def _setting(scene, low, key, words, names, home, holders) -> Guard:
    said = " ".join(m.group(0) for m in words.finditer(low))
    if key in ("start frame", "end frame", "count", "scale", "focus distance", "version"):
        said = re.sub(r"\b(?:points|agents|trees|rocks|particles)\b", "", said)
    found, why = _named(scene, low, holders, said)
    if not found:
        at_home = [n for n in holders if home is not None and home.search(_types(n))]
        subject = [w for w in _subject(low, said) if w not in _ANY_NODE]
        elsewhere = [n for n in scene.nodes if n not in holders and any(_same(w, t) for w in subject for t in _tokens(n.name()) if t not in _ANY_NODE)]
        if why != "none" and not (why == "subject" and at_home and not _strange(low, subject, key)) or elsewhere or not at_home:
            return Guard(why=why if why != "none" else "subject")
        one_of_its_kind = key in ("samples", "engine", "resolution", "width", "diffuse limit", "reflection limit", "refraction limit", "volume limit", "motion blur", "denoiser")
        if len(at_home) > 1 and not one_of_its_kind and not _for_all(low):
            return Guard(why="two", options=tuple(n.path() for n in at_home[:5]))
        found = at_home
    if len(found) > MANY:
        return Guard(why="two")
    share = _share_said(low)
    amount = _share(scene, share, names, found) if share else _amount(low, key)
    if share and not amount:
        return Guard(why="value")
    if key == "width" and amount and set(amount.values()) != {float(re.match(r"\d+", said)[0])}:
        amount = {}                             # another number than the width: "at 24 fps"
    if key == "color" and "value" in amount and not isinstance(amount["value"], tuple):
        amount = {}                             # a color isn't one number
    if not amount and _unused(low):
        return Guard(why="value")
    if not amount and not _WHOLE.search(low) and not re.search(r"\b(?:stays?|remains?|locked|frozen|final|as is|keep|approved|signed)\b", low):
        return Guard(why="value")
    if not amount and re.search(r"\bstays? (?!as|there|put|the same|exactly|that|this|where|like|locked|on\b|in\b|for\b|all\b|until|forever|always|frozen)[a-z]+", low):
        return Guard(why="value")               # "stays warm": no number says when that is broken
    out, today = [], not amount
    for node in found:
        parms = _sizes(scene, node) if key == "resolution" else scene.setting(node, names)
        for i, name in enumerate(parms):
            now = _value(node.parm(name))
            if amount and isinstance(amount.get("value"), tuple):
                each = {"value": amount["value"][i]} if i < 2 else {}
            else:
                each = amount
            if not each:
                if now is None:
                    continue
                each = {"value": now}
            if isinstance(now, str) != isinstance(each.get("value", now), str):
                menu = _menu(node.parm(name), each)
                if menu is None:
                    continue
                each = menu
            out.append(_entry(node, name, each, now))
    return Guard(targets=out[:MANY], why="" if out else "value", today=today)


def _menu(parm, each: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The menu index of a word such as "xpu", for a menu that evaluates to a number."""
    word = each.get("value")
    if not isinstance(word, str):
        return None
    try:
        items = [str(i).lower() for i in parm.menuItems()]
    except Exception:  # noqa: BLE001 -- not a menu
        logger.debug("a menu was not read", exc_info=True)
        return None
    return {"value": items.index(word)} if word in items else None


def _strange(low: str, subject: list, key: str) -> list:
    """Words that read as another subject than the setting itself: "fog" in "fog density"."""
    said = "|".join(re.escape(w) for w in key.split())
    return [w for w in subject if re.search(r"\b%s (?:\w+ )?(?:%s)\b|\b(?:on|for|of) (?:the |our )?(?:\w+ )?%s\b" % (re.escape(w), said, re.escape(w)), low)]


def _for_all(low: str) -> bool:
    return bool(re.search(r"\b(?:all|every|everything|each|any|anything|nothing|nobody|no one|anyone|always|never|whole|entire|across|throughout|show|project|job|sequence)\b", low))


def _share_said(low: str):
    """A value given by another node. "To match the plates" is a reason, not a value."""
    hit = _SHARE.search(low)
    return None if hit and hit.group(1).startswith("match") and re.search(r"\bto match\b", low) else hit


def _share(scene, hit, names, found, unused=None) -> Dict[str, Any]:
    """"Half the rim": the other node's value today, times that share."""
    word = hit.group(1).replace("a ", "").replace("one ", "")
    others = [n for n in scene.nodes if any(_same(hit.group(2), t) for t in _tokens(n.name())) and n not in found and scene.setting(n, names)]
    if len(others) != 1:
        return {}
    now = _value(others[0].parm(scene.setting(others[0], names)[0]))
    return {"value": round(now * _SHARES.get(word, 1.0), 6)} if isinstance(now, (int, float)) and now != unused else {}


def _by_label(scene: _Scene, low: str) -> Optional[Guard]:
    """A setting said by its own name on a node the line names: "bend stiffness on the flag"."""
    spoken = re.sub(r"[^a-z]", "", low)
    said: Dict[str, list] = {}
    for node in scene.nodes:
        for plain, parms in scene.of(node).items():
            flat = re.sub(r"[^a-z]", "", plain)
            if len(flat) > 5 and flat in spoken and flat not in _ANY_NODE | _STOP and not any(flat in t for t in _tokens(node.name())):
                said.setdefault(flat, []).append((node, parms))
    if not said:
        return None
    name = max(said, key=len)
    words = re.search(r"\b%s\b" % " ?".join(name), low)
    if words is None:
        return None
    found, why = _named(scene, low, [n for n, _ in said[name]], words.group(0))
    if not found:
        return Guard(why="two" if why == "two" else "subject")
    amount, out = _amount(low, name), []
    for node, parms in said[name]:
        for parm in dict.fromkeys(parms) if node in found else ():
            now = _value(node.parm(parm))
            if amount and not isinstance(now, (int, float)):
                continue
            if amount or (now is not None and _WHOLE.search(low)):
                out.append(_entry(node, parm, amount or {"value": now}, now))
    return Guard(targets=out[:MANY], today=not amount) if out else Guard(why="value")


#: The one or two settings a bare number can mean, with the value that says it isn't used.
_USUAL = ((re.compile(_LIGHTS), (("exposure", "light_exposure"), 0.0), (("intensity", "light_intensity"), 1.0)),
          (re.compile(_CAMERAS), (("focallength", "focal"), None)))


_MONTHS = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
#: "Dec 27", "12/27", "the 2nd", "45 degrees", "frame 1001", "layer 2": a number of something else than a light's brightness or color.
_OF_ITS_OWN = re.compile(r"\b%s\.? \d+(?:st|nd|rd|th)?\b|\b\d+(?:(?:st|nd|rd|th)? of|st|nd|rd|th)? (?!may\b)%s\b(?! \d\d?\b)|\b\d+(?:st|nd|rd|th|(?:st|nd|rd|th)? of) may\b|\b\d+[/-]\d+(?:[/-]\d+)?\b|\b\d+[.]\d+[.]\d+|\b\d+(?:st|nd|rd|th)\b|"
                         r"\b(?:frames?|layers?|passe?s?|groups?|takes?|numbers?) (?:\w+ )??%s|"
                         r"%s ?(?:[%%°'\"]|(?:degrees?|deg|percent|meters?|m|cm|mm|feet|ft|inch(?:es)?|units?|frames?|fps|seconds?|hours?|am|pm|px|x|times)\b)"
                         % (_MONTHS, _MONTHS, _NUM, _NUM))


def _could_be(scene: _Scene, found: list, low: str) -> Tuple[Dict[str, Any], ...]:
    """What a bare number said of a light can mean, for the artist to choose from: "the key stays at 5.5",
    and neither its exposure nor its intensity is 5.5 now."""
    rest = _OF_ITS_OWN.sub(" ", low)
    amount = _amount(rest, "") if re.search(_NUM, rest) else {}         # "stays on layer 2" is no "on"
    if not found or not amount or _NO_SETTING.search(low) or not all(re.search(_LIGHTS, _types(n)) for n in found):
        return ()
    names = [("exposure", ("exposure", "light_exposure")), ("intensity", ("intensity", "light_intensity"))]
    if max(amount.values()) >= 1000:
        names = [("color temperature", ("colortemperature", "temperature")), *names[1:]]
    out = []
    for name, parms in names:
        held = [(n, p, _value(n.parm(p))) for n in found for p in scene.setting(n, parms)[:1]]
        if len(held) == len(found) and all(isinstance(now, (int, float)) for _, _, now in held):
            values = {now for _, _, now in held}
            out.append({"name": name, "now": held[0][2] if len(values) == 1 else None, "targets": [_entry(n, p, amount, now) for n, p, now in held]})
    kelvin = names[0][0] == "color temperature"
    return () if kelvin and (not out or out[0]["name"] != names[0][0]) else tuple(out)     # 3200 is no intensity on its own


def _by_value(scene: _Scene, low: str) -> Guard:
    """No setting is named: the whole node when it is to be left alone, or the setting whose
    value today is the one said ("the key stays at 5.5")."""
    found, why = _named(scene, low, scene.nodes, "")
    share = _share_said(low)
    if share and len(found) != 1:
        other = share.group(2)
        found, why = _named(scene, low[:share.start()], scene.nodes, other)
    amount = {} if share else _amount(low, "")
    if not amount and not share:
        part = next((p for p in re.split(r"[,;:.](?!\d)| but | while ", low) if _WHOLE.search(p)), "")
        if not part:
            return Guard(why="rule")
        if _unused(low):
            return Guard(why="value")
        if re.search(r"\b(?:it|its|that|this|them|hands off)\b", part) and not _named(scene, part, scene.nodes, "")[0]:
            part = low                              # "the hero metal is approved, don't touch it"
        low = part
        found, why = _named(scene, low, scene.nodes, "")
        if len(found) > 1:
            return Guard(targets=[{"node": n.path(), "whole": True} for n in found[:MANY]], today=True)
        if len(found) != 1:
            return Guard(why=why or "two", options=tuple(n.path() for n in found[:5]))
        of_it = {w for t in (*_tokens(found[0].path().replace("/", "_")), *_called(_types(found[0]))) for w in _words_of(low) if _same(w, t)}
        if [w for w in _words_of(low[:_WHOLE.search(low).start()] + " " + _VERB.split(_WHOLE.search(low).group(0))[0]) if w not in of_it | _STOP | _HERO | _ANY_NODE | _LOOK]:
            return Guard(why="subject")         # "the metal's bump map is locked" isn't all of the metal
        return Guard(targets=[{"node": found[0].path(), "whole": True}], today=True)
    if not found:
        return Guard(why=why if why != "none" else "rule")
    if len(found) > 1 and not _general(low, [t for n in found for t in [*_tokens(n.name()), *_called(_types(n))]]):
        return Guard(why="two")
    if not re.search(_NUM, low) and not share:
        return Guard(why="value")               # a light that "stays off" has no one setting for it
    out, unclear = [], []
    for node in found:
        usual = next((rest for form, *rest in _USUAL if form.search(_types(node))), [])
        fits = []
        for names, unused in usual:
            for name in scene.setting(node, names)[:1]:
                now = _value(node.parm(name))
                want = _share(scene, share, names, [node], unused) if share else amount
                if want and _fits(now, want):
                    fits.append((now != unused, name, want, now))
        used = [f for f in fits if f[0]] or [f for f in fits if share or "value" in f[2]]      # "never above 3" isn't about an intensity left at 1
        if len(used) == 1:
            out.append(_entry(node, used[0][1], used[0][2], used[0][3]))
        else:
            unclear.append((node, fits))
    meant = {_plain(t["parm"]) for t in out}
    for node, fits in unclear:                      # "no light above 6": the setting the other lights use
        same = [f for f in fits if meant == {_plain(f[1])}]
        if len(same) != 1:
            return Guard(why="value", could_be=_could_be(scene, found, low))
        out.append(_entry(node, same[0][1], same[0][2], same[0][3]))
    return Guard(targets=out[:MANY]) if out else Guard(why="value", could_be=_could_be(scene, found, low))


# -- for a decision that is only words -------------------------------------------------------

def as_said(hou, edits) -> List[tuple]:
    """``(edit, what it does in plain names, what the scene's other nodes are called)`` for each edit
    of a node that exists: the parameter without USD's encoding, and its value today."""
    from ..prompts.decision_notes import _called
    from ..panel.prompt_world import _nodes
    nodes = list(_nodes(hou)[0])
    out = []
    for edit in edits or ():
        node = hou.node(str(edit.get("node") or "")) if isinstance(edit, dict) else None
        if node is None:
            continue
        told = {"op": edit.get("op"), "node": node.path(), "type": _types(node)}
        if edit.get("op") == "set_parm":
            name, value = str(edit.get("parm") or ""), edit.get("value")
            told.update(parm=_plain(name), value=value, now=None)
            parm = node.parm(name)
            if parm is not None:
                told["now"] = _value(parm)
        own = _called(told)[0]
        others = {w for n in nodes if n.path() != node.path() for w in _called({"node": n.path()})[0]} - own
        out.append((edit, told, others))
    return out
