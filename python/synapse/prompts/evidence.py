"""A third reading, from what a line holds instead of how it is put.

Word rules learn wordings, and the next artist words it another way. What a request has
to hold does not change: a scatter names two prims and a number, an import names something
in /obj and the stage, a material names one prim and how it should look. ``order`` finds
those facts in the scene and writes them out as a plain order for ``reader`` to check.
What it finds is always asked about first, never acted on.
"""
from __future__ import annotations

import re

from . import loose, words
from .world import World

#: Not asking for something new, whatever else the line holds.
_STOP = re.compile(
    r"\b(?:don't|dont|do not|never|hold off|leave|cancel|stop|yesterday|last (?:week|time|night|year)|back in|used to|someday|one day|tomorrow|tonight|"
    r"after (?:lunch|that|dailies)|once|until|till|next week\w*|(?:i|we)'ll (?!want|need)|(?:i|we) (?:added|made|did|lit|had|cached|built)|already|overused|"
    r"last night|this morning|(?<!lit )before lunch|all good|instead of out|makes? an? \w+ look|too many|(?:should|shall) (?:the|i|we|it)|wonder(?:ing)? (?:if|whether|what|how)|what's your take|whats your take|cheesy|if (?:we|i) ever|like it dark|looked|"
    r"translate|model a|unassign|merge|sdf|vdb|stays? (?:in|off|out|where|put)|staying|just that|kicker|(?<!rim )(?<!rim light )(?<!rim)behind (?:the|my)|this morning|other version|what would you|(?:could|can) (?:you|i|we) \w+ .*\bbefore it|colleague|should live|ness to|"
    r"\w+[.,;]? (?:and )?then|(?<!\bbut )no \w+, no|said|says|told|asked|substance|always|usually|if you ask me|not sure|honestly|tacky|"
    r"move|mov(?:ed?|ing)|nudge|rename|delete|get rid|remove|swap|replace|change|rotate|scale|tweak|adjust|raise|lower|increase|decrease|dim|brighten|bring it down|"
    r"warmer|cooler|brighter|darker|bevel|ramp|physics|animat\w*|turntable|dolly|textures?|maps?|uvs?|marble|displace\w*|bump|glass|"
    r"spot(?: |-)?lights?|area lights?|hdri?|sun|exposure|intensity|noise|file|fbx|abc|usd file|sublayer|reference|nothing (?:else|more)|"
    r"arnold|redshift|v-?ray|mantra|octane|blender|maya|unreal|nuke|houdini 2\d|render a frame|object level)\b|['\"][^'\"]* [^'\"]*['\"](?!\w)")
_QUESTION = re.compile(
    r"^\W*(?:(?:so|and|but|hey|ok) )?(?:what(?! would)|which|who(?!ever)|where|when(?! i)|why|how|is (?!it too much|there any chance)|are|am|was|were|does|do(?! you mind)|did|has|have|would \d|could a|can the)\b")
_WANT = re.compile(
    r"\b(?:want|wants|need|needs|like|love|please|pls|plz|let's|lets|give|get|add|put|set|make|build|bring|carry|throw\w*|strew\w*|scatter\w*|sprinkl\w*|litter\w*|cover|fill|"
    r"should|ought|could|can|mind|time for|fix|missing|deserves?|wish|picturing|thinking|meant to|supposed to|will do|would (?:sell|help|do|break)|must|has to|have to|rather|believe|ask for|call|saved as|something)\b")
_STATES = re.compile(r"\b(?:is|are|was|were|has|have|looks?|feels?|seems?|works?|does|took|gets|comes|starts)\b")
_METAL = r"(?:gold|silver|copper|steel|chrome|brass|bronze|iron|titanium|alumini?um)"
_ON = r"(?:on|onto|over|across|around|atop|covering|along)"


_UNITS = frozenset("hr hrs min mins sec secs mm cm km ft in px fps gb mb pt deg".split())


def _letters(word: str) -> str:
    return word[:1] + re.sub(r"[aeiou]", "", word[1:])


