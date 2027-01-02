"""An answer to the one waiting question: yes, no, a change, a value, or something else.

A yes is the only reading that lets anything run, so it is the narrowest: every
word must be a yes word. One word that is not makes it something else.

Where the yes is a consent (Local only off, a cache, a render, a delete, a held
change) yes words are not enough: "I'm good" is made of them and means no. There
the whole line must be yes phrases, one of them a plain yes (``_PLAIN_YES``).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Mapping

from synapse.scene_recipes import library, names
from synapse.scene_recipes.names import NODE, PRIM

from . import detail, dive, reader, scene_file, words
from .actions import ACTIONS
from .words import Text
from .world import World

CONFIRM, CANCEL, AMEND, ANSWER, OTHER = "confirm", "cancel", "amend", "answer", "other"
NO_VALUE = "no value"         # "teal": a detail for this setup, and it has no value for it
UNCLEAR = "not a plain yes"


@dataclass(frozen=True)
class Reply:
    kind: str
    values: Mapping[str, Any] = field(default_factory=dict)      # only what the answer changes
    options: tuple[str, ...] = ()                                # an answer that fits several things
    why: str = ""
    stepped: bool = False                                        # a value is a step SYNAPSE worked out: shown before it is used


#: Sayings that hold a no-word and mean yes, or hold no answer at all.
_SAYINGS = ((r"\bdon't let me (?:hold|keep|stop) you(?: up)?\b", " ok "), (r"\bbring (?:it|them|that) in\b", " do it "), (r"\bno (?:worries|problem|probs|prob|issues?|objections?)\b", " ok "), (r"\bwhy not\b", " yes "),
            (r"\b(?:stop|quit) asking(?: me)?(?: and)?\b", " ok "), (r"\bdon't (?:ask|worry|wait)(?: again)?\b", " ok "),
            (r"\bnot bad\b", " good "), (r"\bcan't wait\b", " ok "), (r"\bwithout (?:a )?doubt\b", " yes "),
            (r"\bno doubt\b", " yes "), (r"\b(?:oui|ja|jep|jawohl|da|vale)\b", " yes "),
            (r"\bthat's (?:the one|it|right|correct)\b", " yes "), (r"\bmach\b", " do it "))
_YES = frozenset("""yes yeah yep yup yea ye ya aye y sure ok okay okey okie k kk confirm confirmed approve approved affirmative
    absolutely definitely certainly correct right agreed perfect great good fine cool alright go proceed continue
    do build make run start send ship apply create write add place carry on indeed sounds looks lgtm course
    exactly bingo sweet lovely excellent nice bien""".split())
#: Enough on their own. "nice" or "the" is not an answer.
_YES_CORE = re.compile(
    r"\b(?:yes|yeah|yep|yup|yea|ye|ya|aye|y|sure|ok|okay|okey|okie|k|kk|confirm|confirmed|approved?|affirmative|absolutely|definitely|"
    r"certainly|correct|agreed|proceed|continue|lgtm|of course|go|do (?:it|that|this|so)|please do|(?:build|make|run|start|send|apply|create|write|add|"
    r"ship|place) (?:it|that|this)|carry on|(?:sounds|looks) (?:good|great|right|fine|perfect|ok|okay)|perfect|fine|great|good|"
    r"alright|build|start|run|right|exactly|cool)\b")
_YES_FILL = frozenset("""please pls plz thanks thank thx ty cheers you it that this then now just ahead for me i i'm im am is all
    to with and so of the a one ahead with, mate man buddy lets let's by means go't happy away as said shown is'nt
    me's thats that's its it's works for there here we we're good're u let'er er rip 'em em up very much one's
    synapse""".split())
_NO = re.compile(
    r"^(?:\W|\b(?:um+|uh+|hm+|oh|ah|wait|actually|sorry|on second thoughts?|hang on|hold on|ok|okay|yeah|well|so|please)\b)*"
    r"(?:no|nope|nah|naw|negative|cancel|nvm|never ?mind|nevermind|forget (?:it|that|about it|(?:about )?(?:the|this) (?:whole )?(?:thing|lot))|skip(?: it| that| this)?|"
    r"don't(?: do (?:it|that|this)| bother| run it| build it)?|dont(?: do (?:it|that|this)| bother)?|do not(?: do (?:it|that|this))?|"
    r"better not|rather not|i'd rather not|please don't|stop(?: it| that)?|leave (?:it|that)(?: (?:alone|as is|be|there|for now))?|"
    r"not (?:now|yet|this|that|today|really|going to|ok|okay|sure|happy|quite)|drop (?:it|that)|scrap (?:it|that)|abort|hold off|pass|"
    r"kill (?:it|that)|scratch that|changed my mind|i changed my mind|let's not|lets not|absolutely not|definitely not|certainly not|"
    r"no way|hell no|god no|no thanks|no thank you|wait|undo that|back out|get rid of it)\b")
_NO_FILL = frozenset("""no nope nah naw not don't dont do now yet it that this thanks thank you thx ty please pls just for me i i'm im am i'll
    actually sorry ok okay yeah wait hold on hang off second thought thoughts oh um hmm hm let's lets leave as is be alone there the a
    never mind nevermind nvm forget about skip cancel stop drop scrap abort bother changed my mind better rather would i'd really today
    all right alright fine good so well and to then after one again way absolutely definitely certainly pass scratch negative kill
    maybe later tomorrow tonight another time some other day soon moment minute sec sure happy quite yes very funny lol haha ha
    kidding joking want need we we'll will keep how was were whole thing lot by hand myself""".split())
