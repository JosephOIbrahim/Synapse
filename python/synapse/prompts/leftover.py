"""What a setup would leave out of a line, or read the wrong way round.

"The red crate should be bigger" holds a color and a prim, so a red material was offered,
and "should be bigger" went unread. A setup is offered only when it covers the line:
every color, every thing and every wish in it. If not, the model gets the line whole.

``says`` names the first word that shows it, for the reason in ``Reading.why``. It only looks
at the typed line and at what the setup would be built with.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Mapping

from . import words
from .world import World

_METALS = "gold|golden|silver|copper|bronze|brass|steel|chrome|iron|titanium|alumini?um"
_COLOR = (r"(?:%s|pink|cyan|magenta|violet|beige|navy|maroon|crimson|turquoise|lime|olive|cream|ivory|tan|amber|lavender|indigo|burgundy|charcoal|peach|mint|"
          r"%s)" % ("|".join(sorted(words.COLORS, key=len, reverse=True)), _METALS))
_LOOK = r"(?:%s|metal|metallic|plastic|rubber|glossy|shiny|matte|rough|smooth|dull|glass|wooden|flat|dark|bright)" % _COLOR
_STUFF = r"(?:colou?rs?|materials?|shaders?|mtlx|paint|plastic|rubber|metal|metallic|steel|coat|finish|look|version|one|tint|shade|gloss|matte|clay|ceramic|surface|lacquer|enamel|kind|sort|type)"
#: Looks that no setup here has: they need a texture, another node, or a change over time.
_BEYOND = re.compile(
    r"\b(?:textur\w+|patterns?|patterned|strip(?:es?|ed|y)|checker\w*|chequer\w*|tiles?|tiled|tiling|dots?|dotted|spots|speckl\w+|marbled?|marbling|wood(?:en)?(?: ?grain)?|barn ?wood|oak|walnut|pine|leather|denim|velvet|fabric|"
    r"fur|fuzzy|moss\w*|rust\w*|patina|dirt\w*|dust\w*|grim[ey]\w*|mud\w*|stain\w*|scratch\w*|scuff\w*|dent\w*|crack\w*|chip(?:s|ped|ping)?|peel\w*|worn|wear|weather\w*|aged?|aging|scorch\w*|burnt|"
    r"engrav\w*|emboss\w*|bump\w*|displac\w*|carv\w*|logo|label|decals?|stickers?|letter\w*|text|graffiti|"
    r"glow\w*|emi(?:t|ssion|ssive)\w*|neon|iridescen\w*|pearl\w*|opal\w*|translucen\w*|transparen\w*|see[- ]through|opacity|refract\w*|subsurface|sss|velvety|glitter\w*|sparkl\w*|flak\w+|"
    r"gradients?|fades?|fading|blend\w*|ramp|half and half|two[- ]tone|"
    r"flicker\w*|puls(?:e|es|ing)|blink\w*|strob\w*|wobbl\w*|shak(?:e|es|ing|y)|spin(?:s|ning)?|orbit\w*|animat\w*|mov(?:e|es|ing)|mov\w* (?:in|out|with)|follow\w*|track(?:s|ing)?|dolly|pan(?:s|ning)?|rack focus|handheld|"
    r"gobos?|volumetric\w*|fog\w*|haze|hazy|god ?rays?|caustics?|fireflies|puddles?|water|wet|ice|icy|snow\w*|frost\w*|smok[ey]\w*|fire|flames?)\b")
#: Changes to something that is there: another size, place or number, or none of it.
_CHANGES = re.compile(
    r"\b(?:bigger|smaller|larger|taller|wider|thinner|thicker|longer|heavier|lighter|darker|brighter|dimmer|warmer|cooler|softer|harder|sharper|closer|further|farther|higher|lower|shinier|glossier|rougher|smoother|cleaner|redder|bluer|greener|"
    r"less|fewer|thin out|tone(?:d)? down|(?<!not )too (?!easy\b|please\b|to\b|thanks\b|much to ask\b)\w+|not (?:as|so) \w+|"
    r"shrink|enlarge|scale|resize|stretch|squash|bend|twist|rotate|tilt|turn (?!(?:it|this|that|(?:the |my |our )?\w+) (?:(?:in)?to|%s)\b)|flip|lean|nudge|slide|shift|raise|lower|lift|drop (?:it|them|the \w+) (?:down|to|by)|stack|align|line (?:up|them)|"
    r"swap|replace|remove|delete|get rid|erase|hide|(?:lose|kill) the (?!rim\b|back ?light\b)|take (?:off|away|out)|has to go|clean up|fix the|"
    r"split|merge|cut|crop|trim|melt\w*|break\w*|shatter\w*|explod\w*|bevel|smooth out|subdivid\w*|clump\w*|everything but|\w+ should light|fall(?:s|ing)?(?! (?:apart|flat)\b)|(?:random|different|varied|mixed) (?:sizes?|scales?|heights?)|variations?|vary|variety|contrast|one by one|dim (?:it|them|the|over|down|out|as|when)|brighten|darken|drips?|dripping)\b" % _COLOR)
#: Only a part of the thing, or the look of another one. A material goes on all of it.
_PART = r"(?:edges?|corners?|legs?|arms?|head|face|eyes?|hands?|feet|foot|shoulders?|chest|visor|seat|handle|neck|lid|shade|bulb|planks?|panels?|joints?|trim)"
_PARTS = re.compile(
    r"\b(?:(?:the )?same (?:\w+ )?(?:\w+ )?as|match\w* (?:it|the|that|this|its|his|her|their|\w+'s)|same as|like the|copy the \w+(?:'s)? (?:colou?r|look|material)|instead of (?!(?:being )?(?:unshaded|bare|default|gray|grey|plain)\b)|separate|"
    r"only the|just the|except(?: for)? the|half (?:of )?the|half of|rims?|the (?:top|bottom|left|right|front|back|inside|outside|upper|lower|other) (?:half|part|side|edge|corner|third|bit)|"
    r"%s (?:of|on) (?:the|this|that)|(?:the|this|that|its|his|her|their|\w's) %s|shadows?|reflections?|highlights?)\b" % (_PART, _PART))
#: Lights that are there already, or a mood that the plain rig doesn't have.
_LIGHTS_HERE = re.compile(r"\blights (?:feel|look|go|keep|come|turn|stay|flash)\b|\bthe lights (?:should|need)\b|"
                          r"\b(?:sunset|sunrise|dawn|dusk|golden hour|moon\w*|candle\w*|stormy|overcast|horror|noir|spooky|disco|christmas)\b")
#: How copies lie on what they are spread over. The scatter setup knows these.
_SPREAD = re.compile(r"\b(?:dot|dots|dotted|spots|follow\w*|align\w*|tilt\w*|lean\w*|clumps?|break\w* (?:it|that|this) up)\b")


def _names_of(values: Mapping[str, Any]) -> set:
    return {w for v in values.values() if isinstance(v, str) for w in re.findall(r"[a-z]+", v.lower())}


def says(line: str, action: str, values: Dict[str, Any], world: World, asks: str = "") -> str:
    """The first word that the setup would leave out, or "". ``asks``: what its card still asks for."""
    low = words.norm(line or "").lower()
    named = _names_of(values)
    low = re.sub(r"(?<!\w)/\S+|\b\w+_\w+\b|\bon top of\b", " ", low)
    if action == "scatter_copies":
        low = _SPREAD.sub(" ", low)
    beyond = next((m.group() for m in _BEYOND.finditer(low) if m.group() not in named and not _tells(low, m.start())), "")
    if beyond:
        return beyond
    if action == "material":
        return _material(low, values, named) or _first(_PARTS, low) or _first(_CHANGES, low) or _noun(line, action, world, asks)
    if action == "camera" and _first(_ONE_PART, low):       # "base" and "back" are also said of other things, so they are no unknown nouns
        return _first(_ONE_PART, low)
    if action == "light_rig":
        low = re.sub(r"\btoo (?:dark|black|dim)\b", " ", low)
        there = _LIGHTS_HERE.search(low)
        if there and not _tells(low, there.start()):
            return there.group()
    odd = next((m.group() for m in re.finditer(r"\b%s\b" % _COLOR, low) if m.group() not in named | {"black"} and not _tells(low, m.start())), "")
    return odd or _first(_CHANGES, low) or _noun(line, action, world, asks)


_ONE_PART = re.compile(r"\b(?:at|on|near|of|to|by|see|and|around) the (?:base|back)\b(?! (?:of the )?(?:wall|ground|scene|set|stage|room|light))|\b(?!(?:it|let|that|he|she|what|who|there|here)')\w+'s? (?:base|back)\b(?! (?:to|at|in|on|off|from|with)\b)")


def _first(words_: "re.Pattern[str]", low: str) -> str:
    return next((m.group().strip() for m in words_.finditer(low) if not _tells(low, m.start())), "")


def _tells(low: str, at: int) -> bool:
    """The word is in a sentence of its own that asks for nothing."""
    start = max((m.end() for m in re.finditer(r"[.!?;](?=\s)", low[:at])), default=0)
    end = re.search(r"[.!?;](?=\s|$)", low[at:])
    part = low[start:at + end.start() if end else len(low)]
    return (start > 0 or bool(end and low[at + end.end():].strip())) and not words.WISHES.search(part)


def _material(low: str, values: Mapping[str, Any], named: set) -> str:
    shade = values.get("base_color")
    shade = shade.lower() if isinstance(shade, str) else ""
    same = {"grey": "gray", "golden": "gold"}
    for hit in re.finditer(r"\b%s\b" % _LOOK, low):
        if re.search(r"\bdefault $", low[:hit.start()]):
            continue                                # "still default gray" is no color of its own
        word = same.get(hit.group(), hit.group())
        color = bool(re.fullmatch(_COLOR, hit.group()))
        verb = re.match(r" (?:%s)?(?: ?\w+)?,? (?:looks?|is|needs?|feels?|reads?|has|keeps?|should|could|can)\b" % _STUFF, low[hit.end():])
        if color and (re.search(r"\bthe $", low[:hit.start()]) and re.match(r" (?:is|in|on|of|under|looks?|feels?|reads?|has|needs?|keeps?)\b", low[hit.end():])
                      or verb and not low[:hit.start()].strip(" -,") and not re.match(r" (?:%s)\b" % _STUFF, low[hit.end():])):
            return hit.group()                      # "the brown is fine", "purple vase looks fake"
        thing = re.search(r"\b(?:the|that|this|those|these|my|our|\w+'s)(?: (?:%s|\w+ly|big|small|old|little|tall))* $" % _LOOK, low[:hit.start()])
        noun = re.match(r"(?:[ ,]+(?:%s|and))*[ ]+(?!(?:%s|and|on|for|in|with|at|to|of|is|please|pls|one)\b)([a-z]\w+)" % (_LOOK, _STUFF), low[hit.end():])
        if thing and noun:
            return hit.group()                      # "the red crate": which one, or how it looks today
        if (color or word in ("metal", "metallic")) and words.is_now(low, hit.start()):
            if word == same.get(shade, shade) or not shade and not _tells(low, hit.start()):
                return hit.group()                  # "it is red, I want stripes"
            continue                                # "it is gray, I want it red"
        if color and shade and word != same.get(shade, shade) and not _tells(low, hit.start()):
            return hit.group()                      # two colors, and a setup has one
        if color and not shade and not isinstance(values.get("base_color"), (tuple, list)) and not re.fullmatch(_METALS, hit.group()) and not _tells(low, hit.start()):
            return hit.group()                      # a color that no setup has
    return ""


# -- nouns that nothing stands for -----------------------------------------------------------

#: Past this many words a line tells a story, and most of its nouns are only that.
_SHORT_LINE = 16
_COMMON = frozenset("""complete unshaded usd match spot film show job shots client stage solaris scene room whole entire everything plane ground today arrive dull set path world prim node null obj sop sops lop lops geo geometry model models mesh prop props review client brief lead lookdev viewport hero
    copy copies one two both plain simple basic standard classic default regular usual ordinary proper properly plain general purpose decent nice good done ready made
    create creating add keep let fix nothing nobody because before after lunch dailies than far rather start stay goes send grab push pull bring carry stuck missing meant feel feels
    selected selection subject picked end asap later soon first been has hasn had have does doing did don were who if when while whoever whatever wherever using via kind sort type lot
    fully slightly pretty very fairly quite only just not no without minus skip plus called name named base full everything look looks reads really
    behind under included include front side middle centre center above below""".split())
_KNOWS = {
    "material": frozenset("""material materials mat mats shader shaders mtlx materialx color colors colored paint painted plastic rubber metal metallic metalness rough roughness matte glossy satin finish surface coat
        polished brushed smooth shiny rgb solid flat dark bright""".split()),
    "light_rig": frozenset("""light lights lighting lit rig setup key fill dome rim back edge three point studio product shot kit backdrop background silhouette outline shape illumination spot dark bright black pitch
        separation photographer portrait camera render renders look dimensional presentation network recipe""".split()),
    "camera": frozenset("""camera cam cams lens lenses shot mm focal wide long close closeup view angle frame framing framed point aim aimed aiming pointed pointing looking photographer portrait moment profile render renders second extra
        telephoto prime""".split()),
    "karma_settings": frozenset("""karma render renders rendering renderer settings config resolution res engine xpu cpu gpu card output format size square hd uhd camera cam half through""".split()),
    "scatter_copies": frozenset("""scatter scattered spread sprinkle strew random randomly upright tilted tilt over across around everywhere cover instances instance litter dozen dupes bunch crowd army spots spot surface slope terrain
        straight vertical standing lying placed places place sitting distribute distributed populate roughly aligned align following follow pile hundred hundreds couple top angle angles copies""".split()),
    "sop_import": frozenset("""import load source output out network live land arrive axis modelling""".split()),
}
#: How a light rig may be wished for. Its card names the ones it doesn't use.
_LIGHT_WISHES = frozenset("single down out warm cool cold soft dim moody dramatic".split())
_NOUN_SPOT = re.compile(r"\b(?:a|an|the|some|any|his|her|its|their|my|our|this|\w+'s|in|into|of|with|by|like|more|around|for|one|and)(?: \w+)? $|\b(?:that|which|to|and) $")


#: The whole rig, called by its name.
_RIG = re.compile(
    r"\b(?:(?:three|3)[- ]?(?:points?|lights?)(?: (?:light(?:ing|s)?|rig|set-?up|kit|studio))*|(?:light(?:ing)?|studio) (?:rig|set-?up|kit)|studio light(?:ing|s)?|"
    r"key(?: light)?(?:, |,| ?/ ?| ?\+ ?| ?& ?| and | )(?:an? |the )?fill(?: light)?(?:, |,| ?/ ?| ?\+ ?| ?& ?| and | )(?:and )?(?:an? |the )?(?:rim|back)(?: ?light)?(?: (?:rig|set-?up|combo|lights|lighting))?|"
    r"(?:real|proper|basic|decent|some) light(?:s|ing))\b")
#: The words that wish for it or order it, in the same sentence.
_WISHED = re.compile(r"\b(?:needs?|wants?|deserves?|lacks?|missing|calls? for|cr(?:y|ies|ying) out for|begs? for|begging for|wish(?:ing)?|hop(?:e|ing) (?:for|to)|looking for|"
                     r"after|'d (?:love|like|kill|be)|(?:would|should)(?! (?:have|not|never|only|rather|you)\b)|(?:might|could) (?:use|do with|help|fix|save|rescue|do (?:it|the (?:trick|job))|make|lift|sell)|(?:please|pls)(?! (?:ignore|leave|skip|forget|keep|do ?n.?t)\b)|without|until|ideally|dying for|time for|in the mood|in order(?! now)|give (?:it|me|us|this|the)|(?:let's|lets|to) (?:get|have|see))\b|\bid (?:love|like)\b|"
                     r"(?:^|[,;:-] ?|\b(?:and|then|now|just|so|you) )(?:add|build|make|create|set up|put|place|throw|drop|get|rig|do)\b")
#: Somebody else's wish, or none.
_NO_WISH = re.compile(r"(?:n't|\b(?:dont|doesnt|didnt|not|never|no longer|nobody|people|others?|everyone|they|some of us))\b(?: [\w']+)? (?:needs?|wants?|deserves?|wish\w*|would|could|after|lacks?|missing)\b|\b(?:needs?|wants?) (?:no|less)\b|\b(?:eventually|some ?day|one day)\b|"
                      r"\b(?:used to|no need|without) (?:need|want|for|wishing)\b")
#: Joined to the rig, a word is a wish of its own: "with a gobo", "and a backdrop".
_JOINED = re.compile(r"\b(?:with|and|plus|also|including|then|like|as)\b|[&+]")
_ENDS = re.compile(r"[.,;:!?]|\b(?:would|so|to|on|for|in|around|here|before|because|is|are|if|when)\b")


def _story(low: str) -> "tuple[int, int] | None":
    """Where a line that wishes for a whole rig talks about it. The rest tells why: "the picture is mush, it needs
    three point lighting". A noun in there is no wish, and the rig is only offered on a card."""
    rig = _RIG.search(low)
    if not rig:
        return None
    start = max((m.end() for m in re.finditer(r"[.;!?](?=\s)", low[:rig.start()])), default=0)
    stop = re.search(r"[.;!?](?=\s|$)", low[rig.end():])
    said = low[start:rig.end() + stop.start() if stop else len(low)]
    if not _WISHED.search(said) or _NO_WISH.search(said):
        return None
    joined = re.search(r"(?:^|[.,;:!?])([^.,;:!?]*(?:\b(?:and|plus|with)\b|[&+]) (?:(?:an?|the|some|proper|basic|simple|real|decent) )*)$", low[:rig.start()])
    begin = joined.start(1) if joined else rig.start()
    after = low[rig.end():]
    ends = _ENDS.search(after)
    more = _JOINED.search(re.sub(r"^\W+(?=(?:and|plus|with|also)\b)", lambda m: " " * len(m.group()), after))
    ends = re.compile(_ENDS.pattern).search(after, more.end()) if more and ends and not after[ends.end():more.start()].strip() else ends
    return begin, len(low) if more and (not ends or more.start() < ends.start()) else rig.end()