def _written_out(line: str, world: World) -> str:
    """"tbl", "chr" and "blk": a word typed without its vowels, when only one word here fits."""
    here = {w for k in world.things for w in re.findall(r"[a-z]{3,}", k.path.lower())} | set(words.COLORS)
    short = {}
    for word in here:
        short.setdefault(_letters(word), set()).add(word)

    def one(hit):
        word = hit.group().lower()
        full = short.get(word, ())
        return next(iter(full)) if len(full) == 1 and word not in here and word not in _UNITS else hit.group()
    return re.sub(r"(?<![\w/.])[A-Za-z]{2,6}(?![\w/.])", one, line)


def _number(low: str) -> "str | None":
    if re.search(r"\b(?:few|couple(?: of)?|several) (?:%s)" % "|".join(words.NUMBER_WORDS), low):
        return None
    many = re.search(r"(?<![\w./-])(\d+) (dozen|hundred|thousand)\b", low)
    if many:
        return str(int(many.group(1)) * words.NUMBER_WORDS[many.group(2)])
    found = [m.group().replace(",", "") for m in re.finditer(words.NOT_A_COUNT + r"(?<![\w./-])\d[\d,]*(?![\w/]|\.\d| ?(?:mm|x ?\d))" + words.NOT_AN_AMOUNT, low)]
    if not found:
        found = [str(words.NUMBER_WORDS[m.group(1)]) for m in re.finditer(r"\b(%s)\b" % "|".join(words.NUMBER_WORDS), low)]
    return found[0] if len(found) == 1 else None


_LENS = r"(?<![\w.-])(\d{2,3}(?:\.\d)?) ?(?:mm|mil)\b"


def _camera(said: str, low: str, hits, world: World) -> "str | None":
    lens = re.findall(_LENS, low)
    seen = re.search(r"\b(?:cam(?:era)?|a (?:view|shot|angle) (?:of|on)|nowhere to look|somewhere to (?:look|see)|point of view)\b", low)
    if len(lens) > 1 or not (seen or lens) or re.search(r"\b(?:cameras|cams|orbit\w*|zoom|focus|handheld|shake|follow\w*|track\w*|at some point|gonna|frames? \d)\b", low):
        return None
    prims = tuple(dict.fromkeys(p for _, _, p in hits if p not in world.cameras))
    if len(prims) != 1 or any(p.rsplit("/", 1)[-1].lower() in low for p in world.cameras):
        return None
    name = _name(said)
    return "add a camera on %s%s%s" % (prims[0], " %smm" % lens[0] if lens else "", " called " + name if name else "")


def _name(said: str) -> "str | None":
    found = re.search(r"\b(?:call(?:ed)?|named?|save[d]?(?: it)? as)\b(?: (?:it|this|that|(?:that|the) \w+))?\s*[:=]?\s*([A-Za-z]\w*_\w+)", said)
    return found.group(1) if found else None