_PUT_OFF = re.compile(r"\b(?:tomorrow|later|tonight|not yet|not now|another (?:time|day)|some other time|next week|"
                      r"in a (?:bit|minute|moment|sec|while)|maybe|perhaps|hold off|hang on|hold on|wait|let me think|i'll think)\b")
_ASKS = re.compile(
    r"\b(?:what|what's|whats|which|how|how's|why|who|who's|whose|when|where|where's|"
    r"is it|is that|is there|is this|is my|are you|are there|are we|are they|will it|will that|will this|does it|does that|does this|"
    r"can it|can i|can you|can we|could you|should i|should we|would it|would that|did you|do you|do i|do we|have you|"
    r"tell me|show me|explain|first check|check (?:that|if|the|it)|confirm (?:the|that|what|which|if|whether)|double[- ]check|"
    r"remind me|wondering)\b|\?")
_IF = re.compile(r"\b(?:if|unless|once|when|until|after|before|but only|as long as|provided|assuming|except)\b")
_LEADS = re.compile(r"^(?:(?:yes|yeah|yep|yup|sure|ok|okay|no|nope|nah|fine|good|great|cool|right|go|actually|wait|hm+|um+|sorry|"
                    r"almost|close|perfect|do it|go ahead|build it|alright)\b[ ,.!-]*)+")
#: Around a new value: "make it 24 instead", "use cam_detail and we're good".
_AROUND = frozenset("""but wider tighter closer instead rather than was meant mean i make it be use with try go change set to at
    on the a an in and we're were good all set then please just not no only one that this bit little mm should value number copies
    actually than it's its let's lets switch swap more fewer less bigger smaller higher lower yes yeah fine do ok also plus
    warmer rougher smoother darker brighter shinier first second third last same everything else keep rest stays unchanged
    tho though name named call called it's prefer want would like better for them there lens size color material lights light
    camera cam render settings engine rim object surface node target source prim path focal length roughness metalness resolution
    count subject frame put onto over of about around like maybe-not say way out as well too sorry guess think let be could would really probably under except top by should s""".split())


def _slots(action: str) -> dict:
    """What each value of this action is, by name."""
    if action in library.RECIPES:
        return {s.name: s.kind for s in library.RECIPES[action].slots}
    return {"node": "scene_node", "collider": "scene_node", "mode": "mode", "on": "on", "name": "name", "description": "words"}


