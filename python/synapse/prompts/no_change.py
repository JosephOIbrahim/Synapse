"""``I changed it and nothing happened``, however it is put.

``dive`` and ``dive_plain`` know many whole wordings of that complaint, and every new writer finds others. This asks
for its two halves instead, anywhere in the line: the artist's own change, and that nothing came of it. It is asked
last, so it takes no line from the other readers.

Where the line names a node of the scene, that is the one. Where it names none, every word has to be a plain one: "I
moved the chair and nothing happened" is about a chair. A line without a node and without an own change ("still the
same") can be about what SYNAPSE just did, and stays with the model, which knows that.
"""
from __future__ import annotations

import re

from .world import World

#: What the artist did, in the past or going on. "Set" and "put" are orders too, so they need the second half after them.
_DID = re.compile(
    r"\b(?:(?:chang|adjust|tweak|rais|increas|lower|decreas|reduc|crank|bump|mov|edit|dragg|nudg|upp|turn|rotat|scal|dial|boost|dropp|doubl|halv|push|pull|modif(?:i|y)|fiddl|play|mess|"
    r"touch|switch|brighten|dimm|slid|scrubb|updat|swapp|alter|toggl|play)(?:ed|ing)|change|changes|changing|drag|slide|slid|set|setting|put|made|gave|typed|keyed|"
    r"(?:my|the|this|that|last|latest) (?:\w+ )?(?:change|changes|edit|edits|tweak|tweaks|adjustments?|tweaking|moves?)|(?:slider|sliders|knob|dial)|\S+ to -?[\d.]+)\b")
#: That nothing came of it.
_NONE = re.compile(
    r"\b(?:nothing (?:\w+ )?(?:chang|happen|mov|updat|differ|react|respond|show|com)\w*|(?:does|do|did|doing|done|changes|changed) (?:absolutely |literally )?nothing|nothing at all|"
    r"(?:changes|effect|difference|change) (?:\w+ ){0,3}?nowhere|(?:zip|nada|zilch)\b|nothing(?=$| why\b)|see no \w+|ignor(?:es|ing) (?:everything|anything|whatever|what|my|me|all)\b|(?:might|may) as well not (?:be there|exist)|no (?:\w+ )?(?:change|changes|movement|difference|effect|impact|update|reaction|response|result)|not (?:\w+ ){0,2}?(?:a |any )?(?:change|difference|effect|bit)|"
    r"(?:doesnt|dont|didnt|isnt|arent|wont|cant|not|hasnt|havent) (?:(?!(?:my|it)\b)\w+ ){0,5}?(?:do|doing|chang\w*|updat\w*|mov\w*|effect|affect\w*|work|works|working|show\w*|respond\w*|react\w*|"
    r"register\w*|reflect\w*|tak\w+|appear\w*|see any \w+|see a \w+|difference|anything|coming|there|stick\w*|budg\w*|any \w+er|any different)|"
    r"(?:looks?|looking|is|its|are|stays?|stayed|still|exactly|just|render|image|picture|the) (?:\w+ ){0,2}?(?:the same|same|identical|unchanged|untouched|as before)|"
    r"(?:the )?same (?:amount|number|size|thing|look|result|picture|image|render|as before|as it was)|identical|unchanged|(?:being )?ignored|no brighter|no darker|no different|"
    r"still (?!too\b|a (?:bit|little)\b|way\b|crash\w*|slow\w*|cook\w*|render\w*|running|loading|working|need\w*|want\w*|not sure|nois\w*)(?:\w+ )?(?:flat|gr[ae]y|black|white|dark|red|green|blue|"
    r"round|smooth|empty|there|at|\d+|has|have|see\w*|gett\w*|show\w*|look\w*|on|off|just)|(?:is|are|its|isnt|arent) (?:not )?\w+(?: \w+)? at all|(?:didnt|doesnt) budge|(?:like|as if) (?:its|it was|it is|theyre) not (?:even )?there|zero \w+)\b")
_WHY = re.compile(r"\b(?:why|how come|what gives|whats going on|whats up)\b")
#: Another question, an order, or something no setting of a node can be behind.
_OTHER = re.compile(
    r"\bsame as (?!(?:before|it was|ever|always|earlier|last)\b)|\bmy mind\b|^(?:please )?(?:dont|never|avoid)\b|\bin (?:cops?|dops?|tops?|vops?|chops?)\b|\b(?:onnx|neural)\b|\bif i\b|\bwhere\b|\bwho\b|\bwhich\b|\bhow (?:do|can|to|does|should|much|many|would|did)\b|\bwhat (?:is|are|does|do|did|would|should|happens|was) (?!going\b|up\b|it\b)|"
    r"\b(?:can|could|would|will) (?:you|we|i) (?!(?:please )?(?:help me|tell me why|see why|explain|have a look|take a look|mind (?:having|taking|explaining)))|\bplease (?!help|tell|advise|explain)|\b(?:undo|revert|change it back|put it back|get rid of|delete|remove)\b|"
    r"\b(?:you|u) (?:changed|did|set|made|just|moved|broke|said|told)\b|\bi (?:want|need|would like)\b|\binstead\b|\b(?:save|saving|saved|file|hip|undo|ctrl|crash\w*|froze\w*|hang\w*|slow\w*|errors?|licen[cs]e|"
    r"panel|pane|window|menu|desktop|monitor|install\w*|version|button|tab|spreadsheet|shelf|layout)\b|\b(?:perfect|great|nice|love|good|cool|thanks?|exactly what)\b")
