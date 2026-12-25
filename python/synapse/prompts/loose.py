"""A second reading, for a request put the long way round or typed in a hurry.

"The chair won't read until there's a key and fill on it" asks for lights, and so does
"chair needs lihgts". ``plainer`` rewrites such a line into the plain order it amounts to,
and ``reader`` reads that. A guess about wording is still a guess, so nothing read this
way ever changes the scene without a yes (see ``reader.read``).
"""
from __future__ import annotations

import difflib
import re

from . import words
from .world import World

#: Something that is really forbidden, put off, supposed or reported stays with the model.
_STOP = re.compile(
    r"\b(?:don't|dont|do not|please don't|never|stop|avoid|hold off|not yet|no need to|tomorrow|tonight|later|next (?:week|time)|eventually|someday|"
    r"what if|wondering (?:if|whether|what|how)|how (?:do|does|would|can|many|much)|why|should (?:i|we)|would it help|if (?:i|we|you|they) (?!can\b|could\b)|"
    r"already|used to|yesterday|last (?:week|time|night|shot|show|version)|said|says|told|asked|once (?:i|we|the|it)|after (?:i|we|the|lunch|that)|"
    r"(?:i|we)(?:'ll| will|'m going to| am going to|'re going to| might| may|'ve| have (?:lit|made|added|built|put|set|scattered|imported))|"
    r"physics|simulat\w*|animat\w*|texture\w*|between|instead of|todo|to-do|translate|should live|as an? (?:sdf|vdb|volume|proxy|reference)|stays?|staying|not going|afterwards?|then)\b|\bafter$")
_NEED = r"(?:needs?|wants?|must (?:have|get|be|look like|look)|has to (?:have|get|be|sit in|look like)|has got to (?:have|be)|should (?:have|get|be|look like)|deserves?|is (?:missing|lacking|begging for|crying out for)|could (?:use|do with|have|be))"

#: "nothing works until there's a key light": the last part is the order.
_UNTIL = re.compile(r"\b(?:won't|can't|cannot|can not|couldn't|isn't going to|nothing|nobody|no one)\b[^.;!?]*?\b(?:until|till|before|without|unless)\b(?= (?:there(?:'s| is| are)|it (?:has|gets)|a |an |some |karma\b|the render settings))")
_REWRITES = tuple((re.compile(a, re.I), b) for a, b in (
    (r"\bthere(?:'s| is| are) (?=an? |some |key |lights?\b|\d)", "add "),
    (r"\bkarma (?:is|gets) (?:configured|set up|in place)\b", "add karma settings"),
    (r"^(?:so )?what (.+?) (?:is missing|needs|wants|lacks) is\b", r"\1 needs"),
    (r"\b(?:i'd|i would|we'd|we would) (?:really )?(?:love|like) (?:to )?(?:see|have|get|judge)?\b", "please "),
    (r"\bit (?:would|'d) be (?:great|good|nice|lovely|perfect|ideal|helpful) (?:if|to have|to get|to see)\b|\bis there (?:any|a) (?:chance|way)(?: of| that)?\b|\bany chance(?: of| that)?\b", "please "),
    (r"\b(?:keep|make|get|have) (?:us|me|this) (?:a|an)\b", "add a"),
    (r"\b(?:could|can|would|have) karma (?:look|render|see)\b", "add karma settings"),
    (r"\bfull(?:y)? metal(?:ness|lic)?\b", "metalness 1"),
    (r"\b(?:glaze|lacquer|enamel|paint job|finish)\b", "material"),
    (r"\b(?:no need for|leave) (?:the |a |any )?rim(?: light)?(?: (?:out|off))?\b|\b(?:minus|skip|without|lose|ditch|drop) (?:the |a |any )?rim(?: light)?\b", "no rim"),
    (r"\brim and all\b", "with rim"),
    (r"\b(?:none|not one) of (?:them|those) (?:leaning|tilt\w*|tipp\w*)\b|\ball (?:of them )?(?:standing )?(?:straight up|upright)\b", "upright"),
    (r"\bto (?:look|see|work) through yet\b", " "),
))
#: Asides that would otherwise read as a condition, a comparison or an edit.
_NOISE = tuple((re.compile(a, re.I), b) for a, b in (
    (r"\b(?:instead of|rather than) (?:being )?(?:unshaded|bare|default|gray|plain)\b", " "),
    (r"\b(?:to match|for now)\b(?=[ ,.]|$)", " "),
    (r"\bmaybe (?=\d)", ""),
    (r",? before i can (?:show|send|use|judge)[^.,;:]*", " "),
    (r"\b(?:so (?:that )?i can|i(?:'d| would) like to|to) (?:judge|see|show off|check) (?:the|its|those) (?:bevels|edges|scale|details?|curves|shape)(?: (?:on|of) (?=(?:the|my|this)\b))?", " "),
    (r"\bsave it as (?=\w+)", "called "),
    (r"^([^.!?]*) is missing is (?:a |some )?(light|camera|material)s?\b[.!]?", r"\1 needs \2."),
))
_LANDS = (r"(?:exists? only|only exists?|lives?|sits?|is|are) (?:over )?in sops\b|\b(?:show up|appear|land|be|come in|turn up|end up) (?:in|on) (?:solaris|the stage|lops|here)\b|"
          r"\b(?:needs?|wants?) (?:it|them|this|that) (?:in|on) (?:solaris|the stage|lops)\b|\b(?:finished|done|ready|approved)\b[^.]*\b(?:in|on) (?:here|the stage)\b|\bpull (?:it|them) across\b")