def _things(kind: str, slot: str, waiting, world: World):
    if slot == "camera":
        return tuple(k for k in world.things if k.path in world.cameras)
    if kind == "prim_path":
        return reader._subjects(world)
    if waiting.action == "cache_add":
        return tuple(k for k in world.things if k.path in waiting.options or k.path == waiting.values.get("node"))
    if waiting.action.startswith("cache"):
        among = world.running if waiting.action == "cache_stop" else world.caches
        return tuple(k for k in world.things if k.path in among)
    if waiting.action == "repair_shader":
        return tuple(k for k in world.things if k.path in world.faults)
    return tuple(k for k in world.things if k.kind == NODE and k.path.startswith("/obj"))


def _path_values(text: Text, waiting, kinds, world: World) -> tuple[dict, tuple]:
    """New things for the slots that hold a scene path."""
    slots = [s for s, kind in kinds.items() if kind in ("prim_path", "node_path", "scene_node")
             and s in ACTIONS[waiting.action].slots]
    if "prim_path" in slots:                    # where an import goes: any path, it need not exist
        spot = text.take(r"(?<![\w/])/(?!obj/)[a-z_]\w*(?:/\w+)*")
        if spot:
            return {"prim_path": text.said[spot.start():spot.end()]}, ()
        slots.remove("prim_path")
    if "source" in slots:
        spot = text.take(r"(?<![\w/])/obj/[\w./-]*\w")
        if spot:
            steps = set(re.split(r"[/_\d]+", spot.group().lower()))
            for word in re.findall(r"[a-z]+", text.rest):
                if word in steps:
                    text.take(r"\b%s\b" % word)
            return {"source": text.said[spot.start():spot.end()]}, ()
    if waiting.asks in slots:
        slots = [waiting.asks]
    for slot in slots:
        things = _things(kinds[slot], slot, waiting, world)
        hits = [h for h in words.mentions(text, things)]
        if slot == "camera" and not hits:
            near = reader._named_camera(text, world)
            if len(near) == 1:
                return {slot: near[0]}, ()
            if near:
                return {}, near
        if not hits and waiting.asks == slot:           # a bare "table", or "ground" for /obj/ground_geo
            hits = _loose(text, things)
        if not hits:
            continue
        # "not the chair, the lamp": the one after "not" is the one to drop.
        kept = []
        for start, end, path in hits:
            text.mark(start, end)
            if not re.search(r"\b(?:not|instead of|rather than|than)\s+(?:the |on the |on )?$", text.low[:start]):
                kept.append(path)
        kept = tuple(dict.fromkeys(kept))
        if waiting.action == "scatter_copies" and not waiting.asks and len(kept) == 1:
            before = text.low[:hits[[h[2] for h in hits].index(kept[0])][0]]
            slot = "surface" if re.search(r"\b(?:on|onto|over|across)\s+(?:the )?$", before) else "object"
        if len(kept) == 1:
            return {slot: kept[0]}, ()
        if kept:
            return {}, kept
    return {}, ()


def _loose(text: Text, things) -> list:
    for word in re.finditer(r"[a-z][a-z0-9_]+", text.rest):
        if word.group() in words.FILLER or word.group() in ("top", "node"):
            continue
        match = names.find(word.group(), things)
        if match.status == names.ONE:
            return [(*word.span(), match.path)]
        near = [k.path for k in things if k.path.count("/") == 2 and k.path.startswith("/obj/")
                and word.group() in re.split(r"[_\d]+", k.path.split("/")[2].lower())]
        if near:
            ends = [p + "/OUT" if any(k.path == p + "/OUT" for k in things) else p for p in near]
            return [(*word.span(), p) for p in ends]
    return []


#: "ok, leave it off" repeats the value too, and is not a yes to a consent question.
_HOLDS_BACK = re.compile(r"\b(?:no|not|never|\w+n't|leave|keep|stay|stays|rest|but|instead|rather|than|other|think|guess|actually|sorry|"
                         r"wait|stop|prefer|as)\b")
_ORDERS = re.compile(r"\W*(?:add|build|make|create|render|cache|open|show|turn|switch|delete|move|scatter|insert|find|put|give|"
                     r"change|assign|import|set up)\b")


