"""Saving the scene file by prompt: as it is, as a new version, or under a new name.

The whole line has to fit, as with ``commands``, so a line that only mentions saving starts nothing.
"Save the selection" is a saved network (``saved``), and "save the scene as USD" is an export: neither
is read here. ``sure`` is a plain order to save the open file. Anything less plain is asked first.
"""
from __future__ import annotations

import re

from . import commands

SAVE = "scene_save"

_S = r"(?:save|svae|saev|sav|sve)"
_WHOSE = r"(?:(?:the|this|my|our|current|whole|entire|open|houdini) )*"
_FILE = _WHOSE + (r"(?:(?:scene|sceen|scen|scne|project|session)(?: ?file)?|\.?hip(?:nc|lc)?(?: ?file)?|file|"
                  r"work|progress|changes|everything|(?:what|where) (?:i|we)(?:'ve| have|'m| are)?(?: got| at)?(?: so far)?)")
_NO_TAIL = r"(?!.*\b(?:and|then|also|you|if|when|once|unless|until|after|but|not|don't)\b)"
#: What may follow and asks for nothing more.
_WHY = (r"(?:,? (?:(?:right )?now|first|again|quick(?:ly)?|real quick|asap|to disk|as (?:it )?is|as usual|"
        r"(?:under|with) (?:the )?same name|over (?:the )?(?:old|current|existing|same) (?:one|file|version)|"
        r"(?:before|so|in case|because|cause|cuz) " + _NO_TAIL + r"[\w' ]{1,60}|i(?:'m| am|'ve| have) " + _NO_TAIL + r"[\w' ]{1,50})|"
        r", " + _NO_TAIL + r"(?=.*\b(?:crash\w*|freez\w*|froze|unstable|flaky|lunch|leaving|heading|meeting|power)\b)[\w' ]{1,60})*")
_OVER = re.compile(r"(?:(?:quick(?:ly)? )?%(s)s(?: %(f)s)?|(?:do|make|give me|hit|press) (?:a |the )?(?:quick |fast )?%(s)s(?: (?:of|on) %(f)s)?|"
                   r"quick ?save|ctrl ?[+-]? ?s|%(s)s everything in %(f)s|(?:%(s)s over|overwrite) (?:the existing |the old )?%(f)s(?: with (?:this|what (?:i|we)(?: have|'ve got)(?: open| here| now)?|the (?:open|current) (?:scene|one)))?)%(w)s" % {"s": _S, "f": _FILE, "w": _WHY}, re.I)
#: "It" can be a material or a render as well.
_VAGUE = re.compile(r"%s (?:it|this|this one)%s" % (_S, _WHY), re.I)
_UP = r"(?:a |an |the |another )?(?:new |next |fresh )?(?:version|vesion|verison|increment|iteration|incremental(?: version| save)?)(?: (?:number|up))?"
_NEXT = re.compile(
    r"(?:%(s)s (?:(?:%(f)s|this|it) )?(?:as |to |with |in |under )?%(u)s|(?:%(s)s|make|create|do) %(u)s of (?:%(f)s|this|it)|"
    r"%(s)s(?: (?:%(f)s|this|it))?(?: and|,|\+)? (?:increment|incrementally|version(?: it)? up|up ?version|bump (?:the |its )?version)(?: (?:it|the version|the number))?|"
    r"(?:do )?(?:an )?increment(?:al)? save|(?:increment|bump|version up|up)(?: (?:%(f)s|it|the version(?: number)?|version))?(?:,| and|,? then) %(s)s(?: (?:%(f)s|it))?|"
    r"(?:v(?:er|e)sion up|verison up|up ?-?version|increment|bump) %(f)s|%(s)s(?: %(f)s)? ?\+ ?1|(?:increment|bump|up) the version(?: number)?(?: (?:of|on) %(f)s)?|version (?:%(f)s )?up)%(w)s"
    % {"s": _S, "f": _FILE, "u": _UP, "w": _WHY}, re.I)