_WORDS = """light lights lighting rig dome fill camera karma settings render rough roughness metal metalness material shader metallic matte glossy
    chrome gold silver copper brass bronze aluminum steel plastic rubber scatter spread random upright copies stage solaris import
    lens resolution table ground around over across network workspace selected cache report scene through surface saved node""".split()
_KNOWN = frozenset("""scatr:scatter krma:karma krama:karma stge:stage lgt:light lites:lights lite:light evrything:everything blk:black grn:green wht:white yel:yellow lgts:lights lgting:lighting shdr:shader shd:shader mat:material nw:new abt:about
    rgh:roughness mtl:metalness cam:camera wats:what's whats:what's wkspace:workspace wkspc:workspace std:standard rendersettings:render_settings sopimport:import sel:selected
    ovr:over arnd:around rnd:random bg:background ntwk:network thru:through rez:resolution res:resolution geo:geometry""".split())
_SHORTHAND = {a: b.replace("_", " ") for a, b in (pair.split(":") for pair in _KNOWN)}
_METALS = r"(?:gold|silver|copper|brass|bronze|chrome|steel|aluminum|aluminium|iron|titanium)"


def _spelled(line: str, world: World) -> str:
    """Shorthand written out, and near misses of words that mean something here put right."""
    here = {w for k in world.things for w in re.findall(r"[a-z]{4,}", k.path.rsplit("/", 1)[-1].lower())}
    fine = here | set(_WORDS) | words.FILLER | set(words.COLORS)

    def one(hit):
        word = hit.group().lower()
        if word in _SHORTHAND:
            return _SHORTHAND[word]
        if len(word) < 5 or word in fine or word.rstrip("s") in fine or word.endswith(("ing", "ed", "er")):
            return hit.group()
        near = difflib.get_close_matches(word, sorted(here | set(_WORDS)), 2, 0.8)
        return near[0] if near and sorted(near[0])[:-1] != sorted(word) else hit.group()
    line = re.sub(r"(?<![\w/.])[A-Za-z']+(?![\w/]|\.\w)", one, line)
    line = re.sub(r"\bw (?=rim|dome|key|a )", "with ", line)
    line = re.sub(r"(?<=[a-z]) 4 (?=the |my )", " for ", line)
    line = re.sub(r"\b(?:2|to|->) ?(?:lops?|stage)\b(?=$|[ ,.])|-> lops?\b", "to the stage", line)
    line = re.sub(r"\bin to\b", "into", line)
    line = re.sub(r"(\w) > (\w)", r"\1 onto the \2", line)
    line = re.sub(r"([a-z]) ?-> ?(?=[a-z])(?!stage|lops?\b|solaris)", r"\1 onto the ", line)
    return re.sub(r"\br (?=0?\.\d)", "roughness ", re.sub(r"\bx ?(\d+)\b", r"\1", line))


_STARTS = re.compile(r"[,.;!?]\s+(?:(?:so|and|but|please|then|and so|for that) )*(?=(?:can|could|let's|give|get|add|set|put|make|build|i want|i need|we need|xpu|cpu|a |an |some)\b)|"
                     r"[,.]\s+so (?=\w)", re.I)


def _order(line: str) -> tuple[str, str]:
    """The part that asks, and the remark before it."""
    cuts = [m for m in _STARTS.finditer(line)]
    for cut in reversed(cuts):
        head, tail = line[:cut.start()], line[cut.end():]
        if len(tail.split()) >= 3:
            return tail, head
    return line, ""


_TOPIC = re.compile(r"\b(?:cameras?|cams?|lights?|materials?|shaders?|karma)\b", re.I)


