"""A request for one thing makes one thing. Anything beyond it is offered, not built.

"Add a rim light" built eight lights, light links, Karma settings and an OUTPUT
null: the local model had picked the tool that lights a subject by role. In the practice runs a
request for one light went that way in most tries too. The tool did what it says; it was the
wrong tool, and an artist then has eight nodes to take out.

``too_much`` holds a call back in two cases, before anything is sent:

* the by-role lighting or a whole scene setup, when the request says nothing that asks for a
  setup. These always build a dozen nodes, so the request has to ask for them;
* a graph that by itself goes past the one light, camera, material or null that was asked for:
  a second light, a camera, render settings, an OUTPUT.

``one`` says what single new thing a request asks for, or None. None holds no graph back, so it
is the answer whenever the words could mean more: two things, a rig, a pair, a link. A setup
that the artist wanted and doesn't get is worse than one light too many.
"""
from __future__ import annotations

import re

REASON = "asked_for_one_thing"
LIGHT, CAMERA, MATERIAL, NULL = "light", "camera", "material", "null"

#: Tools that build a whole setup in one call, and what each one makes.
_WHOLE = {
    "synapse_light_by_role": "seven lights, a dome, light links, Karma settings and an OUTPUT",
    "synapse_solaris_scene_template": "a whole scene: camera, materials, sky, Karma settings and a render node",
}
_CONTEXT = re.compile(r"\A\[Context: [^\]\n]*\]\n")
_PATH = re.compile(r"(?<![\w/.$])[`'\"]?/\w[\w./-]*[`'\"]?")

_NAMED = re.compile(r"\b(named|called|(?:name|call) (?:it|this|that|the \w+))(?: as)? [`'\"]?[\w.-]+[`'\"]?")

_LAMP = (r"(?:(?:dome|distant|rect|disk|sphere|area|eye|hair|back|cylinder|point)?lights?|lamps?|key(?:light)?|fill(?:light)?|rim(?:light)?|kickers?|domes?|bounces?|back ?lights?|top ?lights?|spots?|"
         r"spotlights?|soft ?box(?:es)?|practicals?|catch ?lights?|backlite|hdris?|suns?(?! angle)|sky(?:light)?|(?:light|soft) source|area ?lights?)")
_WORDS = {
    LIGHT: _LAMP,
    CAMERA: r"(?:(?:cameras?|cams?)(?! (?:left|right|side)\b)|lens(?:es)?|viewpoints?|(?:top[- ]down |close[- ]up |wide |low[- ]angle |tight )?shots?(?= of| from| looking)|low angle view)",
    MATERIAL: r"(?:materials?|mats?|shaders?|mtlx)",
    NULL: r"(?:nulls?|locators?|empty)",
}
_KIND = {kind: re.compile(r"\b%s\b" % words) for kind, words in _WORDS.items()}
#: What a thing is made of. "a brushed steel look" asks for a material without the word.
_MATTER = re.compile(r"\b(?:steel|chrome|brass|copper|gold|silver|iron|metal|aluminium|aluminum|wood|oak|pine|walnut|ceramic|"
                     r"porcelain|glass|velvet|leather|plastic|rubber|marble|concrete|clay|stone|fabric|wax|paint)\b")

# One new thing: "a soft key", "one more light", "a second camera"; or the order itself, "drop a null", "add dome".
_NEW = r"(?:a|an|another|one(?: more)?|new|some|single|second|its own)"
_MAKE = (r"(?:add|make|build|create|put|place|drop|give(?: me| it)?|need|want|get(?: me)?|insert|stick|gimme|set ?up|throw|pop|try|use)"
         r"(?: in| on| down)?")
_ADJECTIVES = r"(?:[\w'.-]+ ){0,5}?"
# What stands before a thing that is there already: "the fill", "my key light", "which camera".
_THERE = re.compile(r"\b(?:the|my|this|that|these|those|our|your|his|her|existing|current|other|which|what|every|each|all|any|only)"
                    r" (?:(?!(?:a|an|one|new|another|and|with|add)\b)[\w'-]+ ){0,3}$")
_NOT_NEW = re.compile(r"\b(?:already|existing|as (?:it|they) (?:is|are))\b")
#: What the artist rules out: "no render settings", "nothing else", "don't touch the rest".
_RULED_OUT = re.compile(r"(?:,|\band\b|\bbut\b)?\s*\b(?:nothing else|(?:no|without)(?: (?:any|new|extra|other))? [\w -]{1,24}|(?:don'?t|do not|never|leave|keep)\b.*)$")
_TYPOS = ((re.compile(r"\b(?:lihgt|ligth|lgiht|ligt|lite)(s?)\b"), r"light\1"), (re.compile(r"\b(?:camrea|camera?a|cmaera|camra)(s?)\b"), r"camera\1"),
          (re.compile(r"\b(?:materail|matrial|materal|meterial)(s?)\b"), r"material\1"), (re.compile(r"\bnul\b"), "null"))
