"""Did the artist state which lights reach what?

synapse_light_by_role keeps the artist's sentence as the reason behind its light
links. "Add a rim light" is a request and gives no reason; kept, it would come
back later as a decision nobody made. So a sentence is kept only when it says
which lights skip a thing or light only that thing, and only when the artist
typed it. Text only: no tools, no hou.
"""
from __future__ import annotations

import re

from .decisions import UNDO, fold, read

_LIGHTS = (r"\b(?:(?:sun|moon|spot|back|fill|key|rim|side|top|eye)?lights?|lighting|lit|keys?|rims?|fills?|kickers?|bounces?|wash(?:es)?|"
           r"domes?|spots?|rigs?|sun|hdris?|softbox(?:es)?|strips?|panels?|glints?|accents?|glow|illuminat\w+)\b")
_REACH = r"(?:touch\w*|hit\w*|affect\w*|reach\w*|spill\w*|fall\w*|land\w*|illuminat\w*|receiv\w*)"
#: Lights that skip a thing.
_SKIPS = (r"\b(?:skips?|skipping|ignor\w+|exclud\w+|avoid\w*|misses|bypass\w*|unlink\w*|unaffected|left out|apart from|without (?:hitting|touching|lighting)|off limits|"
          r"(?:leaves?|leaving|keeps?|kept|stays?)\b[^.;?!]{0,40}\b(?:off|out|alone|away|unlit|dark)|"
          r"(?:take|remove)\b[^.;?!]{0,30}\b(?:out of|from)\b[^.;?!]{0,30}" + _LIGHTS + r"|(?:block|stop)\b[^.;?!]{0,30}\bfrom\b|"
          r"(?:not|never|dont|doesnt|shouldnt|mustnt|cannot|cant|wont|no longer)\b(?: be (?:lit|hit|touched|reached) by\b| (?:to )?(?:light|lights|see|get|catch)\b|[^.;?!]{0,25}\b" + _REACH + r")|"
          r"(?:gets?|sees?|catch(?:es)?) (?:none|nothing|no)\b|(?:no|none of)\b[^.;?!]{0,25}" + _LIGHTS + r" on|"
          r"(?:everything|everyone|all|whole|rest)\b[^.;?!]{0,40}\b(?:except|but|bar)\b|\bthe \w+ (?:doesnt|dont|does not|do not)\b(?=\s*(?:[.,;]|$)))")
#: Lights kept for one thing. A closing "only" ("a rim light only") limits the request, not the light.
_ONLY = (r"\b(?:only|just|solely|strictly|exclusively|nothing but)\s+(?:be\s+)?(?:(?:for|on|to|at)\s+|ever\s+)?"
         r"(?:(?:hits?|lights?|touch(?:es)?|affects?|reach(?:es)?|sees?|illuminates?|her|him|it|them)\b|(?:the |our |my |its )?/?\w+\s*(?:[.,;]|$))|"
         r"\b(?:for|by)\s+(?:the |our |my )?(?:\w+ ){1,3}(?:only|alone|exclusively)\b(?=\s*(?:[.,;]|$|and\b))|"
         r"= ?(?:the )?\w+ only\b|\bonly (?:the )?(?:\w+ ){1,2}(?:gets?|sees?|catch(?:es)?|receives?)\b|\breserved? (?:it )?for\b|\brestrict(?:ed)?\b[^.;?!]{0,30}\bto\b|\bthe (?:sole|only) thing\b[^.;?!]{0,30}" + _LIGHTS + r"|\bbelongs? to\b|"
         r"\bfor the \w+, not (?:for )?the\b|\band (?:nothing|nowhere|nobody) (?:else|more)\b|\bto (?:the )?\w+, nowhere else\b|"
         r"\bjust for the \w+, not\b")