def _scatter(low: str, hits, stage) -> "str | None":
    prims = tuple(dict.fromkeys(p for _, _, p in hits))
    if len(prims) == 1 and (_number(low) or re.search(r"\bcop(?:y|ies)\b", low)):
        # "a single crate on all that ground": an everyday word the scene has as a prim
        for k in stage:
            word = k.path.rsplit("/", 1)[-1].lower()
            spot = re.search(r"\b%s\b" % re.escape(word), low)
            if spot and k.path != prims[0]:
                hits, prims = [*hits, (*spot.span(), k.path)], (*prims, k.path)
                break
    if len(prims) != 2:
        return None
    number = _number(low)
    spread = re.search(r"\b(?:scatter\w*|strew\w*|sprinkl\w*|litter\w*|random\w*|cop(?:y|ies)|dup(?:e|licate)s?|everywhere|dotted|thrown|spread)\b", low)
    if not number and not spread:
        many = [p for a, b, p in hits if low[a:b].endswith("s") and not p.lower().endswith("s")]
        if len(many) != 1:
            return None
    thing = None
    for a, b, path in hits:
        if re.search(r"(?:\d[\d,]*|\b(?:dozen|hundred|thousand|cop(?:y|ies)(?: of)?|some|of))(?: (?!on|over|across)\w+)?\s*$", low[:a]) or \
                re.match(r"\s+(?:cop(?:y|ies)|dup(?:e|licate)s?)\b|s?,? about \d", low[b:]):
            thing = path
            break
    if thing is None:
        many = tuple(dict.fromkeys(p for a, b, p in hits if low[a:b].endswith("s") and not p.lower().endswith("s")))
        thing = many[0] if len(many) == 1 else None
    if thing is None:
        for a, b, path in hits:
            if re.search(r"\b%s (?:(?:the|this|that|my|our|all|whole|concrete) )*$" % _ON, low[:a]):
                thing = next(p for p in prims if p != path)
                break
    if thing is None:
        return None
    over = next(p for p in prims if p != thing)
    lean = re.search(r"\b(?:tilt\w*|lean\w*|follow\w*|hug\w*|align\w*|conform\w*|(?:lying|flat|lie) (?:along|with|to|on))\b", low)
    stand = re.search(r"\b(?:upright|vertical\w*|(?:straight|standing|stand|pointing)(?: \w+)? up|none (?:tipp|tilt|lean)\w*)\b", low)
    return "scatter %s%s on %s%s" % (number + " " if number else "", thing, over,
                                     " upright" if stand else " tilted with the surface" if lean else "")


def _import(said: str, low: str, world: World) -> "str | None":
    path = re.search(r"/obj/[\w/.]*\w", said)
    spots = [m.group() for m in re.finditer(r"(?<![\w/])/(?!obj\b|stage\b)[A-Za-z]\w*(?:/\w+)+", said)]
    there = re.search(r"\b(?:stage|solaris|lops?|sops|in here|import|sop ?im\w*|object land|modell?ing|bring|pull|load|push|send)\b", low)
    if not there and not (spots and (path or world.selection)) and not (path and re.fullmatch(r"\W*(?:/obj/\S+|->|to|at|as|please|pls|thanks|get|me|grab|sop|from|geo(?:metry)?|[\s,])+", low)):
        return None
    if re.search(r"\b(?:lights?|lighting|dome|camera|karma|material|shader|scatter\w*|copies)\b", low):
        return None
    source = path.group() if path else None
    if source is None and re.search(r"\b(?:selected|selection|picked|this one|this (?:geo\w*|sop|node))\b", low):
        picked = [p for p in world.selection if p.startswith("/obj/")]
        source = picked[0] if len(picked) == 1 else None
    if source is None:
        made = {p.rsplit("/", 1)[-1].lower() for k in world.things for p in [k.path] if k.kind == "prim"}
        fresh = " ".join(w for w in re.findall(r"[a-z0-9_]+", re.sub(r"(?<![\w/])/\S+", " ", low)) if w not in made)
        source = loose._model(fresh, world) or loose._model(low, world)
    if source is None:
        return None
    return "import %s to the stage%s" % (source, " at " + spots[0] if len(spots) == 1 else "")