#: "a light for bounce", "a distant light for sun": what the one light is for.
_ITS_JOB = re.compile(r"(?<=light) (?:for|as) (?:a |the )?(?:sun|bounce|fill|key|rim|kicker|back ?light)\b(?! light)")
_ASKING = re.compile(r"^(?:why|what|which|how|where|who|when|is|are|does|do|did|has|have|was|were)\b")
_NOT_AN_ADD = re.compile(r"^(?:please |now |then |and |can you |could you )*(?:make (?:the|my|this|that|it)\b(?! (?:a|an)\b)|delete|remove|kill|"
                         r"get rid|rename|move|switch|change|turn|soften|brighten|dim|raise|lower|plug|unplug|disconnect|connect|wire|rotate|"
                         r"scale|hide|show|swap|replace|assign|bypass|reset|set (?!(?:me |us )?up)|more|less)\b")

# More than one thing, or a thing that takes a setup. Any of these, and ``one`` says nothing.
_SEVERAL = re.compile(
    r"\b(?:two|three(?! quarter)|four|five|six|couple|few|several|pair|both|each|every|twins?|various|multiple|separate(?= (?:light|cam|mat|null))|whatever lights?|second one|another one|"
    r"(?:one|a|another) (?:more )?(?:behind|in front|on (?:the )?(?:other|left|right)) (?:and|for)|"
    r"[2-9](?=[ -](?:point|pt|more|new|[\w-]+ )?(?:lights?|cams?|cameras?|materials?|nulls?)\b)|"
    r"three[- ]?point|classic three|3[- ]?(?:point|pt)|not just|the lot|needs? everything|one set|per object)\b")
_SETUP = re.compile(r"\b(?:lighting|relight|light (?:rig|setup|kit)s?|light (?:this|the|my|it)\b(?![^.]* with (?:just |only )?(?:a|an|one)\b)|render[- ]?ready|lit\b|rigs?|setups?|set ?ups?|networks?|"
                    r"turntables?|studio|scenes? (?:setup|from scratch)|starter scene|whole scene)\b")
_A_SETUP_THERE = re.compile(r"\b(?:(?:the|my|this|that|existing|our) (?:[\w-]+ ){0,2}|for (?:the |this |my )?(?:[\w-]+ ){0,2})(?:rigs?|setups?|"
                            r"networks?|lighting|turntables?)\b")
_RENDER = re.compile(r"\b(?:karma|husk|render ?(?:settings?|nodes?|setup|rop)|rop|usd output|output node|aovs?|farm|1080p?|4k|resolution|samples)\b")
#: Light links: which lights reach which thing.
_ROLES = re.compile(
    r"\b(?:light[- ]?link\w*|links?|by role|roles?|set lights?|hero(?: lights?)?|skips?|excludes?|ignores?|"
    r"(?:only|just) (?:lights?|affects?|hits?|touch(?:es)?|on)|(?:lights?|affects?|hits?|touch(?:es)?|for)(?: [\w/]+){0,3} only|"
    r"(?:doesn'?t|does not|don'?t|do not|not|never|without)(?: \w+)? (?:touch|hit|light|affect|spill\w*|reach)\w*(?: on(?:to)?)?(?! (?:(?:the )?(?:rest|others?|anything|existing)|my|what)\b)|"
    r"(?:lights?|key|rim|fill) of (?:its|their) own|own lights|(?:off|away from) (?:the )?(?:hero|background|backdrop))\b")
#: Words that may say where in the network. "behind the vase" is a place in the scene; it counts too.
_A_PLACE = re.compile(r"PATH|\b(?:after|before|between|below|above|under(?:neath)?|behind|beside|next to|in ?to|onto|inside|in front|ahead of|"
                      r"following|upstream|downstream|(?:un|dis)?connect\w*|(?:un)?wir(?:e|ed|ing)|loose|floating|by itself|on its own|separate(?:ly)?|"
                      r"branch|inputs?|outputs?|merge|switch|chain|stream|subnet|display(?:ed)?|bypass\w*|end|start|top|bottom|for later)\b")
_AND = re.compile(r"\s*(?:,|;|\+|&|/|\band\b|\bplus\b|\bthen\b|\bwith\b|\bas well as\b|\balso\b)\s*")
_YES = re.compile(r"\W*(?:yes|yep|yeah|ok(?:ay)?|sure|please do|do (?:it|that|so)|go(?: ahead| for it)|sounds good|build it|all of (?:it|them)|perfect)\b.{0,40}\Z",
                  re.S)