_ORDER = re.compile(r"^(?:(?:now|then|ok|and|so|just|also) )*(?:set|put|change|make|move|turn|raise|lower|drag|push|fix|repair|bypass|enable|disable|give|add|swap|replace|check|find|look)\b")
_PLAIN = frozenset("""a about absolutely actually after again all always am and another any anymore anything are as at back bad been before being but by came can change changed changes changing come cant did didnt differ
    difference different do does doesnt doing done dont down each even ever every exact exactly far few five for forth from gave get gets getting gives go goes going got had happen happened happening happens
    has hasnt have havent hell help here how i idea ignored im image in is isnt it its ive just keep kept last lately latest like literally little lol lot looked looking looks made make makes making man maybe me
    mean minutes moment more most moved move moves moving much my never new no none not nothing now number numbers of off ok okay on once one only or out over own parameter parm picture play played playing point pretty
    properly really register render renders result results right same scene screen second see seeing seem seems setting settings several shift should show showing shows since single slider sliders so some
    something stay stays still stuck stuff supposed than that the their them then there these theyre thing things think this those time times tiny to too touch touched tried try trying two um understand up
    update updated updates updating used value values view viewport want was wasnt way we well went were what when whats while why will with wont work working works wrong yet you zero
    adjust adjusted adjusting adjustment adjustments altered bumped cranked crazy drag dragged dragging edit edited editing edits effect fiddled fiddling identical knob lowered messed messing nudged pulled pushed
    raised ten tweak tweaked tweaking tweaks twenty turned unchanged hour hours today morning hi hey hello could please ugh wtf ffs damn seriously literally lets look visible visibly noticeable whatsoever set put typed
    appear appears reflect reflected react reacts respond responds side dont cannot anywhere impact sorry bother hi be having twice would mind having an inch anymore whatever type into toggled toggling twice explain advise broken zip nada zilch once rotate ages while days week""".split())
#: Slips in the words that carry the complaint.
_KEYS = ("the", "same", "difference", "different", "nothing", "change", "changed", "changes", "changing", "effect", "slider", "working", "doesnt", "happened", "happens", "adjusted", "tweaked", "moved",
         "still", "identical", "anything", "updating", "showing", "exactly", "render")


def _slip(word: str, meant: str) -> bool:
    """One letter left out, put in, replaced or two swapped. Only a swap in a short word."""
    if word == meant or abs(len(word) - len(meant)) > 1 or word[:1] != meant[:1]:
        return False
    if len(word) == len(meant):
        off = [n for n, (a, b) in enumerate(zip(word, meant)) if a != b]
        if len(off) == 2 and off[1] == off[0] + 1 and word[off[0]] == meant[off[1]] and word[off[1]] == meant[off[0]]:
            return True
        return len(off) == 1 and len(meant) > 6
    short, long = sorted((word, meant), key=len)
    return len(long) > 5 and any(long[:n] + long[n + 1:] == short for n in range(len(long)))


def mended(text: str) -> str:
    return " ".join(word if word in _PLAIN or not word.isalpha() else next((key for key in _KEYS if _slip(word, key)), word) for word in text.split())


_ASKED_NICELY = re.compile(r"[,.!?]*\s*\b(?:can|could|would|will) (?:you|u) (?:please )?(?:explain|tell me|help me|say)\b.*$", re.I)


#: Told to SYNAPSE: look, and leave the scene alone. "The sliders move but don't change anything" is the complaint itself.
_HANDS_OFF = re.compile(
    r"(?:^|[,.;:!?(\u2014\u2013-]\s*|\b(?:please|just|only|and|so|then|you) )(?:please |just |but |and )*(?:don'?t|do not|never) (?:you )?(?:actually |yet )?(?:chang(?:e|ing)|touch(?:ing)?|edit(?:ing)?|modify(?:ing)?|mov(?:e|ing)|alter(?:ing)?|build(?:ing)?|mak(?:e|ing)) (?:any (?:changes?|edits?)|"
    r"anything|a thing|nothing|it|the (?:scene|network|setup|nodes?)|my (?:scene|network|setup|nodes?))\b|\b(?:without|w/o|instead of) (?:chang|touch|edit|modify|mov|alter)ing (?:anything|a thing|the \w+|my \w+|it)\b|"
    r"\b(?:leave|keep) (?:the |my )?(?:\w+ )?(?:scene|network|setup|everything|all of it|it|things) (?:exactly )?(?:as (?:it|they) (?:is|are|was|were)|as is|alone|untouched|unchanged|the same)\b|"
    r"\b(?:change nothing|no (?:changes|edits),? please)\b|\b(?:read|look)[- ]only\b|"
    r"\b(?:don'?t|do not) (?:touch|edit|modify|alter) (?:anything|a thing|the scene|my scene)\b", re.I)