def _about(remark: str) -> "str | None":
    """What a remark is about, when the scene has nothing by that name: "The rug looks far too tidy"."""
    found = re.match(r"\W*(?:the|that|this|our|my|an?) (?:(?:empty|bare|whole|big|small) )?([a-z]\w+) (?:looks?|is|won't|feels?|seems?|needs?|has|can't)\b", remark, re.I)
    return "the " + found.group(1) if found and not _TOPIC.search(found.group(1)) else None


def _named(text: str, world: World):
    from . import reader
    found = tuple(dict.fromkeys(p for _, _, p in words.mentions(words.Text(text), reader._subjects(world))))
    return found[0] if len(found) == 1 else None


def plainer(line: str, world: World) -> "str | None":
    """The line as a plain order, or None when it says nothing that can be put plainer."""
    said = words.norm(line)
    for noise, plain in _NOISE:
        said = noise.sub(plain, said)
    if _STOP.search(re.sub(r"\bkeeps asking for\b", "", said.lower())) or len(said.split()) > 45:
        return None
    text = _spelled(said, world)
    low = text.lower()
    until, before = _UNTIL.search(low), ""
    if until:
        before = text[:until.end()]
        text = "please add" + text[until.end():]
        text = re.sub(r"^please add there(?:'s| is| are)", "please add", text)
    if re.match(r"(?:when|while|does|do|did|is|are|was|has|which|where|who)\b(?! there (?:any|a) (?:chance|way))", low) and not until:
        return None
    order, remark = _order(text)
    if remark and re.match(r"(?:so )?(?:full|fully|about|around|roughness|metalness|\d)", order):
        order, remark = text, ""
    meant = False
    if remark and not _TOPIC.search(order):
        topic = _TOPIC.search(remark)
        one = re.search(r"\b(?:one|another)\b(?! of)", order)
        if topic and one:
            meant = True
            order = order[:one.start()] + topic.group().rstrip("s") + order[one.end():]
        elif topic and (until or re.search(r"\brig\b", order)) or re.search(r"\bmaterial\b|\bglaze\b", remark):
            order, remark = text, ""
    remark = (before + " " + remark).strip()
    out = order
    for pattern, plain in _REWRITES:
        out = pattern.sub(plain, out[:1].lower() + out[1:])
    out = re.sub(r"\b%s\b" % _NEED, "please add", out, count=1) if not re.match(r"(?:please )?(?:add|put|give|set|make|build|get)\b", out) else out
    # "The crate is bare. A red one, please": the remark holds the thing.
    subject = (_named(remark, world) or _about(remark)) if remark and not _named(out, world) else None
    if subject and (meant or re.search(r"\b(?:it|that|this|them|one|there)\b", out)):
        out = re.sub(r"\b(?:over|across|around|on|onto|at|of) (?:it|that|this|there)\b", lambda m: "%s %s" % (m.group().split()[0], subject), out, count=1)
        if subject not in out:
            out += " on " + subject
    out = _setups(out, remark, world)
    out = " ".join(re.sub(r"\bplease (?=.*\bplease\b)", "", out).split()).strip(" ,.!?")
    return out if out and out.lower() != words.norm(line).lower().strip(" ,.!?") else None