def _plain(request: str) -> str:
    text = _CONTEXT.sub("", request or "").replace("\u2019", "'").lower()
    text = _PATH.sub("PATH", text)
    text = _NAMED.sub(r"\1 NAME", text)       # "a light called bounce" is one light, not a light and a bounce
    for wrong, right in _TYPOS:
        text = wrong.sub(right, text)
    return re.sub(r"[ \t]+", " ", text).strip()


def _clauses(text: str):
    """The parts that may ask for something new: no question, nothing about what is there."""
    for part in re.split(r"[.!?;:]+(?:\s|\Z)|\n+| but |, (?:i|we|just|so|because|since|before|when|while) ", text):
        part = _ITS_JOB.sub("", _RULED_OUT.sub("", re.sub(r"^\W+", "", part)))
        if part and not _ASKING.match(part) and not _NOT_AN_ADD.match(part):
            yield part


def _new_things(clause: str):
    """``(kind, words)`` for each thing the clause asks to be made."""
    found = []
    named = sorted(((m.start(), kind, m) for kind, words in _KIND.items() for m in words.finditer(clause)), key=lambda n: n[0])
    for _at, kind, match in named:              # in the order said: "camera + dome light" joins the light to the camera
        before, after = clause[:match.start()], clause[match.end():]
        if _THERE.search(before) or re.match(r"(?:'s| (?:is|are|was|looks?|needs?|feels?|has)\b)", after):
            continue
        new = re.search(r"\b%s %s$" % (_NEW, _ADJECTIVES), before) or re.search(r"\b%s %s$" % (_MAKE, _ADJECTIVES), before)
        if not new and re.match(r" (?:lop|node)\b", after):        # "light node: set ..." is there, "a light node" is new
            continue
        opens = re.fullmatch(_ADJECTIVES.replace("5", "3"), before)
        joined = found and re.search(_AND.pattern + _ADJECTIVES + r"$", before)
        if new or opens is not None or joined:
            found.append((match.start(), match.end(), kind, match.group()))
    # "light source", "area light", "key light", a dome with an hdri, a view through a lens: one thing in two words.
    found.sort()
    for about, thing in (("hdri", LIGHT), ("lens", CAMERA)):
        if sum(kind == thing and not said.startswith(about) for _a, _b, kind, said in found):
            found = [f for f in found if not f[3].startswith(about)]
    things, end = [], -1
    for start, stop, kind, said in found:
        if things and things[-1][0] == kind and start - end <= 1:
            end = stop
            continue
        things.append((kind, said))
        end = stop
    return things


def one(request: str):
    """The one new thing this request asks for: "light", "camera", "material" or "null". Else None."""
    text = _plain(request)
    if not text or len(text) > 600:
        return None
    asked = " . ".join(c for c in _clauses(text) if not _NOT_NEW.search(c))
    if _SEVERAL.search(asked) or _RENDER.search(asked) or _ROLES.search(text) \
            or _SETUP.search(_A_SETUP_THERE.sub(" ", asked)):
        return None
    things = [thing for clause in asked.split(" . ") for thing in _new_things(clause)]
    kinds = [kind for kind, _said in things]
    matter = {m.group() for m in _MATTER.finditer(asked)}
    if matter and not kinds and len(matter) == 1 and not re.search(r"\b(?:on|assign) the existing\b", text):
        return MATERIAL
    if len(kinds) != 1 or (matter and kinds[0] != MATERIAL) or len(matter) > 1:
        return None
    return None if re.search(r"(?:s|es)$", things[0][1]) and things[0][1] not in ("lens",) else kinds[0]


def names_no_place(request: str) -> bool:
    """Whether the request says nothing of where in the network its new nodes go."""
    text = _plain(request)
    return bool(text) and not _A_PLACE.search(text)


def says_object_level(request: str) -> bool:
    """Whether the words name /obj, or a renderer that looks there."""
    return bool(re.search(r"/obj\b|\bobj\b|\bobject[- ]level\b|\bmantra\b", _CONTEXT.sub("", request or ""), re.I))


def _several_kinds(request: str) -> bool:
    """"a camera, a key and a brass material": a whole scene may be the way to give that."""
    return len({kind for clause in _clauses(_plain(request)) for kind, _said in _new_things(clause)}) > 1