def _material(said: str, low: str, hits, world: World) -> "str | None":
    prims = tuple(dict.fromkeys(p for _, _, p in hits))
    if not prims:
        return None
    if len(prims) > 1:
        # "The chair has its red but the table got forgotten": the one with nothing on it.
        bare = tuple(p for p in prims if p not in world.bound)
        after = [p for a, b, p in hits if re.search(r"(?:\bbut |, )(?:the |that |this )?$", low[:a]) or re.match(r" never\b", low[b:])]
        prims = tuple(after) or bare
        if len(prims) != 1:
            return None
        low = low[max(a for a, _, p in hits if p == prims[0]):]
    low = re.sub(r"\b(?:shouldn't|not|isn't|instead of|rather than)(?: look)?(?: like)? [^.,;:]*[.,;:]", " ", low)
    out = []
    text = words.Text(low)
    three = words.rgb(text)
    for name, stem in (("roughness", r"rough(?:ness)?"), ("metalness", r"metal(?:ness|lic)?")):
        found = re.search(r"\b%s\b(?: (?:of|at|is|to|around|about))?[ :=]*((?:\d)?\.\d+|[01])\b(?! *(?:rough|metal))|((?:\d)?\.\d+|\b[01])(?:,? (?:on the|in))? %s\b" % (stem, stem), low)
        if found:
            out.append("%s %s" % (name, found.group(1) or found.group(2)))
    if not any("metalness" in part for part in out):
        if re.search(r"\b(?:nothing|not|no|non|isn't|never)[ -](?:\w+ )?metal\w*", low):
            out.append("metalness 0")
        elif re.search(r"\bmetal(?:lic)?\b", low) or (re.search(r"\b%s\b" % _METAL, low) and not re.search(r"\b(?:plastic|paint\w*|rubber|ceramic|clay|wood\w*)\b", low)):
            out.append("metalness 1")
    shade = None if three else words.color(text)
    if three:
        out.append("color %g %g %g" % three)
    elif shade:
        out.append(shade)
    if not out:
        return None
    name = _name(said)
    return "new material on %s, %s%s" % (prims[0], ", ".join(out), " called " + name if name else "")


def _lights(low: str, hits, world: World) -> "str | None":
    parts = {w for w in ("key", "fill", "dome", "rim") if re.search(r"\b%s\w*\b" % w, low)}
    named = re.search(r"\b(?:lights|lighting|lit|light (?:it|this|that|the)|(?:studio|light\w*|lookdev|3|three)[- ](?:setup|rig|pt|point)|a (?:proper |decent )?rig)\b", low)
    if len(parts - {"rim"}) < 2 and not named:
        return None
    if re.search(r"\b(?:no|without|minus|skip)(?: (?:a|the|any))? (?:dome|key|fill)\b", low):
        return None                             # the rig has all three
    if re.search(r"\b(?:single|one|just|only|no lights?)\b(?! more)", low) and len(parts) < 2:
        return None
    prims = tuple(dict.fromkeys(p for a, _, p in hits if p not in world.cameras))
    rim = re.search(r"\brim\w*\b", low)
    no = re.search(r"\b(?:no|skip|without|minus|drop|lose|don't (?:want|need)|not)\b(?: (?:a|the|any))? rim\b|\brim\b(?: light)? (?:off|out|not (?:needed|wanted|required)|no(?=\W*$))", low)
    more = " no rim" if no else " with rim" if rim or re.search(r"\b(?:3|three)[- ]?(?:point|pt)\b", low) else " no rim" if len(parts) == 3 else ""
    return "set up a light rig%s%s" % (" on " + prims[0] if len(prims) == 1 else "", more)


def _karma(low: str, world: World) -> "str | None":
    if not re.search(r"\bkarma\b|\brender settings\b", low) or world.render_settings:
        return None
    text = words.Text(low)
    size = words.size(text)
    engine = words.engine(text)
    cams = [p for p in world.cameras if re.search(r"\b%s\b" % re.escape(p.rsplit("/", 1)[-1].lower()), low)]
    if not (size or engine or cams):
        return None
    return " ".join(p for p in ("add karma render settings", size and "%dx%d" % size, engine,
                                "through " + cams[0].rsplit("/", 1)[-1] if len(cams) == 1 else "") if p)