def _setups(out: str, remark: str, world: World) -> str:
    low, whole = out.lower(), (remark + " " + out).lower()
    if re.search(r"\b(?:random\w*|scatter\w*|cop(?:y|ies)|over and over)\b", whole):
        pass
    elif re.search(_LANDS, whole) or re.search(r"\bimport\b|\bto the stage\b", low):
        path = re.search(r"/obj/[\w/.]*\w", whole)
        spot = re.search(r"(?<![\w/])/(?!obj/)[a-z]\w*(?:/\w+)+", remark + " " + out)
        what = path.group() if path else "selected" if re.search(r"\bselected|\bthis\b", whole) else _model(whole, world)
        if what:
            return "import %s to the stage%s" % (what, " at " + spot.group() if spot else "")
    if re.search(r"\bcam(?:era)?\b", low) and not re.search(r"\d ?(?:mm|mil)", low):
        lens = re.findall(r"(?<![\w./-])(?<!shot )(?<!frame )(?<!version )(?<!take )(?<!scene )(?<!seq )(?<!sh )(?<!iso )\d{2,3}(?![\w./-]|\.\d| ?(?:units?|met(?:er|re)s?|cm|feet|ft|frames?|fps|degrees?|samples?|%))", low)
        if len(lens) == 1:
            out = re.sub(r"(?<![\w./])%s(?![\w./])" % lens[0], lens[0] + "mm", out)
    if re.search(r"\brig\b", low) and re.search(r"\b(?:rim|key|fill|dome|lookdev|light\w*|dark)\b", whole) and not re.search(r"\blight(?:s|ing)? rig\b", low):
        return re.sub(r"\brig\b", "light rig", out, count=1)
    number = re.search(r"(?<![\w./-])\d(?:[\d,]*\d)?(?![\w./]*\w)", low)
    many = number.group() + " " if number else ""
    up = " upright" if "upright" in low else ""
    had = re.search(r"\b(?:if )?(?:the |that )?(\w+) (?:had|has|have|with|gets) (?:some |a few |a lot of )?(\w+) (?:scattered|strewn|spread(?: out)?|sprinkled|all) (?:over|around|across|on)(?: (?:it|there|top))?\b", low)
    if had:
        thing = had[1] if had[1] not in ("it", "that", "this") else (_about(remark) or "it").replace("the ", "")
        return "scatter %s%s on the %s%s" % (many, had[2], thing, up)
    many_on = re.match(r"\W*(?:some )?(\w+s) (?:on|over|across|all over) (?:the )?(\w+)\b(?=.*(?<![\w.])\d)(?=.*\b(?:tilt\w*|lean\w*|upright|random\w*|align\w*)\b)", low)
    if many_on:
        lean = " tilted with the surface" if re.search(r"\b(?:tilt|lean|align)", low) else up
        return "scatter %s%s on the %s%s" % (many, many_on[1], many_on[2], lean)
    strewn = re.search(r"\b(?:\d[\d,]*) ([a-z]+(?: [a-z]+)?) (?:strewn|spread|scattered|around) ?(?:over|around|across|on)? (?:it|(?:the )?/?[\w/]+)\b", low)
    where = _named(remark, world) or _about(remark)
    if strewn and where and re.search(r"\b(?:it|there)\b", whole):
        return "scatter %s%s on %s%s" % (many, strewn[1], where, up)
    spread = re.search(r"\bcopy (?:the )?(\w+) (?:onto|over|on|across) (?:the )?(\w+) (\d+) times\b", low)
    if spread:
        return "scatter %s %s copies on the %s" % (spread[3], spread[1], spread[2])
    cover = re.search(r"\bcover (?:the )?(\w+) (?:in|with) (\w+)\b", low)
    over = re.search(r"\b(?:have |had |with |needs )?([\w ]*?\w+?)s? (?:scattered|strewn|spread(?: out)?|sprinkled|all) (?:over|around|across|on|all over)\b", low)
    number = re.search(r"(?<![\w./-])\d[\d,]*(?![\w./])", low)
    if cover:
        return "scatter %s%s on the %s%s" % (number.group() + " " if number else "", cover[2], cover[1], " upright" if "upright" in low else "")
    if over or re.search(r"\brandom\b", low):
        if not re.search(r"\bscatter", low):
            return "scatter " + re.sub(r"\b(?:scattered|strewn|spread(?: out)?|sprinkled|random(?:ly)?)\b", "", out)
    metal = re.search(r"\b(?:brushed |bare |polished )?(%s)\b" % _METALS, low)
    if metal and "metalness" not in low and "not metal" not in low:
        out += " metalness 1"
    if (metal or re.search(r"\b(?:%s)\b" % "|".join(words.COLORS), low)) and not re.search(r"\b(?:material|shader|lights?|camera|scatter\w*)\b", low):
        out += " new material"
    if re.search(r"\b(?:xpu|cpu|\d{3,4} ?x ?\d{3,4}|1080p|720p|uhd)\b", low) and "karma" in whole and "karma" not in low:
        out = "karma settings " + out
    if re.search(r"\bkarma\b", low) and not re.search(r"\d{3,4} ?x ?\d{3,4}", low):
        size = re.search(r"\b\d{3,4} ?x ?\d{3,4}\b", remark)
        if size:
            out += " " + size.group()
    return out


def _model(low: str, world: World) -> "str | None":
    """The one geometry network in /obj that a word names."""
    said = set(re.findall(r"[a-z0-9]+", low))
    found = []
    for k in world.things:
        if k.path.count("/") == 2 and k.path.startswith("/obj/"):
            parts = set(re.split(r"[_\d]+", k.path.split("/")[2].lower())) - {"", "geo", "obj"}
            if parts & said or k.path.split("/")[2].lower() in low:
                out = k.path + "/OUT"
                found.append(out if any(n.path == out for n in world.things) else k.path)
    return found[0] if len(set(found)) == 1 else None
