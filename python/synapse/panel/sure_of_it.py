"""Does a reply state a cause or a repair as certain, or does it leave the reason open?

For the line under a material answer on a stage that has not cooked. A reply that says it doesn't know needs no line
that says so again; one that names a cause does. Read part by part, because "I can't tell yet, but the shader isn't
connected" does both. What isn't understood counts as a claim: an extra line costs less than a wrong cause.
"""
from __future__ import annotations

import re

_PARTS = re.compile(r"(?<=[.!?;:])\s+|\n+|,?\s+(?:but|however|though|although|yet|so|and then)\s+(?!far\b)|\s+[-\u2013\u2014]+\s+", re.I)

#: The reason is open: said outright.
_OPEN = re.compile(
    r"(?:\b(?:not|never|cannot)|n['\u2019]?t)(?: [\w'\u2019/]+){0,3} (?:known?|sure|certain|clear|confirm\w*|verif\w*|determin\w*|tell|say|establish\w*|proven?|checked|looked|inspected|enough|cook\w*|pin\w*|rule[ds]?|see|seen|found|worked out|figured|conclu\w*|evaluat\w*|computed)\b|"
    r"(?:^|\b(?:i|we) )(?:(?:still |honestly |really )*(?:can(?:not|['\u2019]t| not)|could(?:n['\u2019]t| not)|don['\u2019]?t|do not|haven['\u2019]?t|have not|won['\u2019]?t)) \w+|"
    r"\b(?:mystery|puzzl\w*|stumped|(?:a|draw\w*) blank|in the dark|blind(?:ly)?|vouch|hidden from (?:me|us|view)|made up|not in a position|(?:evidence|proof|answer) isn['\u2019]?t (?:there|in)|nothing (?:to|has|have|was)(?: \w+){0,2} (?:base|go on|run|work with|show)|no (?:verdict|answer|diagnosis|conclusions?|theory|explanation|proof|evidence)|not yet|"
    r"(?:cause|reason|answer|question|verdict|it|this|that)(?:['\u2019]s| is| stays| remains)?(?: still)? (?:wide )?open|(?:verdict|conclusions?|answers?|diagnosis)(?: \w+){0,2} (?:later|after\w*|pending|wait\w*)|"
    r"has(?:n['\u2019]?t| not| yet to) (?:shown?|surfaced?|revealed?|turned up|come up|been)|(?:only|just) (?:guess\w*|speculat\w*|theor\w*)|pending)\b|"
    r"\b(?:unknown|unclear|uncertain|unsure|unconfirmed|unverified|undetermined|untested|inconclusive|guess\w*|speculat\w*|too (?:early|soon)|premature|no idea|beats me|open question|up in the air|"
    r"(?:nothing|none|no \w+)(?: [\w'\u2019/]+){0,6} (?:cook\w*|confirm\w*|known|explains?|evaluat\w*|proven?|certain)|"
    r"(?:hard|difficult|impossible|tough|tricky) to (?:say|tell|know|judge|pin|be)|(?:no|any|not a) way (?:to|of)|unable to|not able to|"
    r"(?:lack|missing|without|need|want|require)\w* (?:more |the |a |some |any )*(?:info\w*|evidence|data|detail\w*|facts?|proof|cook\w*|look)|"
    r"(?:remains?|still|yet) to be|(?:still|yet) (?:needs?|has|have) to|jump\w* to|don['\u2019]?t want to)\b", re.I)
#: A look at something, or a possibility: neither an admission nor a claim.
_LOOKING = re.compile(
    r"\b(?:check\w*|inspect\w*|look(?:ing)? (?:at|into|in|over|up|closer|through|around)|(?:take|have) a (?:\w+ )?look|verif\w*|confirm\w*|investigat\w*|find out|figure (?:it|this|that)? ?out|examin\w*|dig\w*|review\w*|trac(?:e|ing)|test(?:ing)?|"
    r"(?:re)?cook\w*|evaluat\w*|could be|might|maybe|perhaps|possib\w*|may (?:be|not|have)|candidates?|suspects?|if|whether|let me|let['\u2019]?s|i['\u2019]?(?:ll|d)|i (?:will|would|can|could|need|want)|(?:shall|should|may|can) (?:i|we)|"
    r"want me|would you|do you|tell me|give me|ask (?:me )?again|then (?:we|i)|once|until|after that|afterwards)\b", re.I)
#: What the scene is, without a verdict: "/stage/wear assigns /materials/gold to /ball".
_PLAIN_FACT = re.compile(r"\b(?:assigns?|names?|points? at|is meant to|holds?|sits? (?:in|inside)|lives? (?:in|inside)|is (?:in|inside)|gives?|targets?)\b", re.I)

_VERBS = (r"(?:re)?(?:wire|connect|assign|bind|build|name|start|load|publish|import|create)|change|switch|set|move|raise|lower|add|delete|remove|click|press|hit|swap|turn|enable|disable|fix|correct|replace|insert|put|drop|plug|hook|point|"
          r"use|make|update|increase|decrease|uninstance|unpack|convert|clear|reset|type|enter|drag|flip|toggle|tick|untick|uncheck|edit|adjust|bump|give (?!me)|pull|link|rewrite|strip|install|reorder|repoint|rewire|reconnect|push|open|go")