def _values(text: Text, waiting, world: World) -> tuple[dict, tuple]:
    kinds, action = _slots(waiting.action), waiting.action
    text.take(r"\b(?:instead of|rather than|not) %s ?(?:mm|mil|copies|samples)?(?![\w.])" % words.NUMBER)
    have = ACTIONS[action].slots
    out: dict = {}
    if "name" in have:
        name = words.new_name(text)
        if not name and waiting.asks == "name":
            bare = re.fullmatch(r"\W*(?:call it |name it |use )?(%s)\W*" % (
                r"[A-Za-z]\w*(?:[ -]\w+){0,3}" if action == "network_save" else r"[A-Za-z_]\w*"), text.said)
            if bare and action == "network_save" and _ORDERS.match(text.low):
                bare = None                         # another request, not a name
            name = bare.group(1) if bare else None
            if bare:
                text.mark(0, len(text.low))
        if name:
            out["name"] = name
    if "focal_length" in have:
        mm = words.focal(text)
        if mm is not None:
            out["focal_length"] = mm
    if "resolution" in have:
        res = words.size(text)
        if res:
            out["resolution"] = res
    if "samples" in have:
        many = text.take(r"\b(\d+) samples\b|\bsamples (?:at |of |to )?(\d+)\b")
        if many:
            out["samples"] = int(many.group(1) or many.group(2))
    if "frames" in have:
        span = reader._FRAMES.search(text.low)
        if span:
            text.mark(*span.span())
            first, last = span.group(1) or span.group(3), span.group(2) or span.group(4)
            out["frames"] = first if last is None else "%s-%s" % (first, last)
    if "engine" in have:
        engine = words.engine(text)
        if engine:
            out["engine"] = engine
    if "rim" in have:
        no = text.take(r"\b(?:no|not|without|minus|skip|except|leave|don't need|drop|lose|kill)\b(?: (?:the|a|any|out|need for|on|add))*\s+rim\b(?: lights?)?|"
                       r"\brim(?: light)? off\b")
        rim = None if no else text.take(r"\brim\b(?: lights?)?(?: on)?")
        if no or rim:
            out["rim"] = bool(rim)
    if "upright" in have:
        lean = text.take(r"\b(?:lean\w*|tilt\w*|follow\w*|align\w*)\b(?: (?:with|to))?(?: the)?(?: (?:surface|slope|ground))?")
        up = text.take(r"\b(?:upright|(?:standing |stand |straight )+up|vertical(?:ly)?|standing)\b")
        if up or lean:
            out["upright"] = bool(up)
    if "base_color" in have:
        for slot, stem in (("roughness", "rough"), ("metalness", "metal")):
            amount = words.share(text, stem)
            if amount is not None:
                out[slot] = amount
        shade = words.rgb(text) or words.color(text)
        # "not red, blue" keeps the second.
        while isinstance(shade, str) and re.search(r"\bnot %s\b" % shade, text.low):
            shade = words.color(text)
        if shade:
            out["base_color"] = shade
    if "mode" in have:
        text.take(r"\b(?:not|instead of|rather than) (?:auto(?:matic)?|manual|by hand|default)\b")
        said = text.take_all(r"\b(auto(?:matic(?:ally)?)?|manual(?:ly)?|by hand|use default|default)\b")
        if said:
            word = said[-1].group(1)
            out["mode"] = "auto" if word.startswith("auto") else "manual" if word[0] in "mb" else "use_default"
    if "on" in have and re.search(r"\b(?:turn|switch|leave|put|keep|set) (?:it |that )?(on|off)\b", text.low):
        out["on"] = text.take(r"\b(?:turn|switch|leave|put|keep|set) (?:it |that )?(on|off)\b").group(1) == "on"
    paths, options = _path_values(text, waiting, kinds, world)
    out.update(paths)
    number = {"camera": "focal_length", "scatter_copies": "count"}.get(action)
    if waiting.asks in ("roughness", "metalness"):
        number = waiting.asks
    if number and number not in out:
        aside = text.search(r"\b(?:at |on |from )?(?:frame|shot|version|take)s? \d+\b")
        if aside and number == "count":
            text.odd = aside.group()
        amount = words.count(text) if number == "count" and not aside else None
        if number != "count":
            found = text.search(words._NUM)
            if found and (re.search(r"\b(?:frames?|shot|version|take)\s*$", text.low[:found.start()]) or
                          re.match(r"\s*(?:frames?|fps|units?|meters?|metres?|lights?|degrees?)\b", text.low[found.end():])):
                found = None                            # it numbers something else: left over, so not an answer
            if found and number == "focal_length" and float(found.group(1)) < 4:
                found = None                            # "1" is no lens, nor is "roughness 0.5"
            if found:
                text.mark(*found.span())
            amount = float(found.group(1)) if found else None
        if amount is not None:
            out[number] = amount
    if "count" in have and waiting.values.get("count") and "count" not in out:
        part = text.take(r"\b(half|double|twice)(?: (?:of )?(?:that|it|as many|the number|the count))?\b")
        if part:
            out["count"] = max(1, int(waiting.values["count"] * (0.5 if part.group(1) == "half" else 2)))
    if "description" in have and waiting.asks == "description":
        out["description"] = text.said
        text.mark(0, len(text.low))
    return out, options