def without_hands_off(line: str) -> str:
    """The line without its order to leave the scene alone."""
    rest, found = _HANDS_OFF.subn(" ", (line or "").replace("\u2019", "'"))
    return " ".join(rest.split()).strip(" ,;:") if found else line


def hears(line: str) -> bool:
    """Whether the words could be the complaint, before anything in the scene is looked at."""
    from . import dive_plain
    if not line or "\n" in line.strip() or len(line) > dive_plain._LONGEST or re.search(r"[{};]", line) or dive_plain._two_jobs(_ASKED_NICELY.sub("", line)):
        return False
    return _complains(mended(dive_plain.flat(line)))


def _complains(text: str) -> bool:
    if _OTHER.search(text):
        return False
    none = _NONE.search(text)
    return bool(none) and not (_ORDER.search(text) and not re.search(r"\b(?:and|but|yet|still)\b", text[:none.start() + 6]))


def tried(line: str) -> bool:
    """The artist tried it: "cranked key to 8 and it's not any brighter". Not a remark that something stays as it is."""
    from . import dive_plain
    text = mended(dive_plain.flat(line))
    return hears(line) and bool(_TRIED.search(text)) and not _STAYS.search(text)


_TRIED = re.compile(r"\b(?:chang|adjust|tweak|rais|increas|lower|decreas|reduc|crank|bump|mov|edit|dragg|nudg|upp|turn|rotat|scal|dial|boost|dropp|doubl|halv|push|pull|modifi|fiddl|mess|muck|"
                    r"brighten|dimm|swapp|alter|toggl|tick|typ)(?:ed|ing)\b|\b(?:went|goes|going) from\b")
_STAYS = re.compile(r"\b(?:never|nothing else|leave|leaves|left|keep|keeps|touch|approved|matched|locked|client|supervisor|on purpose|meant to|supposed to|tonight|as agreed|for now|stays? (?:at|as|where|on|off))\b")


def _own(text: str) -> bool:
    return bool(re.search(r"\b(?:i|ive|im|my)\b", text) and _DID.search(text) or re.search(r"\b\w+(?:ed|ing) (?:it|this|that)\b", text) and _DID.search(text) or re.search(r"\b(?:slider|sliders|knob)\b", text) and re.match(r"(?:%s)\b" % _DID.pattern, text))


def nameless(line: str) -> bool:
    """The complaint about something the line leaves unnamed, in plain words only."""
    from . import dive_plain
    text = mended(dive_plain.flat(line))
    return hears(line) and _own(text) and all(word in _PLAIN or re.fullmatch(r"-?[\d.]+|\W+", word) for word in text.split())


def _said_plainly(line: str, world: World) -> list:
    """The one node called by a word of the line that names nothing else: "messing with rim", "adjusted fill"."""
    from . import dive_plain as plain
    names = {}
    for k in world.things:
        if k.kind == plain.NODE:
            names.setdefault(k.path.rpartition("/")[2].lower(), []).append(k.path)
    return [(a, b, tuple(names[word.lower()])) for a, b, word in plain._tokens(line)
            if word.lower() in names and not plain.never_a_name(word) and word.lower() not in _PLAIN]


def read(line: str, world: World, known) -> "object | None":
    from . import dive_plain as plain
    if not hears(line):
        return None
    named = plain.nodes_in(line, world)
    named = sorted([*named, *(n for n in _said_plainly(line, world) if not any(a < n[1] and n[0] < b for a, b, _p in named))])
    if not named:
        if not nameless(line):
            return None
        one = world.selection[0] if len(world.selection) == 1 else ""
        return plain.Plain(plain.WHY, one, nodes=() if one else world.selection)
    if len(named) > 1:                              # "set height on mountain1 and the grid is still flat": the grid only shows it
        then = re.search(r",|\b(?:and|but|yet)\b", line, re.I)
        first = [n for n in named if then and n[0] < then.start()]
        named = first if first and _DID.search(plain.flat(line[:then.start()])) else named
    paths = {fits for _a, _b, fits in named}
    if len(paths) != 1:
        return None                                 # two nodes: one answer would pass over the other
    fits = named[0][2]
    if len(fits) > 1:
        here = tuple(p for p in fits if p in world.selection) or tuple(p for p in fits if world.network_known and p.rpartition("/")[0] == world.network)
        fits = here if len(here) == 1 else fits
    node = fits[0] if len(fits) == 1 and world.read else ""
    if node and plain._elsewhere(line, node, world):
        return None
    thing = plain.thing_in(line, [(a, b) for a, b, _p in named], world.panes.get(node, frozenset()), (), known) if node else None
    if not thing and plain.unplaced(plain._marked(line, [(a, b, plain.N) for a, b, _p in named])):
        return None                                 # it names a setting that the node hasn't got under that name
    return plain.Plain(plain.WHY, node, thing[2] if thing and thing[3] else "", bool(thing and thing[3]), nodes=() if node else fits)


__all__ = ["hears", "mended", "nameless", "read", "tried", "without_hands_off"]