_REPAIR = re.compile(r"^(?:[-*\u2022\d.)\s]*)(?:(?:just|simply|then|please|and|so|now|to fix (?:it|this|that),?|you (?:need|have|want)(?: only)? to|you (?:must|should)|you['\u2019]ll (?:need|have|want) to|all you need to do is|the fix is to)\s+)*(?:%s)\b|"
                     r"\b(?:and|then|to|just) (?:%s)\b[^.]*\b(?:it|will|done|fix\w*|works?|appears?|shows?)\b" % (_VERBS, _VERBS), re.I)
_BLAME = re.compile(
    r", (?:set|change|switch|move|wire) (?:it|that|this) (?:to|up|over|in|into)\b|"
    r"\bthat['\u2019]?s (?:why|the (?:problem|cause|reason|issue|culprit))\b|\bwhich is why\b|\b(?:problem|cause|reason|culprit|issue|trouble|fault|answer)(?: here)? (?:is|was|comes?|lies)\b(?! (?:not|un\w+|still|yet|open|hidden|hard|that i|something i)\b)|"
    r"\b(?:is|are) (?:the (?:problem|cause|reason|issue|culprit)|to blame|what['\u2019]?s (?:stopping|blocking|breaking))\b|\bcausing (?:it|this|that)\b|\bis (?:clearly|definitely|simply|obviously|plainly|certainly)\b|"
    r"\bbecause\b|\b(?:solves?|fixes|cures?) (?:it|this|that)\b|\b(?:never|doesn['\u2019]?t|can['\u2019]?t|cannot|won['\u2019]?t) (?:shows?|renders?|displays?|draws?|supports?|reads?|picks?|sees?|finds?|handles?|translates?|applies|apply)\b|"
    r"\b(?:the|a) wrong \w+|\binstead of\b|\b(?:is|are) already\b|\boverrid\w+|\b(?:isn|aren|doesn|don|wasn|didn|can|won)['\u2019]?t (?:connect\w*|wired?|match\w*|exist\w*|plugged|linked|point\w*|publish\w*|support\w*|display|bound|hooked|reach\w*|output\w*)\b|"
    r"\b(?:is|are|was|were) (?:not |never |dis|un)(?:connected|wired|plugged|linked|matched|bound|hooked)|\bis (?:wrong|misspelled|mistyped|missing|broken|incorrect|bypassed|disabled|empty)\b", re.I)
_HEDGED = re.compile(r"\b(?:whether|if|might|maybe|perhaps|possib\w*|could|may|likely|probably|suspect\w*|guess\w*|for example|e\.g|such as|like|one of|or)\b", re.I)
_ITEM = re.compile(r"[-*\u2022]|\d+[.)]")
_MAYBE = re.compile(r"\b(?:could|may|might|possib\w*|usual\w*|common\w*|typical\w*|candidates?|suspects?|things|check|look|list|options?|causes|reasons)\b", re.I)
#: "I can't see" and "hard to say, because": what the reply doesn't know, not what the scene does wrong.
_MINE = re.compile(r"\b(?:i|we)(?: \w+)? (?:can(?:not|['\u2019]t| not)|could(?:n['\u2019]t| not)|don['\u2019]?t|do not|haven['\u2019]?t|have not)\b|^can(?:not|['\u2019]t)\b|\b(?:hard|difficult|impossible|too early|too soon)\b", re.I)
_TO_COOK = re.compile(r"\b(?:cook\w*|display flag|/why|viewport to|scene (?:view\w*|graph\w*)|spreadsheet|details? (?:panel|pane|tab)|inspector)\b", re.I)


def leaves_it_open(reply: str) -> bool:
    """The reply admits that the reason isn't known, or only says what it will look at, and names no cause or repair
    as certain."""
    opened = claims = listed = False
    for part in _PARTS.split(reply or ""):
        part = part.strip()
        if not re.search(r"[a-z]{2}", part, re.I) or part.endswith("?") and not _BLAME.search(part):
            opened = opened or part.endswith("?")
            continue
        if listed and (_ITEM.match(part) or listed == "next"):          # one of the possibilities just announced
            listed = "items"
            continue
        listed = "next" if part.endswith(":") and (_MAYBE.search(part) or _LOOKING.search(part)) else ""
        # "Check whether it is missing" and "possible: a path that is wrong" blame nothing.
        if not _HEDGED.search(part) and (_BLAME.search(part) and not re.search(r"\bcook\w*", part, re.I) and not _MINE.search(part) or _REPAIR.search(part) and not _TO_COOK.search(part)):
            return False
        if _OPEN.search(part):
            opened = True
        elif _LOOKING.search(part) or _TO_COOK.search(part):
            opened = opened or bool(re.search(r"\b(?:let me|i['\u2019]?(?:ll|d)|i (?:need|want|will|would))\b", part, re.I))
        elif not _PLAIN_FACT.search(part):
            claims = True
    return opened or not claims and bool(_LOOKING.search(reply or ""))