_OWN = (r"\b(?:gets?|has|have|having|needs?|with|give|gives)\b[^.;?!]{0,25}\b(?:its|her|his|their|a|an) (?:own|private|separate|dedicated)\b[^.;?!]{0,20}" + _LIGHTS +
        r"|" + _LIGHTS + r" (?:all )?(?:of|to) (?:its|her|his|their) own\b")
_LINKED = re.compile("|".join((_SKIPS, _ONLY, _OWN)))
_HAS_LIGHT = re.compile(_LIGHTS)
#: "Add a rim light, just the one", "only add one light": how much to build.
_HOW_MUCH = re.compile(r"\b(?:only|just)\s+(?:that|this|the)?\s*(?:a|an|one|two|three|1|2|3|single)\b(?:\s+\w+){0,2}|"
                       r"\b(?:only|just)\s+(?:that|this)\b(?:\s+(?:one|light))?|"
                       r"\b(?:only|just)\s+(?:add|make|create|put|give|want|need)\b|(?:^|\b(?:please|and|then|can you|could you) )just light\b|(?:^|[.,;] ?)nothing else\b(?! but)")
#: "Skip the fill for now", "only the key light needs to be softer": what to do, or how a light looks.
_WORK = re.compile(r"\b(?:for now|today|this time|yet)\b|\b(?:switch|turn)\w* (?:off|on)\b|\b(?:for|just for) (?:mood|fun|effect|atmosphere|testing|reference)\b|\bno other lights\b|\bframes?\b|\b(?:increase|decrease|raise|lower|reduce|soften|brighten|dim)\b|^(?:please )?(?:skip|ignore|avoid|exclude) (?:the |that |this )?(?:\w+ )?" + _LIGHTS + r"(?=\s*(?:[.,;]|$|and\b|for\b))|"
                   r"\b(?:softer|warmer|cooler|brighter|dimmer|darker|bigger|smaller|sharper|harder|lower|higher|closer|further|farther|stronger|weaker)\b")
_ASKS = re.compile(r"^(?:why|what|which|where|when|how|who|do|does|did|is|are|was|were|should)\b")


def stated(line) -> bool:
    """The sentence says which lights skip a thing, or light only that thing."""
    if not isinstance(line, str):
        return False
    said = _HOW_MUCH.sub(" ", fold(line))
    return any(_LINKED.search(part) and not _WORK.search(part) and not _ASKS.match(part.strip()) and "?" not in part
               for part in re.findall(r"[^.!?;]+[.!?;]?", said)) and bool(_HAS_LIGHT.search(said))


def _words(line) -> str:
    return " %s " % " ".join(re.findall(r"\w+", fold(line or "")))


def saved_already(line, rows, own=""):
    """The standing decision that holds this sentence, or None. The panel saves what the artist
    typed without its lead-in and its reason, so "remember that X because Y" finds the row "X".
    ``own``: the tool's own wording, for lights that are built a second time."""
    for row in rows or ():
        kept = _words(row.get("decision"))
        if len(kept.split()) > 2 and (kept in _words(line) or kept == _words(own)):
            return row
    return None


def typed(line, messages) -> bool:
    """The words of ``line`` stand in one of the artist's own messages, all but one in ten, and
    no later message takes a decision back: a sentence said before "forget that" is not theirs now."""
    words = re.findall(r"\w+", fold(line or ""))
    for message in reversed(list(messages or ())):
        said = set(re.findall(r"\w+", fold(message or "")))
        if words and sum(w in said for w in words) >= 0.9 * len(words):
            return True
        if read(message or "").kind == UNDO:
            return False
    return False


#: What the tool gets in place of a sentence the artist never typed.
NOT_TYPED = "Light the subject by role."


def checked(given, messages):
    """The tool's input, with a rule that stands in none of the artist's messages replaced
    by a plain request, so it is not kept as their words."""
    if not isinstance(given, dict) or not stated(given.get("rule")) or typed(given["rule"], messages):
        return given
    return dict(given, rule=NOT_TYPED)