def order(line: str, world: World) -> "str | None":
    """The plain order a line amounts to, or None. One job only: two that fit are no answer."""
    from . import reader
    said = _written_out(loose._spelled(words.norm(line), world), world)
    low = said.lower()
    told = re.sub(r"\bdon't (?:want|need|mind)\b|\bcan't stay\b|\bnever (?:made|been|used)\b|\bnobody's ever\b|\b(?:any good|doesn't know)\b|\bhow many\b|"
                  r"\b(?:look|looks) like (?=the end)|\b(?:shouldn't|is going to ask why|will be looking)\b|\bcan't tell\b|\bchange that\b|\bif it looked\b|\bnever (?:got|gets|did)\b|\b(?:about|sense of|to) scale\b|\bstay as they are\b|\bflip over\b|\bsaved? (?:it )?as\b|\btoo (?:much to ask|\w+)\b(?! many)", " ", low)
    if re.search(r"\btoo many\b", low) or reader._EDITS.search(re.sub(r"\b(?:match\w*|more)\b", " ", told)):
        return None
    if len(low.split()) > 45 or _STOP.search(told):
        return None
    if _QUESTION.search(low) and not re.search(r"[.?!] +\w", low.strip(" .?!")) and not reader._POLITE.search(low):
        return None
    if not _WANT.search(low) and (_STATES.search(low) or len(low.split()) > 14):
        return None
    hits = [h for h in words.mentions(words.Text(said), reader._subjects(world)) if low[h[0]] != "/" or h[2].lower() == low[h[0]:h[1]]]
    found = [o for o in (_import(said, low, world), _karma(low, world), _lights(low, hits, world), _camera(said, low, hits, world)) if o]
    if not found:
        found = [o for o in (_scatter(low, hits, reader._subjects(world)),) if o] or [o for o in (_material(said, low, hits, world),) if o]
    return found[0] if len(found) == 1 else None


#: Single jobs: what each one is about, what is wanted of it, and the plain order. First fit wins.
_JOBS = tuple((re.compile(a), re.compile(b), c) for a, b, c in (
    (r"\b(?:cloud|online|internet|offline|off ?site|outside|the building|this (?:machine|box|computer|pc)|in-?house|nda)\b",
     r"\b(?:nothing|stop|keep|stay|go|no more|never|don't let|cut|only)\b(?!.*\b(?:cache|render|save|file|geo\w*)\b)", "turn on local only"),
    (r"\b(?:render\w*)\b.*\b(?:page|tab|screen|workspace|w(?:or)?kspa?ce?|desktop|area|view|side)\b|\bwhere (?:i|we) (?:set up|do|start|manage) (?:the |my |our )?renders?\b",
     r"\b(?:open|show|take|go|get|bring|switch|jump|see|need|want|pls|please|to)\b", "open the render workspace"),
    (r"\b(?:saved|stored|kept|library of|my) (?:nets?|networks?|setups?|graphs?)\b|\b(?:nets?|networks?|setups?|graphs?) (?:i|we) (?:saved|stored|kept|put away)\b",
     r"", "open saved networks"),
    (r"\b(?:chat|convo|conversation|session|messages|talking about|discussing|left off|we were on)\b",
     r"\b(?:bring|get|restore|reload|recover|resume|reopen|pick up|lost|back|continue|carry on|gone|vanished|disappeared|return)\b", "restore the last session"),
    (r"\b(?:lay of the land|overview|rundown|summary|tour|what's (?:here|there|going on|in here)|whats (?:here|there|in here)|what is (?:all this|in here)|"
     r"what am i (?:looking at|dealing with)|get me up to speed|bring me up to speed|catch me up|inherited)\b", r"", "summarize the scene"),
    (r"\b(?:clicked|picked|highlighted|selected|selection|sel node|got selected|under my cursor)\b",
     r"\b(?:what|no idea|explain|which|remind|don't know|dunno|describe|identify|not sure what)\b|\?", "what does the selected node do"),
))
_NOT_A_JOB = re.compile(r"\b(?:how (?:do|does|can|would)|why|should (?:i|we)|delete|remove|rename|clear|tomorrow|later|yet to|used to|said|told|maybe|might|"
                        r"make|build|create|install|material|shader|camera|scatter|light\w*|import|if (?:i|we))\b")
_CACHES = re.compile(r"\b(?:cach\w*|filecache\w*|writ(?:e|es|ing)|on disk|to disk|bak(?:e|es|ing)|sims?)\b")