_NTH = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "last": 0}


def _nth(low: str, options: tuple[str, ...]) -> str | None:
    """"2", "the second one": a place in the numbered list on screen."""
    said = re.fullmatch(r"\W*(?:(?:no|yes|ok|okay)[,.]? (?=use|the|take|pick|number|option))?(?:(?:use|take|pick) )?(?:(?:number|option|the|no\.?|#) ?)*(\d|first|1st|second|2nd|third|3rd|fourth|4th|last)(?: one| option)?"
                        r"(?: please| pls)?\W*", low)
    if not options:
        return None
    if not said:
        from . import place
        return place.pick(low, options) or None
    at = _NTH.get(said.group(1), said.group(1))
    at = len(options) if at == 0 else int(at)
    return options[at - 1] if 1 <= at <= len(options) else None


def _all_yes(low: str) -> bool:
    said = re.findall(r"[a-z0-9']+", low)
    return bool(said) and bool(_YES_CORE.search(low)) and all(w in _YES or w in _YES_FILL for w in said)


#: A plain yes to a consent question. "good", "fine", "cool", "right" and "great" are not
#: here: alone they also decline, or answer nothing.
_PLAIN = (r"(?:yes|yeah|yep|yup|yea|ye|ya|aye|y|sure(?: thing)?|ok|okay|okey|okie|k|kk|absolutely|definitely|certainly|of course|"
          r"confirm(?:ed)?|approved?|affirmative|agreed|correct|proceed|continue|go(?: ahead(?: (?:and|with) (?:do )?(?:it|that))?| for it)?|"
          r"(?:please )?do (?:it|that|this|so)|please do|by all means|carry on|lgtm|(?:sounds|looks) (?:good|great|right|fine|perfect|ok|okay)|"
          r"that's (?:right|correct)|(?:build|make|run|start|send|apply|create|write|add|ship|place) (?:it|that|this))")
#: May stand beside a plain yes, and never makes one.
_BESIDE = (r"(?:please|pls|plz|thanks|thank you|thx|ty|cheers|right now|now|then|i'm sure|i am sure|mate|man|buddy|synapse|for me|"
           r"good|great|fine|perfect|cool|nice|excellent|alright|all right)")
_PLAIN_YES = re.compile(r"\W*(?:(?:oh|well|just|%s)\W+)*%s(?:\W+(?:(?:and(?!\W+then\b)|just)\W+)?(?:%s|%s))*\W*" % (_BESIDE, _PLAIN, _PLAIN, _BESIDE))
_SAVE_IT = re.compile(r"\W*(?:(?:yes|yeah|yep|sure|ok|okay|please|just|go ahead and)\W+)*save(?: (?:it|that|this|that one|the decision|that decision|this decision|it as a decision))?(?:\W+(?:please|thanks|then|now))*\W*")
#: To "What should the file be called?"
_NO_NAME_YET = re.compile(r"\W*(?:(?:hm+|um+|uh+|well|i|honestly)\W+)*(?:no idea|dunno|don't know|do not know|not sure|unsure|idk|no clue)(?: yet)?\W*")
#: No thanks, in words that are all yes words.
_DECLINES = re.compile(
    r"\W*(?:(?:oh|ok|okay|yeah|no|nah|well|thanks|cool|great)\W+)*(?:"
    r"(?:i'm|im|i am|we're|we are|we) (?:all )?(?:good|fine|ok|okay|alright|set)\b.*|"
    r"(?:it's|its|it is|that's|that is|everything's|all) (?:good|fine|ok|okay|great|perfect) (?:as|the way|how|where|like) .*|"
    r"(?:good|fine|ok|okay|all good) (?:for now|as is|as it is|the way it is)\b.*|"
    r"(?:go|run) away\b.*|cool it\b.*)")
