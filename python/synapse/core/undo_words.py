"""Does this typed line order SYNAPSE to take back its last request, and only that?

Read word by word: every word of the order has to be known here or name what the last request
was about. One word too many ("undo the last three", "put the box back on the ground", "undo my
last move") and it is no order of this kind; core/manual_history then says how to undo by hand.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Order:
    rest: str = ""              # something new in the same line, as typed
    everything: bool = False    # "undo everything": more than one request, perhaps
    named: bool = True          # it says undo, or what was done. "Cancel that" alone may mean what was said last
    scoped: bool = False        # "everything you did to the rocks": not every request
    undo: bool = True           # the word undo itself, or its like, is in it
    limited: bool = False       # "undo everything, the camera stays": not all of it, and SYNAPSE can't leave a part out


def _set(text):
    return frozenset(text.split())


_UNDO = re.compile(
    r"\bun[- ]?doo*\b|\bun-?make\b|\bre-?vert(?:ing)?\b|\brevertt?\b|\b(?:revret|revrt|rever|udno|unod|undp|uundo|unndo|undio|udo)\b|\bundoing\b|"
    r"\brollback\b|\b(?:ctrl|cntrl|ctl|cmd|control|command)\s*[-+]?\s*z\b")
_LEAD = _set(
    "yikes uhh umm hmmm thx please pls plz pleas just now then ok okay no nope nah wait oops whoops sorry hey hi synapse actually well right yeah yes "
    "argh ugh hmm hm um uh oh so also again quick quickly kindly maybe man dude mate god damn dammit shit crap and but lol "
    "alright cheers thanks immediately simply great perfect cool k kk nvm mb whoa woah ah aw meh negative oi yo overruled haha")
_ASK = re.compile(
    r"(?:if (?:you|u) (?:could|can|would)(?: please| kindly)?|no thank you|no thanks|(?:would|do) you mind|(?:can|could|would|will) (?:you|u|ya)(?: be able to| have)?|(?:can|could) we(?: please)?(?: have)?|is it possible to|(?:i|we) (?:want|need)(?: you)? to|(?:i|we)'d like(?: you)? to|"
    r"i would like(?: you)? to|(?:i think |maybe )?(?:you|we) (?:should|can|could|must|need to|have to|had better|better)|"
    r"(?:why )?(?:don't|dont) (?:you|we)(?= (?:just )?UNDO)|let's|lets|let us|time to|try(?= UNDO)|"
    r"go ahead(?: and)?|please to|(?:do|hit|press|use|run)(?: an?| the)?(?= UNDO))\b")
_TRAIL = _set("thx tysm appreciated please pls plz pleas thanks thank you cheers ta now for me asap mate sorry ok okay quickly quick lol haha again real right away entirely completely fully totally "
              "immediately man dude instead then will would kindly u")
_PRONOUN = _set("it that this those these them there")
# What was done, without saying what.
_THING = _set(
    "it that this those these them they the a an of your you u ve wat have had has just did made done do was were last latest most previous recent "
    "recently prior change changes edit edits step thing things one action request bit part stuff work what whatever whole there "
    "which added created set put in applied changed to all operation command modification effect latest instruction message ask asked i now")
_EVERYTHING = _set("everything all")
_BACK = _set("to how the way as like what it that this things everything was were is looked had been before previous old last prior state "
             "version you did touched changed i asked back again where they a an moment minute second seconds minutes couple few two bit ago "
             "your action step edit request changes them message instruction thing one operation")
_WHEN = re.compile(r"\b(?:if|when|whenever|unless|until|till|once|yet|tomorrow|myself|yourself|later|afterwards?|after(?! that\b))\b")
# What the artist did with their own hands, and work that comes before the undoing.
_THEY_DID = re.compile(r"\b(?:i|we)(?:'ve| have)? (?:just |accidentally |already )*(?!asked|wanted|needed|liked|hated|preferred|changed my|messed|loved|typed|mistyped|misspelled|mixed|confused|regretted|noticed|realized|realised|"
                       r"did(?:n't| not| it wrong)|made (?:a|an) (?:\w+ )?(?:mistake|typo|error))"
                       r"(?:\w+ed|did|made|put|set|cut|drew)\b")
_WORK = _set("add color make create build set move put change turn scale rotate select open render save delete remove try use give copy "
             "duplicate rename connect wire merge scatter place show hide bake cache export import load play test check let start run")
_NOT = re.compile(r"\b(?:(?:don't|dont)(?! (?:you|we)\b)|do not|never|not|without|no need to|shouldn't|won't|can't|cannot|didn't)\b(?! (?:really |even )?(?:like|want|love|need) (?:it|that|this)\b)[^,.;]*\bUNDO\b|\bstop UNDO\b")
_IN_GENERAL = re.compile(r"^\W*(?:(?:can|could|do|will|would) (?:you|u|it)|no)\b(?: be able to)? UNDO(?: (?:things|stuff|edits|changes))?\W*\?\W*$")
_ONLY_IF = re.compile(r"\b(?:if|when|whenever|unless|until|till|once|tomorrow|myself)\b|^\s*(?:later|afterwards?|after)\W*$")
_REMARK = _set("that that's thats this it it's its the there my these those they look looks looked too way wrong bad worse ugly horrible "
               "terrible awful nasty yuck ew never nevermind stop because bc cause cos not didn't doesn't isn't wasn't much still hate "
               "disaster mistake broken broke")
_MINE = re.compile(
    r"(?:i|we)(?:'m| am| was)? (?:not |just |really |actually )?(?:do not|don't|dont|didn't|did not|hate|hated|meant|mean|asked|prefer|preferred|"
    r"liked|like|liking|sure|happy|wanted|want|need|think|thought|changed my mind|made a mistake|wrong|sorry|messed up|misspoke|mistyped)\b|"
    r"(?:my (?:bad|mistake|fault)|changed my mind|can we not|never ?mind)\b")
# After these, "undo" is the thing or somebody else's doing: "that needs an undo", "it won't undo".
_BEFORE_THE_THING = _set("the a an any my your no said say saying says type typed called pressed hit to can could will would should must does do did is was won't can't doesn't isn't i we they "
                         "it's that's of for with by and or without needs has have one this that it")
# After the order: it isn't meant after all ("jk", "keep it", "on second thought"), or it is praise.
_AFTER_ALL = re.compile(r"\b(?:jk|j/k|kidding|joking|keep|leave|forget|stay|nvm|nevermind|never mind|second thought|on reflection|(?:do not|don't|dont) (?!(?:really )?(?:like|love|want|need)\b))\b|"
                        r"\b(?:don't|dont|do not) \w")
_PRAISE = _set("great good fine nice perfect love lovely awesome worth")
_SPLIT = re.compile(r"(\s*(?:[,;:.!?\n]+|\s[-\u2013\u2014]+\s)\s*|\s+(?:and then|and|then|but|&|\+|because|cos|cause|so)\s+)")
_KEEP = _set("keep except only leave without not")
#: After "undo everything": something in the scene is to stay, or not all of it is meant.
_LIMIT = re.compile(
    r"\b(?:except\w*|exclud\w+|apart|aside|besides|minus|keep\w*|stays?|staying|remains?|leave|leaving|spare|untouched|only|just(?! do )|not the|up to|down to|back to|"
    r"still (?:need|want|like|love|use|using)|(?:i|we) (?:really )?(?:need|want|like|love) (?:the|my|our|that|those|these) (?!scene\b|shot\b|old\b|way\b)\w+|"
    r"(?:last|first|latest|recent|past) (?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|few|couple|request|requests|change|changes|edit|edits|step|steps))\b")
_BACK_VERB = _set("put change set turn switch bring get take pull wind roll make go step move restore return reset")
_DROP_VERB = _set("scrap cancel scratch ditch nix bin sack dump reverse rewind withdraw discard disregard ignore strike revoke retract annul nuke unwind")
_LOSE_VERB = _set("remove delete lose drop kill clear erase wipe trash toss reject axe")


def _fold(line):
    text = unicodedata.normalize("NFKC", line or "").replace("\u2019", "'").lower()
    text = text.replace("colour", "color").replace("grey", "gray").replace("thta", "that").replace("taht", "that")
    text = re.sub(r"([a-z])\1{2,}", r"\1", text)          # "nooooo"
    return text


def _tokens(text):
    return [t for t in re.findall(r"[a-zA-Z0-9_'./]+", text.replace("'ve", " ve")) if t.strip("'./")]


def _same(a, b):
    """The same word, give or take its ending: rotation and rotate, lights and light."""
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 4 and len(long_) - len(short) <= 5 and long_.startswith(short[:max(4, len(short) - 1)])


def _names(word, request):
    return not any(c.isdigit() for c in word) and any(_same(word, w) for w in _tokens(_fold(request)))


class _Reader:
    def __init__(self, requests):
        self.last = requests[-1] if requests else ""
        self.earlier = requests[:-1]
        self.everything, self.scoped, self.named, self.asked = False, False, True, False

    def about(self, words, more=frozenset()):
        """Every word says "what you did" or names what the last request was about."""
        named, only = [], False
        for word in words:
            if word in _EVERYTHING and not set(words) & (_PRONOUN - {"it"}) and "just" not in words and "last" not in words:
                only = True
            elif word not in _THING and word not in more:
                if not _names(word, self.last):
                    return False
                named.append(word)
        # A name an earlier request has as well may mean that one.
        if named and not set(words) & {"last", "just", "latest"} and any(
                all(_names(word, request) for word in named) for request in self.earlier):
            return False
        self.everything = self.everything or only
        self.scoped = self.scoped or only and bool(named)
        return True

    def as_before(self, words):
        """ "to how it was", "like before", "the way it was before you touched it"."""
        if " ".join(words) == "the way you found it":
            return True
        if set(words) & _set("a an moment minute second seconds minutes couple few two bit") and "ago" not in words:
            return False
        return bool(words) and all(w in _BACK or _names(w, self.last) for w in words) and bool(
            set(words) & _set("was were before looked previous last old prior"))

    def as_it_was(self, words):
        """ "the fog how it was", "rocks back to how they were": no verb needed."""
        if "i" in words[:2] or words[0] in _set("was were is what when did") or words[0] in _set("how where") and (
                self.asked or words[1:2] and words[1] in _set("was were is did")):
            return False                        # "where was the light before?"
        for at in range(len(words)):
            tail = words[at:]
            if tail[0] in _set("to how the way like as where") and set(tail) & _set("how way like as where") and set(tail) & _set(
                    "was were before") and self.as_before(tail):
                return all(w in _BACK_VERB or w in _set("back be so exactly") or w in _THING or _names(w, self.last) for w in words[:at])
        return False

    def order(self, words):
        """Whether these words, without politeness around them, are the order."""
        if not words:
            return False
        verb, rest = words[0], words[1:]
        if words[-1] in ("undone", "reverted") and re.match(r"(?:i|we) (?:want|need)|i'd like", " ".join(words)):
            return self.about(words[2:-1])
        if verb == "UNDO":
            while rest and rest[0] == "UNDO":
                rest = rest[1:]
            rest = rest[1:] if rest[:1] == ["on"] else rest
            rest = rest[:-1] if rest[-1:] == ["back"] else rest
            for at in range(len(rest) + 1):
                if self.about(rest[:at]) and (at == len(rest) or self.as_before(rest[at:])):
                    return True
            return False
        if self.as_it_was(words) or words == ["as", "you", "were"]:
            return True
        if verb == "back" and rest[:1] == ["out"]:
            return self.about(rest[1:]) and bool(set(rest) & (_PRONOUN | _set("last just latest")))
        if verb == "back" and rest[-1:] == ["out"] and rest[:-1] and set(rest[:-1]) <= _PRONOUN:
            return True
        if verb == "back" or verb in _set("previous last old") and rest and rest[-1] in _set("state version"):
            return self.as_before(words[1:] if verb == "back" else words)
        if verb == "get" and rest[:2] == ["rid", "of"] or verb in _LOSE_VERB:
            rest = rest[2:] if verb == "get" else rest
            return bool(set(rest) & _set("last latest") or {"you", "just"} <= set(rest)) and self.about(rest)
        if verb in _DROP_VERB:
            rest = [w for w in rest if w not in ("off", "out")]
            bare = set(rest) <= _PRONOUN | {"one"}
            if not rest or not bare and not (set(rest) & _set("just last latest did") and self.about(rest)):
                return False
            self.named = not bare and not set(rest) & _set("message instruction ask asked request thing")
            return True
        if verb not in _BACK_VERB:
            return False
        if verb == "change" and rest == ["back"]:
            return True
        if "back" in rest:
            at = rest.index("back")
            what, tail = rest[:at], rest[at + 1:]
            if not what and tail and verb not in ("go", "step"):          # "roll back that", "put back like before"
                for cut in range(len(tail) + 1):
                    if self.about(tail[:cut]) and (cut == len(tail) and cut or self.as_before(tail[cut:])):
                        return True
                return False
            if verb in ("go", "step"):
                return not what and (self.as_before(tail) or " ".join(tail) in ("", "one", "a step", "one step", "on that", "on it"))
            if verb in ("make", "move", "get") and not tail:
                return False
            if verb in ("pull", "take") and tail == ["out"]:
                return set(what) <= _PRONOUN
            return bool(what) and self.about(what, _set("old previous scene")) and (not tail or self.as_before(tail))
        for at in range(1, len(rest)):
            if self.about(rest[:at], _set("scene")) and self.as_before(rest[at:]) and set(rest[at:]) & _set("how way as like before state version was"):
                return True
        return False


def _strip(text):
    """The words between "can you please" and "for me, thanks"."""
    while True:
        text = text.strip(" '\"()/")
        first = re.match(r"\S+", text)
        asked = _ASK.match(text)
        if asked:
            text = text[asked.end():]
        elif first and first.group() in _LEAD:
            text = text[first.end():]
        else:
            break
    words = _tokens(text)
    while len(words) > 1 and (words[-1] in _TRAIL or words[-1] == "you" and words[-2] in ("would", "will", "could", "can")):
        words.pop()
    return words


def _remark(words):
    """Something said about it, and no work."""
    text = " ".join(words)
    return not words or bool(_MINE.match(text)) or bool(re.fullmatch(
        r"(?:don't|dont) (?:really )?(?:like|love|want|need) (?:it|that|this|them)", text)) or words[0] in _REMARK or set(words) <= _REMARK | _LEAD | _TRAIL


def _called_off(part, words):
    """ "Undo that, no wait don't": what follows the order takes it back."""
    said = _tokens(part)
    kind = re.sub(r"\b(?:don't|dont|do not) (?:really )?(?:like|love|want|need)\b", "", " ".join(said))
    if _AFTER_ALL.search(kind) or set(said) & _PRAISE and not set(said) & (_WORK | _set("before old previous earlier was were looked without not")):
        return True
    while said and said[0] in _set("oh um uh hm hmm sorry actually but and then well"):
        said = said[1:]
    if said[:1] and said[0] in ("don't", "dont") or said[:2] == ["do", "not"]:
        return set(said) <= _set("don't dont do not it that this undo please pls actually")
    if said[:2] == ["never", "mind"] or said[:1] == ["nevermind"]:
        return True
    return bool(said) and said[0] in _set("no nope nah wait nvm stop") and (
        not words or words[0] in _set("don't dont never nevermind keep leave not stop no") or
        set(words) <= _set("it that this it's that's is was fine good ok okay better stay stays can"))


def _runs_on(reader, words):
    """ "That's worse undo that": a remark and the order, with nothing between them."""
    at = words.index("UNDO") if "UNDO" in words else 0
    said = words[:at]
    while said and said[-1] in _LEAD:
        said = said[:-1]
    ends = said[-1:] and (said[-1] not in _BEFORE_THE_THING or said[-1] in _PRONOUN and said[-2:-1] and said[-2] in _set("like hate want need broke broken"))
    return bool(at and ends and _remark(said) and reader.order(words[at:]))


def read(line, requests) -> "Order | None":
    """``requests``: what the artist typed before, the oldest first, as far as SYNAPSE changed something for it."""
    text = _UNDO.sub("UNDO", _fold(line))
    if _IN_GENERAL.search(text):
        return None                             # "can you undo things?" asks what SYNAPSE can do
    if re.search(r"\bredo\b|\bshift\b", text) or _NOT.search(text) or "before last" in text:
        return None
    parts = _SPLIT.split(text)
    reader, ordered, before = _Reader(list(requests)), False, []
    joined, odd = "", False
    for at in range(0, len(parts), 2):
        words = _strip(parts[at])
        after = " ".join(parts[at::2])
        if ordered and _called_off(after, _strip(after)):
            return None
        reader.asked = "?" in "".join(parts[at + 1:at + 2])
        if at:
            leads = re.match(r"\s*(and then|and|then)\b", parts[at])
            joined = leads.group(1) if leads else parts[at - 1].strip()
        if not words:
            continue
        if reader.order(words):
            if odd and not ordered and (words[0] != "UNDO" or joined in ("and", "&", "+", "then", "and then")):
                return None
            # "The box floats, put it back" may mean the ground; "it" there isn't surely the request.
            if before and words[0] != "UNDO" and not ordered and (
                    any(b[0] in ("the", "there") for b in before)) and not (
                    set(words) & _set("was were before last just")):
                return None
            ordered = True
            continue
        if ordered and reader.everything and (joined == "but" or words[0] in _KEEP | {"save", "apart", "other"} or (
                words[0] not in _WORK and _LIMIT.search(parts[at]))):
            return Order(line, True, limited=True)      # "undo everything but the key light", "undo everything, the camera stays"
        if ordered and (reader.as_before(words) or set(words) & _set("last just") and reader.about(words)):
            continue
        if not ordered and (_THEY_DID.search(parts[at]) or words[0] in ("should", "in", "assuming", "suppose", "provided")):
            return None                         # "that stroke I did, take it back"; "should it get slow, undo it"
        if not ordered:
            ordered = _runs_on(reader, words)
            if not ordered and not _remark(words) and not reader.about(words):
                if _WORK & set(words[:1]) or _THEY_DID.search(" ".join(words)) or _WHEN.search(parts[at]):
                    return None
                odd = True                      # "client hates it": a plain "undo that" after it is clear all the same
            before.append(words)
        elif re.fullmatch(r"(?:just )?do (?:it|that)", " ".join(words)):
            continue
        elif words[0] in _KEEP or words[0] == "but":
            return None
        elif re.match(r"(?:i|we) (?:want|need) (?!it|that|this)", " ".join(words)) or re.match(
                r"(?:i|we) (?:meant?|wanted) (?:to |you to )?(?:%s)\b" % "|".join(sorted(_WORK)), " ".join(words)) or joined in ("and", "&", "+", "then", "and then") or not _remark(words):
            if _remark(words) and words[:2] not in (["this", "time"], ["the", "next"]) and words[0] in ("the", "my", "that", "this", "it", "those", "these"):
                return None                     # "undo the light and the camera"
            if _ONLY_IF.search(parts[at]):
                return None
            return Order(_typed_from(line, parts, at), reader.everything, reader.named or "UNDO" in text, reader.scoped, "UNDO" in text)
    return Order("", reader.everything, reader.named or "UNDO" in text, reader.scoped, "UNDO" in text) if ordered else None


def _typed_from(line, parts, at):
    """The line from part ``at`` on, as the artist typed it: folding changes letters, not the number of words."""
    count = len("".join(parts[at:]).split())
    typed = re.search(r"(?:\S+\s*){%d}$" % count, line).group().strip()
    return re.sub(r"^(?:and then|and|then)\s+", "", typed, flags=re.I)