#: "Update the frame range on the cache": the node's settings are to change, and nothing is to be written yet.
_EDITS_IT = re.compile(r"\b(?:updat\w*|chang\w*|edit\w*|adjust\w*|renam\w*|repoint|point|switch|frame range|range|file ?path|path|folder|file ?name|version)\b")
#: "Write a callback", "bake the trail into a curve", "flipbook the sim": written or started, and no cache.
_WRITES_ELSE = re.compile(r"\b(?:attrib\w*|callback|h?script|command|code|python|wrangle|expression|notes?|curves?|flip ?book\w*|mplay|session|textures?|maps?|keyframes?|summary|report)\b")


def _cache(low: str, world: World) -> "str | None":
    """Which of the four cache jobs. A cache has to be there."""
    if not _CACHES.search(low) or not world.caches or re.search(r"\bupdate mode\b|\b(?:auto|manual)\w*[- ]updat|\b(?:how (?:do|does|big)|disk space|size|delete|clear|last week|yesterday|took|might|maybe|if i|last time|should i|(?:we|i)'ll|going to|gonna|tonight|overnight|tomorrow|later|corrupt\w*|which|what|why|up[ -]to[ -]date|stale|outdated|current|still (?:valid|good))\b", low):
        return None
    node = [p for p in world.caches if any(w in low.split() for w in re.split(r"[_/\d]+", p.lower()) if len(w) > 3 and w not in ("cache", "filecache", "stage"))]
    name = node[0] if len(node) == 1 else world.caches[0] if len(world.caches) == 1 else "the cache"
    if re.search(r"\bonly\b.*\bwhen (?:i|we)\b|\bmanual\w*(?! (?:updat\w*|range))|\bby hand\b|\b(?:stop|quit|don't want)\b.*\b(?:itself|its own|every time|whenever|each time)\b", low):
        return "set %s to manual" % name if "cache" in name else None
    if re.search(r"\b(?:itself|its own|automatic\w*|auto|whenever|every time)\b", low):
        return "set %s to auto" % name if "cache" in name else None
    if re.search(r"\b(?:done|finished|progress|percent|far|long|left|status|eta|still|going|%)\b|%", low) and not re.search(r"\b(?:start|stop|kill)\b", low):
        return "cache status" if world.running or re.search(r"\bcach", low) else None
    if re.search(r"\b(?:stop|kill|cancel|abort|halt|enough|quit|end|pause|hold|freeze|suspend)\b", low):
        if "?" in low or re.search(r"\b(?:pause|hold|freeze|suspend)\b|\b(?:at|after|on) frame \d", low):
            return None
        return "stop the cache" if world.running else "cache status"      # which says nothing is writing
    if not re.search(r"\bcach|\bdisk\b", low) and _WRITES_ELSE.search(low) or _EDITS_IT.search(low):
        return None
    if re.search(r"\b(?:start|write|bake|cache|kick|get|need|want|put)\b", low) and "?" not in low and not re.search(r"\b(?:don't|not|no|until|till|after|once|leave)\b", low):
        return "start %s" % name if "cache" in name else None
    return None


def job(line: str, world: World) -> "str | None":
    """The plain order for one of the single jobs, or None."""
    low = words.norm(line).lower()
    if len(low.split()) > 30 or re.search(r"['\"][^'\"]* [^'\"]*['\"](?!\w)", low):
        return None
    from . import reader
    cache = _cache(low, world)
    if cache and (cache == "cache status" or reader.orders(low)):
        return cache
    if re.search(r"\b(?:hda|digital asset|reusable (?:tool|node|asset)|(?:as|into) an? (?:asset|tool))\b", low) and re.search(
            r"\b(?:wrap|package|turn|make|bundle|from|out of)\b", low) and not re.search(r"\b(?:how|why|what|might|maybe|one day|don't|delete|install|edit|if)\b", low):
        name = re.search(r"\b(?:called|named|name it|call it) (\w+)", low)
        return "make an hda%s" % (" called " + name.group(1) if name else "")
    if _NOT_A_JOB.search(low):
        return None
    for about, wants, order_ in _JOBS:
        if about.search(low) and wants.search(low):
            return order_
    return None