def _slip(word: str) -> bool:
    """"Piont", "lihgting": a word of the rig with two letters swapped or one missing."""
    from .no_change import _slip as slip
    return any(slip(word, meant) for meant in ("point", "light", "lights", "lighting", "studio", "setup", "three"))


def _noun(said: str, action: str, world: World, asks: str) -> str:
    """A word where a noun or a second wish stands, that nothing in this setup is or does."""
    text = words.Text(said or "")
    low = text.low
    if len(low.split()) > _SHORT_LINE:
        return ""
    for start, end, _ in words.mentions(text, world.things):
        text.mark(start, end)
    text.take_all(r"(?<!\w)/\S+|\b\w+_\w+\b|(?<!\w)[\d.,x:%/]*\d\w*")
    here = {w for k in world.things for w in re.findall(r"[a-z]{3,}", k.path.lower())}
    known = _COMMON | _KNOWS.get(action, frozenset()) | words.FILLER | set(words.NUMBER_WORDS) | here | (_LIGHT_WISHES if action == "light_rig" else frozenset())
    rig = _story(low) if action == "light_rig" else None
    for hit in re.finditer(r"[a-z][a-z']+", text.rest):
        if rig and not rig[0] <= hit.start() < rig[1]:
            continue
        word = hit.group().split("'")[0]
        if len(word) < 3 or word in known or word.rstrip("s") in known or action == "light_rig" and _slip(word) or action == "material" and re.fullmatch(_COLOR, word):
            continue
        if (asks or action == "light_rig") and re.search(r"\b(?:on|onto|for|at|of|over|around|to|see|give|(?<!\ba )(?<!the )light) (?:(?:the|this|that|my|our) )?$", low[:hit.start()]):
            continue                                # nothing here has that name, and the card asks which one is meant
        if _NOUN_SPOT.search(low[:hit.start()]) and not _tells(low, hit.start()):
            return word
    return ""