#: A question that has lost its question mark.
_OPENS_A_QUESTION = re.compile(
    r"\W*(?:(?:ok|okay|yes|yeah|so|and|but|wait|oh|well|sure|right|cool|good|great|fine|hm+|um+)\W+)*"
    r"(?:is|are|am|was|were|does|did|should|shall|can|could|will|would|has|have|do|isn't|aren't|doesn't|won't|can't|wouldn't|shouldn't)"
    r" (?:it|its|it's|this|that|that's|these|those|they|there|the|we|you|i|all)\b(?! (?:please|now|then)\b)")


def read(line: str, waiting, world: World) -> Reply:
    """``waiting`` is a ``conversation.Question``, or None when nothing waits."""
    said = _read(line, waiting, world)
    but = said.kind == CANCEL and re.match(r"\W*(?:yes|yeah|yep|sure|ok|okay)\b", line or "", re.I)      # "yes, but I'd rather not have a rim"
    if waiting is None or waiting.action not in detail.SETUPS or waiting.asks:
        return said
    if said.kind == AMEND and detail.another_job(line, waiting, world):
        return Reply(OTHER, why="about the scene")
    if said.kind not in (OTHER, AMEND) and not but:
        return said
    kind, values, stepped = detail.read(line, waiting, world)
    if said.kind == AMEND and not said.options and not (kind == "change" and set(values) > set(said.values)):
        return said                                 # else "grey, and rougher" would lose its second half
    if kind in ("yes", "no"):
        return Reply(CONFIRM if kind == "yes" else CANCEL)
    if kind == "shade":
        return Reply(NO_VALUE, why=values["base_color"])
    return Reply(AMEND, values, stepped=stepped) if kind == "change" else said