def wants_a_setup(request: str) -> bool:
    """Whether the words ask for more than one light: a rig, several lights, or lights by role."""
    text = _plain(request)
    if _YES.match(text):
        return True                 # a yes to what was offered: the offer said what it is
    text = " . ".join(c for c in re.split(r"[.!?;]+(?:\s|\Z)|, (?=(?:i|we|just) )", text) if not re.search(r"\b(?:already|existing)\b", c))
    rest = _A_SETUP_THERE.sub(" ", text) if not re.search(r"\b(?:build|make|create|set up|need|want|give)\b[^.]*\b(?:rig|setup|lighting)", text) else text
    asked = " . ".join(_clauses(text))
    return bool(_ROLES.search(text) or _SETUP.search(rest) or _SEVERAL.search(asked)
                or len([1 for clause in _clauses(text) for kind, said in _new_things(clause)
                        if kind == LIGHT]) > 1
                or re.search(r"\b(?:add|build|make|create|need|want|give|some|new|more|with) (?:[\w-]+ ){0,3}lights\b", asked))


# --- what a call would make -------------------------------------------------------------------

def _kind_of(node_type, name=""):
    kind = str(node_type or "").lower().split("::")[0].rsplit("/", 1)[-1]
    if kind in ("lightlinker", "lightmixer", "lightfilterlibrary"):
        return "light links"
    if kind.endswith("light") or kind in ("karmaphysicalsky", "karmaskydomelight"):
        return LIGHT
    if kind == "camera" or kind == "cam":
        return CAMERA
    if kind.startswith(("karmarender", "rendersettings", "rendergeometrysettings", "renderproduct", "renderpass")):
        return "render settings"
    if kind.startswith(("usdrender", "usd_rop", "karma")) or kind in ("rop_usd",):
        return "a render node"
    if kind == "null":
        return "an OUTPUT" if str(name or "").upper() in ("OUT", "OUTPUT", "RENDER") else NULL
    return None


def makes(tool: str, given) -> list:
    """The kinds of thing this call would make, one entry each; "?" where a template decides."""
    if not isinstance(given, dict):
        return []
    if tool == "houdini_create_node":
        kind = _kind_of(given.get("type") or given.get("node_type"), given.get("name") or given.get("node_name"))
        return [kind] if kind else []
    if tool in ("synapse_place_camera", "synapse_place_light"):
        return [] if given.get("camera") else [CAMERA if tool.endswith("camera") else LIGHT]
    if tool != "synapse_solaris_build_graph" or given.get("dry_run") is True:
        return []
    nodes = given.get("nodes")
    kinds = [_kind_of(spec.get("type"), spec.get("name") or spec.get("id")) for spec in (nodes if isinstance(nodes, list) else ())
             if isinstance(spec, dict) and not spec.get("existing")]
    if given.get("template") in ("lighting_rig", "hdri_lighting"):
        kinds.append("?")
    return [kind for kind in kinds if kind]


def too_much(request: str, tool: str, given):
    """``{"asked", "makes"}`` when this one call builds past what was asked, else None.

    It looks at nothing but the call. An earlier version also counted what the request had made
    before, and took the call it was asked about, already in the chat, for one of those."""
    try:
        if tool in _WHOLE:
            if wants_a_setup(request) or (tool == "synapse_solaris_scene_template" and _several_kinds(request)):
                return None
            return {"asked": one(request), "makes": _WHOLE[tool], "whole": True}
        kinds = makes(tool, given)
        asked = one(request) if kinds else None
        if asked is None:
            return None
        if "?" in kinds:
            return {"asked": asked, "makes": "several lights, Karma settings and an OUTPUT", "whole": True}
        extra = [kind for kind in kinds if kind != asked and not (asked == NULL and kind == "an OUTPUT")]
        count = len(kinds) - len(extra)
        if count > 1:
            extra.insert(0, "%s %ss" % (count, asked))
        if not extra:
            return None
        said = [k if k in ("render settings", "light links") or k[0].isdigit() or " " in k else "a " + k for k in dict.fromkeys(extra)]
        return {"asked": asked, "makes": " and ".join([", ".join(said[:-1]), said[-1]] if len(said) > 1 else said), "whole": False}
    except (AttributeError, IndexError, KeyError, TypeError, ValueError):  # a broken call is for the tool to answer
        return None


def refusal(found) -> str:
    """What the model is told. Short: a small model is shown 300 characters of an error."""
    asked = "one %s" % found["asked"] if found["asked"] else "no whole setup"
    if found["asked"] == LIGHT or not found["asked"]:
        way = "Send one light with synapse_place_light."
    else:
        way = "Send only the %s." % found["asked"]
    return ("The artist asked for %s. This makes %s, so nothing was built. %s Then offer the rest in your reply."
            % (asked, found["makes"], way))


def status(found) -> str:
    """What the artist sees in the tool row."""
    return "Stopped a bigger build: you asked for %s." % ("one %s" % found["asked"] if found["asked"] else "less than that")
