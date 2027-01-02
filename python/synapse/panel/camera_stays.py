"""A camera that was there doesn't move for a line that is about something else.

"Roughen the lamp", and the model also turns shot_cam: the framing was approved, and nobody asked. ``reads`` sorts the
artist's line into three. MOVE asks for another place, angle or picture, and the move goes. STAY says that the camera
stays, or is plainly about something else (a lens, a light, a material, a prop, the render, a question): the move is
held and a line under the reply says so. UNCLEAR is the rest. There the move goes, because a model that sends one on
an open line ("make him loom over us") has mostly read it right, and a line under the reply names what moved and how
to have it back. So a camera never moves unasked in silence.

A short line that leans on what came before ("a bit more") is read with the lines before it.

Not covered: Python, a transform node or a rig above the camera, a camera whose name doesn't say so when Houdini is
too busy to be asked, and a line that asks for a move of something else in the words of a camera move.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Iterable

from synapse.panel.exposure_hold import plain_text

logger = logging.getLogger(__name__)
MOVE, STAY, UNCLEAR = "move", "stay", "unclear"
_LONGEST = 2000
_BACK = 4                       # how many earlier lines a "bit more" may lean on

_THE = r"(?:the |my |our |this |that |your |its |whole |current |main )*"
_CAM = r"(?:/[\w/]*)?\w*(?:cam(?:era)?s?|kamera|camrea|camera's|cam's)(?:_?\w*)?"
_VIEW = r"(?:shots?|framing|frame|composition|comp|view|viewpoint|picture|angle|perspective|position)"
_STAY = re.compile(
    r"\b(?:(?:don't|dont|do not|never|without|not|no|stop) (?:\w+ )?(?:mov\w*|touch\w*|shift\w*|turn\w*|refram\w*|chang\w*|adjust\w*|mess\w*(?: with)?|alter\w*|nudg\w*|rotat\w*|budg\w*|affect\w*|edit\w*|tilt\w*|pan\w*) (?:%(the)s(?:%(cam)s|%(view)s)|it|anything)(?:(?: itself| position| framing| angle| at all| though| or (?:the )?(?:%(cam)s|%(view)s)))*"
    r"|(?:keep|keeping|leave|leaving|hold|lock) (?:%(the)s(?:%(cam)s|%(view)s)|it|everything(?: else)?)(?: (?:and|or) (?:%(the)s(?:%(cam)s|%(view)s)))?(?: (?:position|framing|move|angle))?(?: (?:exactly|right|just|completely))*(?: (?:where (?:it|she|he)(?:'s| is)?(?: now)?|as (?:it )?is|as it's|alone|still|put|locked(?: off)?|static|fixed|the same|there|unchanged|untouched|in place|the way it is))*"
    r"|%(the)s(?:%(cam)s|%(view)s) (?:itself )?(?:stays?|remains?|should(?:n't| not) move|(?:should|must|has to|needs to) (?:stay|remain|not move)|doesn't move|does not move|is (?:locked|approved|final|signed off|perfect|fine|good|great|ok|okay|right|already \w+|where i want it)|looks (?:good|great|fine|perfect))(?: (?:put|there|still|where (?:it|she|he)(?:'s| is)?(?: now)?|as (?:it )?is|locked|alone|the same|exactly))*"
    r"|(?:i )?(?:like|love) %(the)s(?:%(cam)s|%(view)s)|stay put|(?:no|without(?: any)?) (?:%(cam)s )?(?:mov\w+|refram\w+)|(?:don't|dont|do not|never|no) refram\w*|%(the)s(?:%(cam)s|%(view)s)(?:'s| is) (?:the )?(?:best|perfect|right) \w+|(?:no need|don't need|dont need|no reason|not asking|nobody needs|without having) to (?:touch|move|change|reframe|shift|adjust) %(the)s(?:%(cam)s|%(view)s)|(?:don't|dont|do not|never) let \w+ (?:\w+ )?(?:move|shift|touch|nudge|change|bump) %(the)s(?:%(cam)s|%(view)s)|so (?:nobody|no one|nothing|it) (?:\w+ )?(?:moves?|nudges?|touch\w*|shifts?|bumps?|changes?) (?:it|%(the)s(?:%(cam)s|%(view)s))|(?:i )?(?:like|love) where (?:we are|it is|it's at|the (?:%(cam)s|%(view)s) is)|%(the)s(?:%(cam)s|%(view)s)(?:'s| is| are| was)(?: been)? (?:\w+ )?(?:locked|approved|final|signed off|perfect|fine|good|great|set|done|spot on|sorted)|locked[- ]off|(?:approved|locked) (?:%(cam)s|%(view)s)|same (?:%(view)s|spot|place))\b" % {"the": _THE, "cam": _CAM, "view": _VIEW})
#: These read like a camera's words and aren't: "frame range", "shutter angle", "a wide lens".
_ELSE = re.compile(
    r"\b(?:frame ?(?:range|rate|s? per|count|number)s?|(?:start|end|first|last|current|single|one|every|each|per|test|preview) frames?|(?:at|to|from|on|by|over|for) frames? ?\d+|frames? \d+|\d+ frames?|fps"
    r"|(?:shutter|sun|cone|light|dome|key|fill|rim|spot|bevel|crease|sky|lighting|beam|penumbra) angles?|angles? of (?:the )?\w*(?:sun|light|key|fill|rim|lamp|shutter)\w*"
    r"|depth of field|dof|motion blur|focus(?:ed|es|ing)?(?: (?:distance|plane|point|pull|pulls|closer|further|farther|back|forward|nearer))?|focal (?:length|distance|point)|f-?stop|what (?:frame|shot)|shot (?:name|number)s?|(?:name|rename) \w+(?: \w+)? shot"
    r"|(?:top|front|side|back|rear) (?:light|lights|wall|door|row|panel)|(?:high|low|higher|lower|wide|wider|long|longer|short|shorter|tight|tighter) (?:lens|focal|res|resolution|poly|quality|samples?|exposure|contrast|noise|key|settings?|frequency|aperture|f-?stop|intensity)"
    r"|cam(?:era)?s in (?:the|this)|%s(?:'s)? (?:blur|sampl\w*|near|clip\w*|resolution|res|exposure|iso|shutter|sensor|settings?|name|projection|focus|f-?stop|background)|perspective (?:or|proj\w*|cam\w*)|(?:ortho\w*|isometric) or perspective|(?:lens|focal length)(?: (?:should|be|a|bit|is|to|little|much|too|slightly|touch|even)){0,4} (?:wider|longer|shorter|tighter|closer)|(?:to |from |on |at |(?<!the )(?<!my )(?<!our ))cam(?:era)?[- ](?:left|right)|(?:to |from |on |at |down to )(?:frame|screen)[- ](?:left|right)|(?:toy|security|cctv|prop|web|film|movie|video|old|vintage|speed|surveillance|dash) ?cam(?:era)?s?|(?:fac(?:e|es|ing)|towards?|to|at|from|near|behind|closer to) (?:the )?cam(?:era)?|look\w* through (?:the |my )?\w*cam\w*|highlights? (?:are |is )?clip\w*|clip\w* highlights?|(?:the |this )?(?:whole|entire) (?:image|picture|render|frame|scene) (?:a |bit |little |much |way |more |less )*\w+(?:er|ish)|(?:picture|photo|door|window|safe|bed|bike|wooden|gold|metal) frames?|safe (?:area|frame)|closer look|thirds? guides?|(?:dark|bright|hot|noisy|black|light) (?:in|on) the (?:lower|upper|middle|left|right) third|(?:shot|picture|frame|view) looks?(?: more)? like"
    r"|(?:audio|sound|music)(?: (?:left|right))?|(?:snapshot|screenshot|copy|backup) of the (?:\w+ )?\w+|(?:just |fully |poking )(?:out of|in|into) frame|(?:lens|zoom lens|telephoto|track (?:it|this|that|down)|orbit(?:s|al) \w+|screen ?space|zoomed render|closer to (?:real|the real|reality|gold|black|white|red|blue|\w+ish)))\b" % _CAM)
_NO_THING = (r"(?:the|my|our|this|that|these|those|it|them|him|her|one|ones|all|both|each|everything|thing|top|axis|bit|little|touch|tad|hair|smidge|few|couple|lot|whole|entire|same|other|"
             r"up|down|left|right|back|in|out|around|away|over|forwards?|backwards?|towards?|closer|further|farther|higher|lower|slightly|to|by|so|until|more|less|again|now|please)")
#: "render from shot_cam", "darker in the shot", "tx 3 on the cube", "the character should look down": another thing's place or look.
_OTHERS = re.compile(
    r"\b(?:(?:re-?)?render\w* (?:\w+ ){0,5}?(?:from|through|with|out of|using) (?:the |my |our |this |that )?(?:(?:shot|hero|main|render|current|active|same) )?%s"
    r"|(?:still|image|picture|frame|preview|test|playblast|flipbook|snapshot|screenshot|exr|jpe?g|png) (?:from|through|with|of) (?:the |my |our |this |that )?(?:(?:shot|hero|main|render|current|active|same) )?%s"
    r"|(?:dark|bright|dimm?|warm|cool|soft|sharp|rough|shin|red|blue|green|satur|nois|foggy|haz|smok)\w* (?:(?:shadows?|lights?|lighting|colou?rs?|tones?|highlights?|contrast|look) )?(?:in|across|throughout|for) (?:the |this |our |my )?(?:whole |entire )?(?:shot|frame|picture|view)"
    r"|(?P<set>(?:[tr][xyz]|translate\w*|rotate[xyz]?)(?: [\w.+-]+){0,5}? (?:of|on) (?!(?:the |my |our |this |that )?(?:[\w/]*cam|%s\b|[xyz]\b))(?:the |my |our |this |that )?(?!%s\b)[\w/]+"
    r"|(?:translate|rotate[xyz]?) (?:the|a|an|my|our|this|that|his|her|its) (?!(?:\w+ )?(?:[\w/]*cam|%s\b))(?!%s\b)[a-z]\w*)"
    r"|(?:the|his|her|my|our|this|that) (?!(?:\w+ )?(?:\w*cam|%s\b))(?:\w+ )?\w+ (?:should|must|needs? to|has to|have to|ought to|could|can) (?:be )?(?:look|fac|turn|lean|point|tilt|walk|step|mov)\w*(?: \w+)?)\b"
    % (_CAM, _CAM, _VIEW, _NO_THING, _VIEW, _NO_THING, _VIEW))
_TURN = (r"(?:moves?|moving|moved|turn(?:s|ing|ed)?|rotat\w+|tilt\w*|pan(?:s|ning|ned)?|orbit\w*|swing\w*|rais(?:e|ing)|lower(?:ing)?|bring\w*|pull\w*|push\w*|point\w*|aim\w*|look\w*|fac(?:e|es|ing)|fly\w*|"
         r"slid\w*|shift\w*|nudg\w*|roll\w*|drop\w*|lift\w*|dolly\w*|dollie\w*|crane\w*|track\w*|truck\w*|boom\w*|arc\w*|circl\w*|spin\w*|go(?:es|ing)?|come|sit|plac\w+|put\w*|position\w*|reposition\w*|animat\w+|keyframe\w*|"
         r"match\w*|align\w*|cent(?:er|re)\w*|fram\w+|follow\w*|attach\w*|parent\w*|stick|reset|return|restore|back|step|walk\w*|creep\w*|drift\w*|shak\w*|whip\w*|snap\w*|set up|get|take|start\w*|end\w*|travel\w*|glid\w*|hover\w*|zoom\w*|level|straighten\w*)")
_WHERE = (r"(?:closer|nearer|further|farther|higher|lower|up|down|left|right|back|forwards?|backwards?|behind|above|below|under|over|beside|around|round|inside|outside|away|in|out|too (?:\w+ )?(?:high|low|close|far|wide|tight|left|right|tilted|steep)|"
          r"height|eye level|ground level|knee height|degrees|units?|off|crooked|tilted|straight|level|overhead|corner|doorway|floor|ceiling|from|at|toward\w*|to face|angle)")
_CAM_MOVES = r"\b%s (?:%s)?%s\b|\b%s (?:\w+ ){0,4}?(?:%s|%s)\b" % (_TURN, _THE, _CAM, _CAM, _TURN, _WHERE)
_MOVE = re.compile("|".join((
    # the camera itself, and a word for its place
    r"\b%(t)s (?:%(the)s)?%(c)s\b", r"\b%(c)s (?:\w+ ){0,4}?(?:%(t)s|%(w)s)\b", r"\b(?:new|other|different|better|nicer|previous|old|original|first|last|starting|reverse|opposite|matching|another) (?:%(c)s )?(?:%(v)s|spot|pos(?:ition)?)\b", r"\b%(c)s ?(?:mov\w+|position|placement|path|angle|height|animation|shake)\b",
    # a shot and its angle by name
    r"\bclose[- ]?ups?\b|\b(?:low|high|wide|medium|mid|full|long|tight|tighter|wider|establishing|master|hero|beauty|insert|detail|macro|product|profile|cowboy|aerial|drone|pov|two|2|front|side|top|back|rear|reverse|overhead|insert|tracking|dolly|crane|orbit|turntable|static|ots|dutch|canted|oblique|[\w-]+ish|more \w+|closer|lower|higher|different|dramatic|cinematic|intimate)[- ](?:%(c)s )?(?:angle|shot|framing|view|perspective|composition)\b",
    r"\bbird'?s?[- ]?(?:eyes?)?[- ]?(?:view)?\b|\b(?:worm'?s?|birds?'?)[- ]eyes?\b|\btop[- ]?down\b|\boverhead\b|\bover[- ]the[- ]shoulder\b|\bots\b|\bdutch\b|\beye[- ]?level\b|\b(?:three|3)[- /]?(?:quarters?|4)\b|\bprofile\b|\bpov\b|\bpoint of view\b|\bturn ?table\b|\bvertigo\b|\bhandheld\b|\bwide on\b|\btight on\b|\bcoverage\b",
    # what only a camera does
    r"\b(?:dolly|dollies|dollying|orbit|orbiting|pan|panning|crane|craning|pedestal|truck (?:in|out|left|right)|trucking|boom (?:up|down)|zoom|zooming|whip|rack to|re-?frame|reframing|re-?compose|recomposing|recrop|crop (?:in|out|tighter|closer))\b",
    r"\b(?:tilt|tilting|lean|look|looking|peek|angle|angled|aim) (?:it |slightly |a (?:bit|little|touch|tad) |just |more |way |straight )*(?:up|down|left|right|back|over|through|more|less|at|into|toward\w*|along|from)\b",
    r"\b(?:push|pushing|pull|pulling|move|moving|get|getting|come|go|going|step|stepping|creep|ease|punch|track|tracking|swing|fly|flying|float|drift|circle|spin|walk|slide|arc|rise|descend) (?:it |us |slowly |slightly |really |right |way |just |a (?:bit|little|lot|touch|tad|hair|smidge) |\d+ \w+ )*(?:in|out|back|closer|nearer|further|farther|around|round|over|along|past|through|away|toward\w*|behind|above|below|under|lower|higher|up|down|low|high|tight|tighter|wide|wider)\b",
    r"\b(?:push|pull)[- ](?:in|out|back)s?\b|\bfollow\w*\b(?! (?:the )?(?:naming|convention|rule|same|instruction|step))|\btrack (?:the|him|her|them|with|alongside)\b",
    # what the picture shows
    r"\b(?:in|into|out of|of|fill(?:s|ing)?|within|edge of|off|inside|centre of|center of|across|cut(?:s|ting)? the|leav\w+|enter\w*) (?:the |our |my )?(?:frame|shot|view|picture|screen)\b", r"\b(?:frame|framing|composition|composed|recompose|comp|horizon|head ?room|lead ?room|look ?room|nose ?room|negative space|breathing room|(?:rule of )?thirds?|off[- ]?cent(?:er|re)(?:ed)?|symmetr\w+|parallax|vantage|viewpoint|point of view|perspective)\b",
    r"\b(?:cut(?:ting|s)? off|cutoff|cropped|cropping|clipped|clipping (?:at|on)|chopped|lopped|cut(?:ting)? (?:the|his|her|off|out)|hidden|blocked|blocking|obscured|obstruct\w*|hiding|(?:falls|falling|going|is|are) out)\b",
    r"\b(?:can't|cant|cannot|can not|can barely|barely|couldn't|don't|dont|do not|never|hardly) (?:even |really |actually )?see\b", r"\b(?:want|wanna|need|like|love|let|lets|let's|able|so|where) (?:\w+ )?(?:to )?(?:see|look at|be looking)\b(?! (?:it|them|that) (?:faster|better))", r"\b(?:see|show|reveal|showing|seeing|get|include|feature) (?:me |us |off )?(?:more|less|all|both|the whole|the entire|whole|just|only|a bit|the (?:back|front|side|top|bottom|left|right|other|full|rest|underside)|the sky|the floor|the ground)\b",
    r"\bcent(?:er|re|ered|red|ering|ring)\b|\b(?:empty|dead|more|less|extra|some|too much|no) (?:\w+ )?(?:space|room|air|floor|sky|ceiling|ground)\b|\btoo (?:\w+ )?(?:close|far|tight|wide|small|big|large|high|low)\b(?! res)",
    r"\b(?:shoot|shot|film|view|viewed|see|seen|look|looking|taken|render|captured?) (?:it |this |him |her |them |%(the)s\w+ )?(?:\w+ )?(?:from|through|down|straight|head)\b", r"\bfrom (?:the |a |way |right |far |further |directly |slightly |up |down )*(?:front|side|back|behind|above|below|top|bottom|left|right|ground|floor|corner|door\w*|ceiling|inside|outside|high|low|far|away|other side|opposite side|entrance|window|balcony|street|roof|underneath|overhead|afar|(?:his|her|their|its) (?:point|eyes?))\b",
    r"\bshow (?:me |us )?(?:the|his|her|its|their|our|my|both|all|that|this) (?!(?:[\w-]+ )*?(?:list\w*|values?|nodes?|settings?|names?|numbers?|parm\w*|history|log|code|network|path|stats?|changes?|error\w*|docs?|options?|differences?|render|result\w*|hierarchy|tree|time\w*)\b)\w",
    r"\bmatch\w* (?:%(the)s)?(?:\w+ )?%(v)s\b|\bframe (?:up )?(?:the|a|an|him|her|them|both|it|my|our|this|that|on)\b|\b(?:slow|quick|fast|subtle|gentle|slight|nice|hard|a) (?:camera )?(?:push|pull|crane|track|arc|drift|tilt|roll)\b",
    r"\b(?:a|an|new|another) (?:\w+ ){0,2}?%(c)s\b(?! (?:blur|sampl\w*|shake))|\bsame %(c)s,? (?:on|at|to|from|but) |\bped\b|\b(?:360|one eighty|180)(?: degrees?)? (?:around|about|of|round)\b|\bgo (?:round |around |over )?to the (?:other|opposite|left|right|far|back|front) side\b|\b(?:turn|move|point|aim|tilt|bring|raise|lower|swing) (?:this|that) one\b|\b\d+(?:\.\d+)? ?(?:units?|cm|m|meters?|feet|ft|degrees?|deg|steps?) (?:further |more |to the )*(?:left|right|up|down|back|forward|closer|in|out|higher|lower|away)\b|\b(?:[tr][xyz]|translate\w*|rotate[xyz]?)\b(?! (?:of|on) (?:the )?(?!\w*cam))",
    r"\bsame (?:size|width) (?:in|on)\b|\bhead[- ]on\b|\bstraight on\b",
    # a place given for "it", or for nobody
    r"\b(?:move|shift|nudge|slide|bring|pull|push|turn|rotate|tilt|swing|raise|lower|set|take|drop|lift|get|undo|reset|return|roll|spin) (?:it|us|me|that|this)\b(?! (?:last )?(?:\w*light|colou?r|material|texture|render|exposure)\w*)|\bput (?:it|us|me|that|this) (?!on (?:the|a|my)\b|in (?:the|a) (?!corner))|\b(?:do )?the same (?:with|for|on|to) (?:the |my )?\w*cam(?:era)?\b", r"\b(?:closer|nearer|tighter|wider|farther|further (?:back|away|out))\b(?! (?:gap|spread|falloff|beam|range|lens|to (?:each other|the (?:desk|wall|table|edge))))|\b(?:tighten|widen)\b(?! (?:the|that|those|his|her|its|this) (?!(?:\w+ )?(?:shot|frame|framing|view|comp\w*|top|sides?|bottom)\b))",
    r"^(?:and |now |then |ok |okay |but |maybe |just |please |a |an |bit |little |touch |tad |hair |lot |slightly |way |much |even |more |still |to |the |go |go to |\d+(?:\.\d+)? |units? |cm |m |meters? |degrees? |deg )*(?:left|right|up|down|higher|lower|back|forward|in|out|around|behind|above|below)\b(?: (?:a|bit|little|more|please|again|now|too|up|touch|tad|then|and|the|side|slightly|by|\d+(?:\.\d+)?|units?|cm|m|meters?|degrees?))* ?$",
    r"\b(?:back|return|revert|restore|reset|go) (?:\w+ )?to (?:the |its |our |that |where )?(?:\w+ )?(?:framing|shot|angle|view|position|spot|place|it was|we were|start|original)\b",
)) % {"the": _THE, "c": _CAM, "t": _TURN, "w": _WHERE, "v": _VIEW})
#: "Move the lamp left", "make the plant closer": the place is another thing's. Only the words for a picture count then.
_THING = (r"\b(?:moves?|moving|turn|rotate|tilt|swing|raise|lower|bring|pull|push|slide|shift|nudge|roll|drop|lift|spin|put|place|point|aim|set|take|align|attach|parent|stick|straighten|animate|keyframe|"
          r"make|scale|resize|give|have|want|increase|decrease|change|add|hide|delete|remove|dim|brighten|darken|copy|duplicate) (?!(?:this|that) one\b)(?:(?:the|a|an|my|our|that|this|his|her|their|another|some|all|both|one|two|more) )+"
          r"(?!(?:few|bit|little|touch|couple|tad|hair)\b)(?!(?:\w+ ){0,2}?(?:%s|%s|push|pull|crane|dolly|pan|tilt|orbit|zoom|move|arc|close|ped|360|180|head ?room|lead ?room|look ?room|room|space|air|sky|floor|ceiling|horizon|wide|low|high|tight)\b)(?:[\w-]+)") % (_CAM, _VIEW)
_SHOWS = re.compile(
    r"\b(?:in|into|out of|of|fill(?:s|ing)?|within|edge of|inside|cent(?:er|re) of|off) (?:the |our |my )?(?:frame|shot|view|picture|screen)\b|\b(?:re-?frame|re-?compose|composition|framing|thirds?|dolly|orbit|pan|zoom|close[- ]?up|in frame|(?:can't|cant|cannot|don't|dont) (?:\w+ )?see|cut off|cropped|so (?:i|we) (?:can )?see(?! (?:it|them|that) (?:faster|better))|the whole|entire)\b"
    r"|%s|\b(?:low|high|wide|dutch|hero|front|side|profile|reverse|medium|tight|top|different)[- ]?(?:angle|shot|view)\b" % _CAM_MOVES)
_BY = re.compile(r"\s*(?:[,;:!?]|\.(?!\d)|\n|\b(?:and then|and|then|but|while|plus|also|because|so that|though|only|just)\b)\s*")
_LEANS = re.compile(r"\b(?:it|that|this|them|more|less|again|same|further|even|keep going|another|other|one|too|also|slower|faster|instead|still|before|previous|bit|touch|little|tad|hair|as well|now|yes|ok|okay|there|almost|nearly|half|twice|double|not|stop)\b")
_YES = re.compile(r"\W*(?:(?:yes|yep|yeah|yup|sure|ok|okay|k|please|do it|do that|do so|go ahead|go for it|go|sounds good|perfect|correct|right|exactly|that's right|confirmed?|both|all of it|the (?:first|second|third|last)(?: one)?|option \w|[a-c1-5]|it|thanks|thank you|great|good|move it|continue|carry on|proceed|approved?)\W*)+\Z")
_LENS = re.compile(r"\b(?:lens|focal|\d+ ?mm|go (?:to )?\d+)\b")
#: What lens_hold writes under the reply, and what an artist answers to it.
HELD = "the camera stays where it was"
_AFTER_A_HOLD = re.compile(r"\b(?:mov(?:e|es|ing)|turn|rotate|tilt|raise|lower|bring|shift|nudge|slide|push|pull|swing|aim|point|reframe) (?:it|that|this|too|anyway|as well|also)\b"
                           r"|\b(?:the|a|that|this) move\b|\blet (?:it|that|this) (?:move|go|through)\b|\b(?:do|allow|want|wanted) (?:it|that|this|both)\b")
_KEEPS = re.compile(r"\b(?:keep|same|hold|match)\w* (?:\w+ )?(?:the )?(?:\w+ )?(?:framing|size|composition|frame)\b")


def _plain(line: Any) -> str:
    from synapse.panel.change_claims import _CONTEXT
    return re.sub(r"[ \t]+", " ", plain_text(_CONTEXT.sub("", line if isinstance(line, str) else ""))[:_LONGEST]).strip()


#: The line is about something else. A wish for the picture or the camera beside it still counts.
_TOPIC = re.compile(
    r"\b(?:lens(?:es)?|focal|focus\w*|f-?stop|aperture|bokeh|blur\w*|dof|depth of field|shutter|exposure|expose\w*|stops?|\d+ ?mm"
    r"|\w*lights?\d*|\w*lighting|lit|relight|lamps?|key|fill(?! (?:more|the|up|less|most|half|out))|rim|kicker|bounce|dome|hdri|sun|sunlight|sky|moon|gobo|soft ?box|practicals?|spot ?light|negative fill|shadows?|highlights?|specular|reflections?|refraction|caustics?|glow|golden hour|bright\w*|dark\w*|dim\w*|warm\w*|cool\w*|contrast|intensity|lumin\w*"
    r"|materials?|shaders?|textures?|colou?rs?|colou?red|rough\w*|metal\w*|gloss\w*|matte|shin\w*|bump|normal maps?|displacement|opacity|transparen\w*|glass|paint\w*|wood\w*|concrete|grade|saturat\w*|tint\w*|red|blue|green|yellow|orange|grey|gray|white|black|pink|purple"
    r"|render\w*|samples?|sampling|nois[ey]\w*|denois\w*|resolution|aovs?|exr|karma|husk|4k|2k|hd|1080p?|playblast|flipbook|cache\w*|sim\w*|fog|volume|smoke|haze|mist|fps|timeline|playback|frame range"
    r"|viewport|viewer|network|node|nodes|editor|pane|panel|rename|name[sd]?|group|hide|delete|remove|duplicate|list|tidy|clean|organi[sz]e|hierarchy|snapshot|save|export|scale|resize|taller|thicker|thinner|bigger|smaller|props?)\b")
_ASKS = re.compile(r"^(?:has anyone|did (?:you|anyone|somebody|someone)|what|which|why|how|where|who|when|is|are|does|do|did|was|were|has|have)\b")
#: Beside another topic these may still be a wish for the picture.
_PERHAPS = re.compile(r"\b(?:thirds?|on screen|in frame|in the picture|(?:we're|we are|us|our) (?:\w+ ){0,3}(?:close|far|off|low|high|on|in|position|spot|place)|distort\w*|compress\w*)\b")
_ASKED_ABOUT = re.compile(r"^(?:has anyone|has (?:the|my|our|this) |have (?:you|we|i) |did |was |were |who |when |which |what(?:'s| is| are| was)? )")
_ELSEWHERE = re.compile(r"\b(?:viewport|viewer|network editor|network|playblast|flipbook|timeline)\b")
_PICTURE = re.compile(r"\b(?:re-?frame|re-?compose|composition|framing|(?:can't|cant|cannot|don't|dont) (?:\w+ )?see|cut off|cropped|so (?:i|we) (?:can )?see(?! (?:it|them|that) (?:faster|better))|the whole|entire)\b|%s" % _CAM_MOVES)
#: A camera's own verb with a light or a prop as its object: "orbit the rim light around her head".
_SEEN_FROM = re.compile(r"\bfrom (?:the |a |right |way |down |up )*(?:front|side|back|behind|above|below|underneath|overhead|ground|floor)\b"
                        r"|(?<!pivot )(?<!origin )\b(?:centered|centred|in the (?:dead )?(?:middle|cent(?:er|re)))\b")
_LIGHT_MOVED = re.compile(r"\b%s (?:%s)?(?:\w+ )?(?:\w*lights?\d*|lamps?|key|fill(?! (?:more|the|up|less|most|half|out))|rim|kicker|bounce|sun|softbox|soft box|practicals?|gobo|hdri|dome|prop|cart|props)\b" % (_TURN, _THE))
_PLACED = re.compile(r"\b(?:add|put|place|create|make|build|give|set up|need|want) (?:\w+ ){0,4}?(?:\w*lights?|lamps?|key|fill(?! (?:more|the|up|less|most|half|out))|rim|kicker|bounce|backlight|softbox)\b|\b(?:rim|light|key|backlight) (?:her|him|it|them|the)\b")


def _evidence(text: str) -> bool:
    """Whether the line itself asks for another place, another angle or another picture."""
    if _LENS.search(text) and _KEEPS.search(text) and not re.search(r"\b(?:camera|cam|don't|dont)\b", text):
        return True                                     # "70mm, keep the framing": the camera has to step back for that
    for part in _BY.split(_ELSE.sub(" ~ ", _OTHERS.sub(" ~ ", _STAY.sub(" . ", text)))):
        bare = part.strip()
        if not bare or _ELSEWHERE.search(bare) and not re.search(_CAM_MOVES, bare):
            continue
        light = _LIGHT_MOVED.search(bare) or _PLACED.search(bare)
        if (_PICTURE if light else _SHOWS if re.search(_THING, bare) else _MOVE).search(bare):
            return True
    return False


def _alone(text: str) -> str:
    """What one line says by itself."""
    told = bool(_STAY.search(text))
    if not told and _ASKED_ABOUT.match(text):
        return STAY
    if _evidence(text):
        return UNCLEAR if told else MOVE
    other = _OTHERS.search(text)
    if not told and other and other["set"]:
        return STAY                                     # "tx 3 on the cube"
    if not told and _PERHAPS.search(text):
        return UNCLEAR
    if not told and not _LIGHT_MOVED.search(text) and not _PLACED.search(text) and _SEEN_FROM.search(text):
        return UNCLEAR                                  # "I want the car from behind", "I want the vase centered"
    if told or _TOPIC.search(text) or _ASKS.match(text) or re.search(_THING, _ELSE.sub(" ~ ", text)):
        return STAY
    return UNCLEAR


def reads(line: Any, before: Iterable[str] = (), replied: str = "") -> str:
    """``before``: the artist's earlier lines, newest first. ``replied``: SYNAPSE's last reply."""
    text = _plain(line)
    earlier = [_plain(b) for b in before][:_BACK]
    if not text:
        return UNCLEAR
    if _YES.match(text):                                # a yes is to what SYNAPSE said, or to the line before
        said = [_alone(t) for t in (_plain(replied), *earlier[:2]) if t]
        return MOVE if MOVE in said else UNCLEAR
    if HELD in _plain(replied) and len(text.split()) <= 12 and _AFTER_A_HOLD.search(text) and not _STAY.search(text) and not re.search(_THING, text):
        return MOVE                                     # "go ahead and move it", to "if you want a move too, say so"
    about_it = re.search(r"\b(?:move|shift|nudge|slide|bring|pull|push|turn|rotate|tilt|swing|raise|lower|put|set|take|drop|lift|get|undo|reset|return|roll|spin) (?:it|that|this)\b", text)
    if re.match(r"(?:never ?mind|forget it|no|nah|nope|leave it|scratch that)\b", text) and not _evidence(re.sub(r"^\w+(?: ?mind| it| that)?", "", text)):
        return STAY
    own = _alone(text)
    if own == MOVE and not (about_it and earlier and not _evidence(text.replace(about_it.group(), " "))):
        return MOVE
    if len(text.split()) <= 9 and _LEANS.search(text) and not _STAY.search(text):
        for one in earlier:
            said = _alone(one)
            if said == STAY and about_it and re.search(r"\b%s\b" % _CAM, one):
                return UNCLEAR                          # "how high is the camera?", "drop it to 1.2"
            if said != UNCLEAR:
                return said if own != MOVE or said == STAY and about_it else MOVE
            if not (len(one.split()) <= 9 and _LEANS.search(one)):
                break
    return own


TOOLS = ("houdini_set_parm", "houdini_set_keyframe", "houdini_set_usd_attribute", "synapse_place_camera")
REASON = "no_camera_move_asked"
#: Crop and film back stay out: a resolution or a lens wish may need them.
_PLACES = frozenset((
    "t tx ty tz r rx ry rz p px py pz pr prx pry prz xform translate translatex translatey translatez rotate rotatex rotatey rotatez "
    "lookat lookatenable lookatpath lookatprim lookatposition lookatpositionx lookatpositiony lookatpositionz constraintson constraintspath").split())
_NAMED = re.compile(r"cam(?:era)?(?:s)?(?:\d*|_\w*)$|^(?:\w*_)?cam(?:era)?(?:\d|_|$)", re.I)


def places(name: Any) -> bool:
    low = str(name).lower()
    if "xformop" in re.sub(r"[^a-z]", "", low):
        return True
    last = low.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return re.sub(r"[^a-z]", "", last) in _PLACES and not re.search(r"\d", last)


#: "camera_light", "toy_camera" and "webcam": a light or a prop.
_NO_CAMERA = re.compile(r"light|lamp|key(?!frame)|fill|rim|bounce|toy|security|cctv|prop|vintage|surveillance|dash_?cam|webcam|scam", re.I)


def _named(path: str) -> bool:
    last = path.rstrip("/").rsplit("/", 1)[-1]
    return bool(_NAMED.search(last)) and not _NO_CAMERA.search(last)


def _is_camera(given: dict) -> bool:
    """By its name, else by asking Houdini. False when nobody can tell: the call then goes as before."""
    node, prim = str(given.get("node") or ""), str(given.get("prim_path") or given.get("prim") or "")
    if prim:                                            # the node beside a prim is only where the edit is wired in
        return _named(prim)
    if _named(node):
        return True
    if not node.startswith("/"):
        return False
    try:
        from synapse.panel.named_node import _look

        def look(hou):
            found = hou.node(node)
            return found.type().name().split("::")[0] if found is not None else ""
        return str(_look(look, 2., "panel:camera_stays")) in ("camera", "cam", "stereocamrig", "vrcam", "switcher")
    except Exception:  # noqa: BLE001 -- no Houdini, or a busy one: the call goes as it did before
        logger.debug("the node's type could not be read", exc_info=True)
        return False


def _line(worker) -> str:
    from synapse.panel.claim_check import _is_typed_message, _message_text
    typed = [_message_text(m) for m in getattr(worker, "_messages", None) or () if _is_typed_message(m)]
    replied = getattr(worker, "_replied_before", None)
    return reads(worker._asked(), typed[:-1][::-1], replied() if callable(replied) else "")


def asked(worker, given: dict, placing: bool) -> str:
    """What the line says about this call, which would place or turn something; MOVE when it isn't a camera."""
    said = _line(worker)
    return said if said == MOVE or placing or _is_camera(given) else MOVE