_ROOT = r"(?:[a-z]:[\\/]|[\\/]|~[\\/]|\$(?:hip|job|home)[\\/])"
_AS = re.compile(
    r"(?P<verb>%(s)s|write(?: out)?)(?: (?P<what>(?:a |another )?copy(?: of (?:%(f)s|this|it))?|%(f)s|this one|this|it))?(?: out)?(?: (?:in|into|to|under) (?P<dir>\"[^\"]+\"|%(r)s\S*)(?: folder)?)?"
    r" (?P<how>as|under the name(?: of)?|with the name|under|to|at|in|into)(?: (?:called|named))?:? (?P<name>.+)" % {"s": _S, "f": _FILE, "r": _ROOT}, re.I)
_ASK_NAME = re.compile(r"%s(?: (?:%s|this|it))? (?:as|(?:as|under|with|to) an?(?:other)? (?:new|different|other|separate)? ?(?:name|file(?: ?name)?|scene(?: file)?))%s" % (_S, _FILE, _WHY), re.I)
_NUMBERED = re.compile(r"(?:v|version |ver )(\d{1,5})", re.I)
_NAME = re.compile(r"\w[\w .()+-]{0,119}")
_HIP = re.compile(r"\.hip(?:lc|nc)?\Z", re.I)
_OTHER_KIND = re.compile(r"\.(?:usd[acz]?|abc|fbx|obj|stl|gltf|glb|b?geo|bgeo\.sc|vdb|json|zip|hda(?:lc|nc)?|otl|exr|png|jpe?g|tiff?|pic|rat|mp4|mov|txt|py|csv|mtlx|ply|sim|cmd|pdf)\Z", re.I)
#: First words after "as" that name no file.
_NO_NAME = frozenset("""is it a an the default usual before new one ones backup back copy template normal well soon this that these those asset hda
    usd usda usdc usdz alembic abc fbx obj exr png jpg jpeg preset image picture my our its something needed long far you i we if when once""".split())
_SENTENCE = re.compile(r"\b(?:and|then|when|is|are|was|the|but|so|if|because|after|before|once|until|i|we|you|it|please|not|instead|to|every|stays?|must|never|always)\b", re.I)
_ORDERS = re.compile(r"(?:add|build|make|create|render|cache|open|show|turn|switch|delete|move|scatter|insert|find|put|give|change|assign|import|set|"
                     r"why|what|how|where|which|who|can|could|does|do|leave|undo|wait|later|skip|cancel|save|stop)\b", re.I)
_CONDITION = re.compile(r"\b(?:if|when|once|unless|until|after|assuming)\b")
#: "Looks good, save the scene." A remark, and no order of its own.
_REMARK = re.compile(r"(?:that(?:'s|s| is)|this is|it's|looks|looking|i'm|im|i am|we're|ok|okay|cool|nice|great|good|perfect|done|all good|alright|all right|"
                     r"right|yep|yes|yeah|awesome|love it|lovely|hey|hi|yo|lunch|coffee|don'?t overwrite)\b[^,.!:;]{0,50}(?:[,.!:;]+| -) +", re.I)
_REQUEST = re.compile(r"(?:(?:would|do) you mind|i want to|i'd like to|i would like to|i need to|we should|we need to|can we|could we|gotta|i gotta|you should|time to|"
                      r"i wanna|remember to|make sure (?:to|you)|you can) ", re.I)
#: The file as it was last saved is wanted too, so this asks for a new version.
_KEEP_OLD = re.compile(r"\b(?:don['\u2019]?t|do not|without|never|not) (?:over ?writ|replac|los|touch)\w*|\bbackup\b|\b(?:keep|kept|have|want|need|stays?|lose)\b.*\b(?:old|previous|last|original|earlier|both|other|current)\b|"
                       r"\b(?:old|previous|last|original|earlier|both|current)\b.*\b(?:keep|kept|stays?|safe|untouched|remains?)\b", re.I)