def _read(line: str, waiting, world: World, own: bool = True) -> Reply:
    if own and waiting is not None and waiting.action in ("restore_approved", "take_back_mine"):
        from synapse.panel import restore
        return restore.read(line, waiting)
    if own and waiting is not None and waiting.action == "undo_all":
        from synapse.panel import undo_all
        return undo_all.read(line, waiting)
    if waiting is not None and waiting.action == "light_exposure":
        from synapse.panel import exposure_offer                # it knows the lights and the sums
        return exposure_offer.read(line, waiting)
    text = Text(line)
    low = text.low
    consent = waiting is not None and waiting.consent
    for saying, means in () if consent else _SAYINGS:
        low = re.sub(saying, means, low)
    low = " ".join(low.split())
    if waiting is not None and waiting.action == "cache_stop":
        low = re.sub(r"\b(?:stop|kill|end|halt) (?:it|that|the cache|the sim|caching)\b", "do it", low)
    if waiting is None or not low.strip(" .!?,"):
        return Reply(OTHER)
    if waiting.asks is None and low.strip(" .!\U0001f44d\u2705") == "" and re.search("[\U0001f44d\u2705]", low):
        return Reply(CONFIRM)
    if re.search(r"\b(?:brighter|darker|brighten|darken)\b", low):
        return Reply(OTHER, why="about how it looks")   # "make the chair darker" picks nothing
    if waiting.action == "decision_save" and _SAVE_IT.fullmatch(low):
        return Reply(CONFIRM)                           # "Save this as a decision?" "Save it": not the scene file
    plain = bool(_PLAIN_YES.fullmatch(low))
    if "?" in low or not plain and (_OPENS_A_QUESTION.match(low) or _ASKS.search(low) and (consent or not _all_yes(low))):
        return Reply(OTHER, why="a question")
    if re.search(r"['\"].+\s.+['\"]", low) and re.search(r"\b(?:said|says|told)\b", low):
        return Reply(OTHER, why="it quotes someone")
    if waiting.asks is None and not plain and _DECLINES.fullmatch(low):
        return Reply(CANCEL)
    if waiting.asks is None and (plain or not consent and _all_yes(low)):
        return Reply(CONFIRM)
    if waiting.asks is None and _all_yes(low):
        return Reply(CANCEL, why=UNCLEAR)
    low = re.sub(r"^(\W*(?:yes|yeah|yep|sure|ok|okay|good|fine|perfect)\b[ ,]*)(?:except|but only)\b", r"\1", low)
    if _IF.search(low):
        return Reply(OTHER, why="it has a condition")
    no = _NO.search(low) or re.search(r"[.!,;] ?(?:no|nope|nah|don't|cancel|forget it|better not|not yet|not now)[ .!]*$", low)
    if no and all(w in _NO_FILL for w in re.findall(r"[a-z0-9']+", low)):
        return Reply(CANCEL)
    if _PUT_OFF.search(low) and all(w in _NO_FILL or w in _YES or w in _YES_FILL for w in re.findall(r"[a-z0-9']+", low)):
        return Reply(CANCEL)
    if re.match(r"\W*(?:no thanks|no thank you|sorry,? wrong|wrong button|my mistake|no,? let it)\b", low) or re.search(
            r"[.!,] ?no[ .!]*$|\brather (?:you )?(?:didn't|not)\b|\bnot today\b|\bnot (?:right )?now\b", low):
        return Reply(CANCEL)
    if waiting.asks and waiting.options:
        picked = _nth(low, waiting.options) or next((o for o in waiting.options if o.lower() == low.strip(" .!")), None)
        if picked:
            return Reply(ANSWER, {waiting.asks: picked})
    if waiting.asks == "node" and waiting.action == "take_back":
        named = dive.answer(line, {}, waiting.options, world)
        if named is None:
            return Reply(OTHER)
        return Reply(ANSWER, named) if isinstance(named, dict) else Reply(ANSWER, {}, named.options, "several nodes fit")
    if waiting.action == "scene_save":
        if waiting.asks == "name" and (plain or _all_yes(low) or _NO_NAME_YET.fullmatch(low)):
            return Reply(ANSWER, {}, waiting.options)       # "yes" is no name for a file: it asks again
        name = scene_file.answer(line, waiting.asks == "name")
        return Reply(ANSWER if waiting.asks else AMEND, {"how": "as", "name": name}) if name else Reply(OTHER, why="no file name")
    changed, options = _values(text, waiting, world)
    same = {k for k, v in changed.items() if waiting.values.get(k) == v}
    changed = {k: v for k, v in changed.items() if waiting.values.get(k) != v or k == waiting.asks}
    if re.search(r"\b(?:too|as well)\b", low) and any(
            waiting.values.get(k) and kinds_of[k] in ("prim_path", "node_path") for kinds_of in (_slots(waiting.action),) for k in changed):
        return Reply(OTHER, why="it asks for one more")
    lead = _LEADS.match(text.low)
    if lead:
        text.mark(*lead.span())
    left = [w for w in text.left(_AROUND) if w not in _YES_FILL]
    if left:
        return Reply(OTHER, why="not understood: " + " ".join(left))
    if options:
        return Reply(ANSWER if waiting.asks else AMEND, changed, options, "several things fit")
    if not changed:
        # "Yes, turn it on": it repeats what the question already said.
        if same and waiting.asks is None and re.match(r"\W*(?:yes|yeah|yep|yup|sure|ok|okay|go ahead|do it)\b", low) and not (
                consent and _HOLDS_BACK.search(low)):
            return Reply(CONFIRM)
        return Reply(OTHER)
    if waiting.asks:
        return Reply(ANSWER if waiting.asks in changed else AMEND, changed)
    return Reply(AMEND, changed)