_RATHER = re.compile(r"(?:no|nope|nah|actually|wait)(?:(?:, | - | )(?:no|wait|actually))*(?:, | - |\. )(?:just )?|(?:yes|yeah|ok|okay|sure),? but (?:just )?", re.I)
_INSTEAD = re.compile(r",? (?:instead|rather)\Z", re.I)
_MY_QUESTION = re.compile(r"(?:can|could|may|should|do|did|shall|would) i\b", re.I)


def _strip(line: str) -> "tuple[str, bool, bool]":
    """The order without the polite words, spelled as typed; whether it is plainly an order; and whether it ended in "?"."""
    raw = line or ""
    for old, new in (("\u2019", "'"), ("\u2018", "'"), ("\u201c", '"'), ("\u201d", '"'), ("\u00a0", " ")):
        raw = raw.replace(old, new)
    raw = re.sub(r"\A(?:yo,? )?(can|could|would) (?:u|you)\b", r"\1 you", " ".join(raw.split()), flags=re.I)
    asked = raw.endswith("?")
    raw, plain = raw.strip(" .!?"), True
    other = _RATHER.match(raw) or _INSTEAD.search(raw)
    if other:                                       # "no, save a new version", "yes but as a new version": it corrects a question
        raw, plain = _INSTEAD.sub("", _RATHER.sub("", raw)), False
        raw = "save " + raw if re.match(r"(?:as|under|with) |(?:a |the )?(?:new|next) version\b", raw, re.I) else raw
    if len(raw.lower()) != len(raw):
        return "", False, asked                     # a few letters change their number in lower case
    while True:
        low = raw.lower()
        if _MY_QUESTION.match(low):
            return "", False, asked
        hit = _REQUEST.match(low)
        plain = plain and hit is None
        if hit is None:
            hit = commands._BEFORE.match(low)
        if hit is None:
            hit = _REMARK.match(low)
            if hit is not None and _CONDITION.search(hit.group()):
                return "", False, asked
        if hit is None or not hit.end():
            break
        if re.search(r"\b(?:(?:can|could|would) you|please|pls)\b", hit.group()):
            asked = False                           # "can you save the scene?" is an order
        raw = raw[hit.end():]
        if hit.re is _REQUEST and " mind " in hit.group():
            raw, plain, asked = re.sub(r"\Asaving\b", "save", raw, flags=re.I), True, False
    tail = commands._AFTER.search(raw.lower())
    return (raw[:tail.start()] if tail else raw).strip(" ,.!?"), plain, asked


def name_in(said: str, *, loose: bool = False) -> "str | None":
    """A file name or path as it was typed, without a scene file's ending. None when it can't be one. ``loose``: the
    line says that it is about the scene file, or answers what it should be called, so a few words may be the name."""
    said = said.strip()
    quoted = len(said) > 2 and said[0] in "\"'" and said[-1] == said[0]
    said = (said[1:-1] if quoted else said).strip()
    ended = bool(_HIP.search(said))
    name = _HIP.sub("", said).replace("\\", "/").strip()
    folder, slash, last = name.rpartition("/")
    if not _NAME.fullmatch(last) or last.endswith((" ", ".")) or not ended and _OTHER_KIND.search(last) or re.search(r"[\"'<>|*?`\[\]\x00-\x1f]", folder):
        return None
    if ".." in folder.split("/") or re.fullmatch(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", last, re.I):
        return None
    if quoted or ended or slash and re.match(_ROOT, said, re.I):
        return name
    if slash and " " in name:
        return None
    if name.lower().split()[0] in _NO_NAME or " " in name and (not loose or len(name.split()) > 5 or _SENTENCE.search(name) or _ORDERS.match(name)):
        return None
    return name


def answer(line: str, asked: bool) -> "str | None":
    """The name in an answer to "What should it be called?", or in "call it shot_020" after another question."""
    raw = (line or "").replace("\u201c", '"').replace("\u201d", '"').strip().rstrip("!")
    lead = re.match(r"\W{0,2}(?:(?:ok|okay|yes|yeah|no|sure)[,.]? )?(?:(?:save it |save |make it |)?as |call it |name it |call the file |use |let's call it )", raw, re.I)
    if lead is None and not asked:
        return None
    said = raw[lead.end():] if lead else raw
    return None if asked and lead is None and _ORDERS.match(said) and " " in said else name_in(said, loose=True)


def read(line: str) -> "tuple[str, dict] | None":
    """``(action, values)``, or None when the line asks for something else or for more."""
    if not hears(line) or len(line) > 320 or "\n" in line.strip():
        return None
    low, plain, asked = _strip(line)
    if not low:
        return None
    if _OVER.fullmatch(low):
        if _KEEP_OLD.search(line):                  # "don't overwrite, save the scene"
            return SAVE, {"how": "next"}
        return SAVE, {"how": "over", "sure": plain and not asked}
    if _VAGUE.fullmatch(low):
        return SAVE, {"how": "over", "sure": False, "vague": True}
    if _NEXT.fullmatch(low):
        return SAVE, {"how": "next"}
    if _ASK_NAME.fullmatch(low):
        return SAVE, {"how": "as"}
    hit = _AS.fullmatch(low)
    if not hit:
        return None
    what, said, how = (hit["what"] or "").lower(), hit["name"], hit["how"].lower()
    about_it = what in ("this", "this one", "it")
    number = _NUMBERED.fullmatch(said.strip("\"'"))
    if number and how in ("as", "to", "under"):
        return SAVE, {"how": "number", "name": number[1]}
    path = re.match(r"[\"']?" + _ROOT, said, re.I) is not None
    if hit["verb"].lower().startswith("write") and not (what and path and _HIP.search(said)):
        return None
    if how in ("to", "at", "in", "into", "under") and not path and not _HIP.search(said.strip("\"'")):
        return None
    inside = None if path else re.fullmatch(r"(?P<name>.+?) (?:in|into|to|under|at) (?P<dir>\"[^\"]+\"|%s.*)" % _ROOT, said, re.I)
    name = name_in(inside["name"] if inside else said, loose=bool(what) and not about_it)
    folder = (inside or hit)["dir"] if inside or hit["dir"] else None
    if name and folder and "/" not in name:
        name = name_in("%s/%s" % (folder.strip("\"").rstrip("\\/"), name))
    if not name or about_it and not (path or folder or re.search(r"[_\d]", name) or _HIP.search(said.strip("\"'"))):
        return None                                 # "save this as hero lights" can be a network
    return SAVE, {"how": "as", "name": name}


def hears(line: str) -> bool:
    return re.search(r"\b(?:save|svae|saev|sav|sve|saving|quicksave|overwrite|version|vesion|verison|increment\w*|bump|ctrl)\b|\bwrite\b.*\.hip", line or "", re.I) is not None


#: For the model, with a line that speaks of saving and is not only that.
CANT = ("you have no tool that saves the scene file, and SYNAPSE saves it only when the artist types that alone. If the line below asks to save the scene, "
        "do the rest, never say that it was saved, and tell the artist to type \"save the scene\" when they are ready")
_SPOKEN = re.compile(r"\b(?:%s|saving|overwrite)\b(?! (?:time|memory|space|ram|vram|money|energy|disk)\b)|\b(?:version up|up ?-?version|increment(?:al)? save|quicksave)\b" % _S, re.I)


#: "Save that decision": the memory's own tool does that.
_IN_MEMORY = re.compile(r"\b%s (?:(?:that|this|the|our|my|it) ?)*(?:as an? )?(?:decision|note|rule|memory)\b" % _S, re.I)


def for_the_model(line: str) -> str:
    return CANT if _SPOKEN.search(_IN_MEMORY.sub("", line or "")) else ""
