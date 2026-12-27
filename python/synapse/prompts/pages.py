"""The panel's own pages and lists by prompt: which line asks for one, and for nothing else.

"Update", "model", "manual", "thread" and "library" are everyday words of the work too. So a
word never opens a page by being in a line. A page opens when the line names it as a thing, and
every other word is one that people use to ask for a page: "can i see the updates pls". One word
that says anything more ("copy the lamp so it updates with the first") sends it to the model.
A page nobody asked for hides the work. A page that was missed costs one more line.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass

from . import words

#: Words around any request for a page. None of them names something in a scene, or changes it.
_AROUND = frozenset((
    "a an the this that these those my your our me i i'm im i'd id rather i've ive we we're us you u it its it's of for to in on at from with about and or so but "
    "is are was were am be been do does did can could will would should may might have has had got get gets getting gotta "
    "what what's whats which who where where's wheres when how how's there there's theres here "
    "show shows see view open opens find look looking looks browse check go goes going give gimme bring pull pop take jump lead point launch display list lists listed listing "
    "want wanna need needs like love let let's lets lemme try know tell put "
    "please pls plz plse thanks thank thx ty cheers hey hi hello ok okay yo yes yeah hmm um uh oh well sorry synapse synapse's "
    "now again real quick quickly fast just then also actually maybe back up over out down off "
    "page pages list lists window windows panel panels screen screens tab tabs menu section view place spot area thing things stuff bit "
    "any all every everything anything something some one ones whole full entire current currently rn right "
    "today yesterday tonight night morning evening week days hours hour ago think guess heard catch another last latest recent recently earlier before since while away lunch gone "
    "where'd what'd i'll meanwhile prefer anywhere somewhere inside within into onto area space reach access accessible find finding found located location kind sort type "
    "great good nice cool awesome handy useful helpful lovely listed end ended ends live lives sit sits stay item items other others else both each first next than because cause cuz bc "
    "if whether so far em them they they're those're ya yall folks mate buddy dude man guys someone anyone people who's whose you're youre you've youve you'd "
    "remind point direct bringing showing looking opening trying try wondering curious asking ask really possibly probably basically kinda sorta literally honestly super very "
    "moment minute min second sec sometime already ever today's more few lot lots couple pick browsing scroll peek glance flip hop head visit return "
    "click press button icon link pulled brought shown displayed appear appears available having seem seems supposed used meant mean remember forget forgot forgotten").split())
_POLITE = re.compile(r"\b(?:please|pls|plz|can|could|would|will|let's|lets|want|wanna|need|like|gimme|give|show|time to|rather|prefer)\b")
#: "While I was at lunch" and "so I can get going" say when or why, not what.
_WHEN = re.compile(r"\b(?:while|since|when) (?:i|we)(?:'ve|'m)? (?:was|were|been|went|got|had|left|stepped|am|are)\b[^.?!,]*")


@dataclass(frozen=True)
class Page:
    action: str
    named: re.Pattern                   # the page, called by a name that means nothing else
    also: frozenset                     # more words a request for it may hold
    not_so: re.Pattern | None = None    # the same words put another way
    order: bool = False                 # it changes something: a question or a remark is no request


def _page(action, named, also="", not_so="", order=False):
    return Page(action, re.compile(r"\b(?:%s)(?![\w'-])" % named), frozenset(also.split()),
                re.compile(not_so) if not_so else None, order)


_SHEET = r"(?:list|page|pages|panel|window|screen|tab|menu|section|settings|view|dialog|form)"
_AI = r"(?:ai|a\.i\.|llm|language model|chatbot)"
_CHAT = r"(?:chat|chats|conversation|conversations|convo|convos)"
_NET = r"(?:networks?|graphs?|setups?|recipes?|node (?:networks?|graphs?|setups?|trees?)|nodes|nets?)"
_FILE = r"(?:scene|file|hip|hip file|project|shot|setup|stage)"
_SUM = r"(?:reports?|summary|summaries|overview|breakdown|write[- ]?up|audit|rundown|run-?through|recap|inventory|stats|statistics)"
_WIRE = r"(?:wires|wiring|noodles|connections(?= .*\b(?:nodes?|network|graph)\b)|(?:connection|connecting|node|network) (?:lines|wires|links|curves)|connectors?|(?:lines|links|connections|cables|curves)(?= (?:between|in|on|for) (?:(?:the|my|all) )*(?:nodes|network|graph|node)))"
_LAY = r"(?:auto[- ]?)?(?:lay out|laying out|layout|tidy|clean|organi[sz]e|arrange|rearrange|re-?layout|straighten|neaten|sort|untangle|unscramble|space|align|line up|spread out|declutter|format|beautify)(?: (?:up|out))?"
_NODES = r"(?:network|node (?:positions?|boxes|placement|spacing|arrangement|mess|spaghetti)|network (?:mess|layout)|nodes|node graph|graph|node network|node tree|node layout|network editor|node view|network view|spaghetti|noodles)"

PAGES: tuple[Page, ...] = (
    _page("open_updates",
          r"(?<!it )(?<!that )(?<!which )(?<!nothing )(?<!everything )(?<!something )(?<!anything )(?<!never )(?<!only )(?<!always )(?<!also )(?<!just )(?<!still )"
          r"(?<!they )(?<!one )(?<!screen )(?<!window )(?<!view )(?<!thing )(?<!panel )(?<!page )(?<!list )(?<!stuff )(?<!not )(?<!the render )(?<!my render )(?<!the cache )(?<!the sim )(?<!this )"
          r"updates(?! (?:the|it|its|them|my|me|this(?! (?:morning|week|afternoon))|that|when|as|if|every|each|with|a|an|and it)\b)|"
          r"update (?:list|log|page|pages|panel|window|feed|center|centre|history|screen|tab|section|messages?)|(?:any|an|the latest|the last|latest|newest) update(?= *(?:$|[?.!,]|on\b|from\b|for me\b|please|pls|yet|available))|for (?:an )?update(?=\W*$)|"
          r"this updates (?:list|page|panel)|"
          r"notifications?|notificatons?|notifcations?|notifs?|alerts?(?: (?:list|page|log|panel|center))?|events? (?:list|log|page|feed)|activity (?:list|log|feed|page)|"
          r"where (?:do|can|could|would|should) (?:i|we) (?:go to )?(?:see|check|find out|look|tell|know)(?: to see)? (?:if|when|whether|what|which|that) (?:(?:my|the|a|any|all|last) )?(?:renders?|caches?|sims?|jobs?|stuff|things|everything)?(?: (?:is|are|has|have|just|was|did))*(?: (?:finish(?:ed|es)?|done|completed?|failed|ended|ready))|(?:list|page|place|thing|panel) (?:that|which) (?:tells|shows|says|lets)(?: me)?(?: know)? (?:when|if|that|what)(?: (?:my|the|a|any))? (?:renders?|caches?|sims?|jobs?|things|stuff)(?: (?:is|are|has|have|just))* (?:finish(?:ed|es)?|done|completed?|failed)|(?:what|everything|anything) (?:synapse|you)(?:'s|'ve)?(?: (?:has|have|is|are|been|been|just))* (?:flagg(?:ed|ing)|told|telling|notified|notifying|alerted|alerting|ping(?:ed|ing))(?: me)?(?: about)?|heads[- ]?ups?|(?:little |red |blue )?dot on (?:the |your |this )?(?:panel|bell|icon)|notices|unread|pop-?ups?|inbox|(?:what(?:'s| is)|whats) the latest(?=\W*$)|(?:who|what|something|whatever) (?:just )?(?:pinged|beeped|dinged)(?: me)?|(?:a|the|that|last) (?:ping|beep|ding)|(?:did|has|have|is) (?:anything|something|everything)(?: else)? (?:finish|finished|complete|completed|come in|came in|fail|failed)|(?:anything|something) (?:done|finished|ready) yet|(?:did|has|have) (?:my |the |that |any |our )?(?:last |overnight )?(?:renders?|caches?|jobs?) (?:just |already |ever )?(?:finish|finished|complete|completed|end|ended|fail|failed)|news(?: ?feed)?|the bell|bell icon|messages(?= .*\bmiss)|(?:what|anything|something|whatever|stuff|things?|one)(?:'s|'d|s|d| did| have| has| that| was)? ?(?:i|we)?(?:'ve| have)? ?(?:miss|missed)|miss(?:ed)? (?:anything|something|any (?:messages|updates)|much)|new messages|status updates|(?:recent|latest|panel|synapse) activity|activity(?=\W*$)|anything for me(?=\W*$)|(?:open|show me|see|check|go to|view) the feed(?=\W*$)|badge on the (?:bell|icon)|(?:which|what) (?:jobs|renders|caches|tasks) (?:have |has )?(?:finished|completed|ended|failed)|(?:when|what) (?:things|jobs|renders|caches|stuff) (?:have |has )?(?:finished|completed|ended|failed)|(?:did )?(?:anything|something) pop(?:ped)? up|(?:is there|there's) an update|(?:finished|completed|done) (?:renders|caches|jobs|tasks|stuff|things)|(?:something|anything) popped up|"
          r"(?:what|anything|something|what all)(?:'s| is| has|s)? (?:new|happened meanwhile|i should know(?: about)?|(?:just |already )?(?:finished|completed|pinged me|popped up|came in|come in)|waiting for me|unread)",
          "heads head-up heads-up little live badge number red dot activity havent haven't seen past told keep log notices job jobs finished-job new newer newest unread miss missed got finished finish finishing done completed complete ended ending happened happening pinged ping popped came come arrived waiting wait waits "
          "render renders renderings cache caches caching caches' sim sims job jobs task tasks lately available read messages message log feed center centre history icon noticed afk desk break coffee overnight cooking cooked notices "
          "beep ding beeped dinged unseen rundown version updated been if whether failed fail errors warnings if anything's something's much sent were wasn't after afternoon hour",
          r"\blive\b|\bwhat finished cooking\b|\bin the (?:view|viewport)\b|\balert (?:me|us|when|if|the)\b|\b(?<!miss )(?<!missed )(?:an|the) alert\b(?! (?:waiting|for me|i|list|page|log|panel|center))|\b(?:send|get|give|want|need|pop) (?:me |us )?(?:a |an )?(?:alert|notification|notif|pop-?up)\b(?! (?:list|page|log|panel|center|history))|\bnotifications? (?:when|if|once|after)\b|\bnotify\b|\bmiss(?:ed)?\b.*\b(?:here|in (?:this|it|that))\b|"
          r"\bput\b|\bshould\b(?! know)|\b(?:it|this|that)(?:'s| is) (?:finished|done|new)\b"),
    _page("open_commands",
          r"(?:slash )?commands(?: (?:list|palette|page|menu))?|command (?:list|palette|menu|page|window|panel|reference|index)|list of (?:all )?(?:the )?(?:things|stuff|actions|features) (?:you|synapse|this panel|this thing|this|it) can do|"
          r"what (?:are|is) (?:you|synapse|this panel|this thing) (?:capable of|able to do|good for)|(?:how many|which) things (?:can you|you can) do|what else does (?:this|it|synapse|this panel) do|(?:what's|whats|what is|everything) available (?:in|on|from) (?:this panel|the panel|synapse|here)|"
          r"(?:what|everything|all|whatever|things|stuff|what else|what all|anything)(?: (?:kinds?|sorts?|types?) of (?:things|stuff|commands|questions))?(?: (?:that|the stuff|the things))?(?: else)? (?:can )?(?:you|u|synapse|this panel|the panel|this|this thing|it|i)(?: can| is| are)?(?: able to| capable of)? (?:do|doing|type|ask(?: you)?(?: for| to do)?|type|say|tell you)(?=(?: (?:in|from|with) (?:here|this panel|the panel|synapse)| here| for me| to do| exactly| anyway)*\W*(?:$|[?.!,]))|"
          r"(?:your|all the|all your|synapse|panel|the panel's|synapse's|available|possible|every) (?:actions?|features?|capabilities|functions?|abilities|options?|tricks)|what are my options|"
          r"(?:actions|features|capabilities|functions|abilities) (?:list|you have|(?:are )?available|of (?:synapse|this panel|the panel))|cheat ?sheet|(?:menu|list) (?:of|with) (?:all )?(?:your |the )?(?:actions|commands|features|options)|(?:every|each|all) (?:single )?commands?(?: (?:that )?(?:you|synapse) (?:have|has|know|knows|take|takes))?|(?:its|synapse's) (?:actions|features|commands|abilities)|(?:everything|what|all|things) (?:you're|you are|synapse is|(?:the|this) panel is|this is|it's|it is|this thing is) (?:able to do|capable of|good for)",
          "rundown single every know take run-down slash help catalog catalogue kind kinds sort command commands do able can available possible action actions feature features capabilities capable functions function abilities options option type say ask use palette reference index offer support supports possible exactly",
          r"\bcommands? (?:for|to|in|from|on|of) (?:this|that|it|the)\b(?! panel)|\bdo (?:with|about|to|on) (?:this|that|it|these|those)\b|\boptions? (?:on|for|of|in) (?:this|that|it|these|those)\b(?! panel)|\bshould\b"),
    _page("run_doctor",
          r"(?:the |synapse )?doctor|(?:synapse )?(?:health|install|installation|system|self|setup)[- ]?(?:check|check-?up|test)(?: page)?|diagnostics?(?: page)?|diagnose synapse|"
          r"synapse(?:'s)? (?:is |was |got )?(?:(?:setup|install|installation|installed|set ?up|running|working|healthy|health|broken|(?:feels|seems|looks) (?:broken|off|wrong)|ok|okay|acting (?:up|weird|strange|funny))\b ?)+|"
          r"(?:install|installation|health|setup) (?:of|for) synapse|(?:something|anything|what)(?:'s| is)? (?:feels |seems |is |looks )?(?:wrong|broken|off) with (?:the |my )?(?:synapse(?: install| plugin| panel)?|panel|plugin)|(?:check|verify|test) (?:that |if |whether |on )?synapse|(?:check|verify|test|diagnose) (?:the |my |your )?install(?:ation)?|(?:the |my |your )install|(?:check|diagnose|test|examine) (?:yourself|your own (?:setup|install|installation|health))|synapse (?:isn't|isnt|is not|not|doesn't|won't) (?:working|work|load|loading|responding|start)|(?:is |are |if )?(?:everything|it|it's|synapse|all|the plugin|you)(?: is| was| are)?(?: all)? installed|your health",
          "itself run plugin feels feel seems start do installed install installation setup set working works work running healthy health properly correctly fine ok okay right correct good broken wrong off diagnose diagnostic verify test sure make if whether everything's "
          "status issues issue problem problems problem acting weird strange funny up state ready checkup check-up proper seems",
          r"\b(?:check|test|diagnostics?) (?:on|of|for|in) (?:this|that|it|these|those)\b"),
    _page("open_model_picker",
          r"(?:%(ai)s|chat|local|cloud|available|other|qwen|claude) models?(?: (?:list|picker|menu|page|selector|options))?|llms?|(?:the |which |what |another |a different |other |your )(?:ai|brain)|model (?:list|picker|menu|page|selector|selection|chooser|settings|options|dropdown)|(?:list|menu) of (?:ai |the )?models|"
          r"(?:switch|change|pick|choose|select|swap|use|try|using|changing|switching|picking|choosing|running|running on|want|need)(?: to| over to| out| between)?(?: the| a| an| my| your| another| some)?(?: (?:different|other|faster|smarter|better|cheaper|bigger|smaller|stronger|new|local))?(?: (?:ai|llm))? (?:models?|ai|llm|brain|(?:ai|chat) engine)|"
          r"(?:which|what|whats|what's)(?: (?:ai|the|other|kind of))? models?|(?:which|what) (?:ai|llm|brain)|(?:different|another|other|faster|smarter|better|cheaper) (?:ai |llm )?(?:model|ai|llm)|models" % {"ai": _AI},
          "ai llm switch change pick choose select swap use using try different another other faster smarter better cheaper bigger smaller stronger quicker smart local cloud chat chatting talk talking speak speaking brain model models engine engines options available "
          "running run answering answers powering selector dropdown i'm swapping switching changing picking choosing",
          r"\b(?:my|both|these|those|our) models\b|\b(?:show|see|view|open|get|give|bring|pull|find|check|look at)\b(?: me)?(?: up)? (?:the|my|this|that|our) model\b(?! (?:list|picker|menu|page|selector|selection|chooser|settings|options))|\b(?:which|what) model (?:is|was) (?:this|that|it|here)\b|\bmodels? (?:in|on|from|over|up|down|back) (?!the panel)|\bbigger model\b(?!.*\b(?:ai|chat|talk))"),
    _page("open_connect_models",
          r"api[- ]?keys?(?: (?:page|screen|settings|section))?|(?:%(ai)s|model|claude|anthropic|openai|open ai|gemini|google|openrouter) (?:api )?(?:keys?|service|services|provider|providers|account|accounts|connections?|login|credentials)|"
          r"keys? for (?:the |my |an |your )?(?:%(ai)s|models?|claude|anthropic|openai|gemini|provider|service)|(?:ai |model )?providers?|connect(?:ed)? (?:models?|services|an? (?:ai|model|service|provider)|accounts?)|connections? (?:page|screen|settings|section|tab|menu|panel|window|managed|handled|set up|kept|live|manager|management)|"
          r"(?:connect|hook|link|sign|log|plug|log ?in|sign ?in)(?: (?:up|in|into))?(?: (?:to|with))?(?: (?:my|an?|the|another|synapse|you|this|panel))*(?: (?:up|in|into))?(?: (?:to|with))? (?:(?:cloud|online|hosted|remote) models?|%(ai)s|claude|anthropic|openai|gemini|chatgpt)|(?:open|go to|take me to|get me to|manage) (?:the |my )?connections|^\W*(?:my |the )?connections(?=\W*$)" % {"ai": _AI},
          "cloud online hosted remote managed handled manager management ai api key keys enter add paste type set change replace remove update connect connected connecting hook link sign log login plug in into account accounts service services provider providers manage edit new another different credentials token "
          "claude anthropic openai gemini google chatgpt model models settings setup configure input insert store up"),
    _page("open_setup_list",
          r"(?:scene |solaris |ready[- ]?made |pre-?made |pre-?built |starter |built[- ]?in |available |canned |default |standard |synapse )*setups(?: (?:list|page|menu))?|(?:setup|scene) catalog(?:ue)?|"
          r"(?:ready[- ]?made|pre-?made|pre-?built|starter|canned|template|built[- ]?in) (?:scene )?(?:scenes?|setups?|templates?|kits?|rigs?|stuff|things|builds?)|setups? (?:list|menu|page|library|templates?|options)|(?:scene |setup |starter |any |your |the )?templates|"
          r"what(?: (?:kinds?|sorts?|types?) of (?:things|stuff|scenes?|setups?))?(?: else)? can (?:you|synapse|u) (?:build|make|set up|create)(?=(?: for me| out of the box| from scratch| right away| in here| here| by yourself| on your own)*\W*(?:$|[?.!,]))|"
          r"(?:everything|things|stuff|all the things|what|scenes)(?: that)? (?:you|synapse) (?:can |could )?(?:build|set up)(?=(?: for me| in here| here)*\W*(?:$|[?.!,]))",
          "box scratch catalog catalogue scene scenes solaris setup setups ready made ready-made readymade premade pre-made prebuilt pre-built starter built builtin built-in canned default standard template templates use kit kits kind kinds sort type types "
          "build builds make create set have available choose pick options offer library come comes ship",
          r"\b(?:save|saved|stored|kept)\b|\bsetups use\b|\b(?:make|build|create|set up) (?:me )?(?:a|an|the|some|two|three)\b(?! list)|\b(?:make|build|create)\b(?! for me)(?: \w+)* setups\b(?!.*\bfor me\b)"),
    _page("open_render_workspace",
          r"render(?:ing|s|er)?[- ]?(?: settings| setup)?[- ]?(?:workspace|wks?pa?ce?|work ?space|page|window|dialog|panel|tab|screen|section|menu|area|desk|side)|"
          r"where (?:to|(?:do|can|would|should) (?:i|we)) (?:go to )?(?:(?:start|launch|kick off|set ?up|do|manage|handle|submit|configure) (?:a |the |my |our )?render(?:s|ing)?|render(?: (?:from|stuff|things))?)|"
          r"(?:go to|take me to|jump to|switch to|switch (?:the |this |your )?panel (?:over )?to|over to|bring me to|get me to) (?:the |my )?(?:render(?:ing)?|renders)(?: (?:mode|view))?(?=(?: (?:in|of|on) (?:this|the|your) panel| please| pls| now| thanks)*\W*$)|(?:take me|go|get me|bring me|send me) (?:to )?where (?:i|we) (?:can )?(?:start |launch |do |set up )?(?:the |my )?render(?:s|ing)?(?: (?:stuff|things))?|(?:place|page|spot|area|bit|part) (?:where|for|to) (?:i |we |you )?(?:can |do |set up |start |launch )*(?:the |my )?render(?:s|ing)?|workspace for render(?:s|ing)",
          "render renders rendering renderer workspace work space switch set setup settings start kick launch do submit manage handle dialog part side me i",
          r"\brender (?:window|panel|tab|view)s? (?:to|is|for|in|on)\b"),
    _page("open_saved_networks",
          r"(?:saved|stored|kept) (?:%(net)s|stuff|ones|things|items|library|work|node stuff|builds?)(?: (?:list|page|library|panel))?|%(net)s (?:that )?(?:i|we)(?:'ve|'d)?(?: have)?(?: (?:already|previously|once|ever))? (?:saved|stored|kept|put away|put aside|stashed|made and saved)|"
          r"(?:did|have) (?:i|we) (?:ever |already )?(?:save|saved|store|stored|kept|keep) (?:any |some |a )?%(net)s|(?:network|networks|my|node|graph|nodes|setup|recipe|saved|your|synapse|node network|our) library(?! (?:node|lop|sop|path|file|material|asset)s?\b)|library(?: of (?:my |saved |the )?(?:%(net)s|stuff|things)| page| tab| panel)|(?:everything|stuff|things|what|the ones|ones|whatever)(?: that)? (?:i|we)(?:'ve)?(?: have)? (?:saved|stashed|stored)|"
          r"(?:what|which) (?:of my )?%(net)s (?:have|did|had) (?:i|we) (?:save|saved|store|stored|keep|kept)|(?:i|we)(?:'ve)?(?: have)? (?:saved|stored|stashed|kept|put away) (?:a |an |some |my |the |that |this )?(?:\w+ )?%(net)s|(?:open|show|show me|go to|see|browse|view|find|my)(?: my| the)? saved(?=(?: please| pls| page| list| tab)*\W*$)|^\W*saved(?=\W*$)" % {"net": _NET},
          "did have saved save stored store kept keep stashed library network networks net nets node nodes graph graphs setup setups recipe recipes tree trees reuse use load ago previously already ever once month old work other day days items them",
          r"\bkeep\b|\b(?:save|store) (?:the|this|these|my|it|that|a|an)\b|\b(?:is|was|are|were) (?:it|this|that|the \w+|everything) saved\b|\bload (?:the|this|that|it)\b"),
    _page("open_help",
          r"help (?:area|page|pages|section|docs|documentation|menu|files?|center|centre|panel|window|screen|tab|guide|manual|system|text|topics|stuff)|(?:synapse )?(?:user |user's |users |quick ?start |getting started |synapse |beginner )?(?:manual|guide|handbook|documentation|docs|instructions|tutorials?|faq|readme|how-?to)|quick ?start|getting started|"
          r"how (?:do|does|can|would|to)(?: (?:i|you|one|we|u))? (?:use |work )?(?:synapse|this panel|the panel|this thing|this tool|this chat|this plugin)(?: works?)?|how (?:synapse|this panel|the panel|this thing|this tool) works|"
          r"(?:help|lost|stuck|(?<!what's )(?<!whats )(?<!anything )new|started|confused)(?: me)? (?:using|with|on|in|to|about|by|understand(?:ing)?) (?:synapse|this panel|the panel|this thing|this tool)|(?:open|show|show me|see|launch|bring up|pull up|view)(?: the| your| me)? help|(?:manual|guide|documentation|docs|instructions|tutorials?|help) for this(?: (?:thing|tool|panel|plugin))?(?=\W*$)|^\W*(?:halp|help|helpp+|hlep)(?=\W*$)",
          "halp info information guidebook help manual guide docs documentation doc read learn learning use using works work working don't dont not no idea sure lost stuck new started start starting confused understand user beginner written tool plugin explain explains instructions somewhere quickstart handbook tutorial tutorials exist",
          r"\b(?:for|on|about|of) (?:this|that|it|these|those)\b(?! (?:panel|thing|tool|plugin|chat))(?<!(?:.manual|..guide|...docs) for this)|\b(?:to|in|on|is|be|set) manual\b|\bthe guide\b(?! (?:for|to|on|of)\b)"),
    _page("new_conversation",
          r"(?:brand[- ]?new|new|fresh|empty|blank|clean|another|separate) (?:%(chat)s|chat (?:window|thread|session)|thread|session)|(?:clear|wipe|reset|restart|empty|close|end|forget|clean)(?: out| up)? (?:this |the |our |my |whole |entire |all |current )*(?:%(chat)s|chat history)|"
          r"(?:%(chat)s) (?:from scratch|over|fresh)|start (?:over|fresh|again)(?=.*\b%(chat)s\b)|(?:start|begin) (?:a|the) %(chat)s (?:over|again|fresh)" % {"chat": _CHAT},
          "start starting begin beginning create make clear wipe reset restart empty close end forget clean slate fresh scratch over new brand blank another separate chat chats conversation convo thread session talk history old this subject topic different",
          r"\b(?:back|restore|undo|reopen)\b|\bthread of\b"),
    _page("restore_session",
          r"(?:last|previous|prior|old|older|earlier|lost|yesterday'?s|recent|parked|that|our|my)(?: (?:synapse|synapse's|chat|whole|last|previous|old))* (?:%(chat)s|session|thread|discussion|chat history)|(?:%(chat)s|session|discussion)(?: history)? (?:back|from (?:before|earlier|yesterday|last|this morning)|before|again|(?:we|i) (?:had|were|was)|is gone|vanished|disappeared|got (?:lost|wiped|cleared))|"
          r"(?:closed|lost|killed|cleared|wiped)(?: out)? (?:the |my |our |this |that )?(?:%(chat)s|session)\b.*\b(?:last|previous|back|recover|restore|reopen|undo)(?: (?:one|it))?|(?:restore|reopen|recover|resume|reload|bring back|get back|continue|pick up|pull back up)(?: to)?(?: the| my| our| that)? (?:%(chat)s|session|thread)|undo (?:the |that |my |this )?(?:new|clear\w*|fresh)(?: (?:chat|conversation))|(?:last|previous|old|earlier) (?:session|chat|conversation|convo)(?:'?s)? (?:messages|history|log)|(?:where|what) we (?:left off|were(?: talking about| at| discussing)?)" % {"chat": _CHAT},
          "oops whoops damn killed yesterdays yesterday's messages restore reopen recover resume reload load continue pick left lost lose losing crash crashed crashing closed close restart restarted restarting reboot rebooted houdini gone vanished disappeared accidentally accident went where we were had having talking discussing "
          "talked discussed old older previous prior chat conversation convo thread session history return undo wiped clear cleared cut discussion wrong new started opened after by mistake on",
          r"\b(?:delete|clear)\b|\b(?:start|open|begin|make) (?:a |an )?(?:new|fresh|blank|empty)\b|\bhow (?:do|does)\b.*\bwork\b"),
    _page("scene_report",
          r"(?:whole |entire |full )?%(file)s(?:'s)?(?: (?:full|quick|short|status|health|contents?))? (?:%(sum)s|contents|check-?up)|%(sum)s(?: page)? (?:of|on|for|about|from) (?:(?:the|this|my|our|what's in|whats in|what is in|whole|entire|full|current|open|everything|all|in|that's|thats|that|is) )*(?:%(file)s|everything|here|it all|it|this)|"
          r"(?:summari[sz]e|audit|report on|document|sum up|recap|describe|inventory|run through|go through|walk me through|break down)(?: (?:the|this|my|our|whole|entire|full|current|open|all|of|everything|that's|thats|what's|whats|in))* (?:%(file)s|everything|here)|"
          r"(?:what|whats|what's|what all|everything|all|anything|something|stuff|broken|wrong|list)(?: (?:is|have|do|we|i|got|has|that's|thats|that|actually|all|exactly|broken|wrong|errors?|out|there|the|stuff|been|everything|of|going|on))* (?:in|inside|with|within) (?:this|the|my|our|that)(?: (?:whole|entire|current))? %(file)s|"
          r"(?:full|quick|complete|short|scene|overall) (?:%(sum)s)|(?:what|whats|what's)(?:'s| is)? (?:this|the|my|our) (?:whole )?(?:scene|file|project|shot|hip) (?:made (?:up )?of|built (?:from|of|out of)|composed of|about|consist of)|report" % {"file": _FILE, "sum": _SUM},
          "made built composed consist scene file hip project shot setup stage report overall summary overview breakdown write writeup audit rundown run through recap inventory stats contents content inside within broken wrong issues errors problems going happening summarize summarise sum document describe walk quick short complete detailed high level brief "
          "make generate create inherited handed opened idea no what's have don't dont clue status health everything's break exactly actually explain sense wrote someone's someone else's person's else been full-on basic simple",
          r"\breport (?:a|the|back|this|that)\b(?! (?:scene|file|hip|project|shot|whole|entire|full))|\b(?:make|create|generate) (?:the|this|a|my) (?:scene|file|shot|project|stage|setup)\b(?! (?:report|summary|overview|breakdown|audit|rundown|inventory|recap))|\bshot (?:list|setup)\b|\bdescribe (?:the|this|my|our) (?:shot|setup)\b"),
    _page("identify_selected",
          r"(?:what|whats|what's|which)(?:'s| is)? (?:this|that|the) node (?:i'm|im|i am) (?:on|in|at)|(?:what|whats|what's|which|wats)(?:'s| is| are| did| do| have| these| this| those| that| the| node| nodes| thing| things| one| ones)*(?: (?:i|we|i've))?(?: (?:have|got|just|currently|even|actually))* (?:click(?:ed)?|pick(?:ed)?|select(?:ed)?|highlight(?:ed)?|grab(?:bed)?)(?: (?:on|here|rn|right now|now|there))*|"
          r"(?:identify|tell me|tell me about|describe|explain|name|label)(?: (?:the|my|this|these|those|me|us|what's|whats|current|what|i|have|is))* (?:selection|selected(?: (?:node|nodes|thing|things|one|ones|stuff))?)",
          "selected selection select picked pick clicked click highlighted highlight grabbed node nodes thing things identify describe explain name label called even exactly two three four few couple both"),
    _page("spatial_read",
          r"(?:the |my |our |this )?cam(?:era)?(?:'?s)? (?:path|move|movement|motion|route|trail|travel|trajectory|track)(?: (?:check|read|view|report))?|(?:path|route|trail|trajectory|move|movement) (?:of|for) (?:the |my |our )?cam(?:era)?|(?:path|route|trail) (?:the |my |our )?cam(?:era)? (?:takes|follows|travels|makes)|"
          r"(?:where|how) (?:does |is |will )?(?:the |my |our )?cam(?:era)?(?: is| does)? (?:go|goes|going|move|moves|moving|travel|travels|fly|flies)|(?:does|is|will|did) (?:the |my |our )?cam(?:era)? (?:hit|clip|touch|bump into|collide with|cross|crash into|go(?:ing)? through|intersect)(?:ting|ing|ping)? (?:anything|something|any|the)|(?:check|test) (?:the |my )?cam(?:era)? for (?:collisions?|clipping|clearance)|spatial (?:read|check|view|report)|"
          r"cam(?:era)?(?: (?:is|be|get|gets|getting|going|gonna|to|ever|come|comes|does|will|too|come|run|bump|about))* (?:clip|clips|clipping|hit|hits|hitting|collide|collides|bump|bumps|crash|crashes|crashing|passes|passing|touch|touches|into|close|near|intersect)(?: (?:into|to|through|with|on))?(?: (?:anything|something|things|stuff|geo|geometry|(?:any |the |a )?(?:walls?|floor|ground)|the set|objects|any geo))?",
          "wall walls floor ground touch touches passes passing crash crashes way fly camera cam camera's path move movement motion route trail travel trajectory track draw plot trace visualize visualise map close near nearly anything far hit clip clipping bump collide things stuff during along across whole shot flies fly through set gets comes geo geometry objects clearance collisions collision closest nearest misses miss distance distances measure "
          "going gonna ever too run into takes follows does its it whether if viewport check cams camera's cam's",
          r"\b(?:give|make|need|want|put|get) (?:me )?(?:a|an|another|some) (?:new )?(?:cam|camera|move)\b|\bmake\b|\b(?:move|get|bring|keep|pull|push|put) (?:the |my |our )?cam|\bput\b|\b(?:cam|camera|it) (?:to|up|down|over|back|closer)\b(?! (?:hit|clip|go))"),
    _page("flow",
          r"%(lay)s (?:(?:the|my|this|all|these|those|of|up|out|selected|whole|entire|current|messy|network|node) )*(?:%(nodes)s)(?: (?:layout|graph|editor))?|(?:%(nodes)s) (?:%(lay)s)|(?:%(nodes)s)\b.*[,.;] *(?:please |can you |just )?(?:(?:%(lay)s) (?:them|it|this|that)|(?:line|clean|tidy|sort|space|lay|straighten) (?:the |my )?(?:nodes|them|it|things|everything))(?: up| out)?|(?:auto[- ]?)?(?:lay out|layout) everything|(?:boxes|nodes|things|everything|stuff)\b.*\b(?:in|on) the (?:network(?: (?:editor|view|pane))?|node (?:view|graph|editor)|graph)\b.*\b(?:%(lay)s|line|tidy|sort|clean) (?:them|it|this|that|everything)(?: up| out)?|make (?:the |my |this |these )?(?:%(nodes)s) (?:look )?(?:neat|neater|tidy|tidier|clean|cleaner|readable|nice|nicer)|fix (?:the |my |this )?(?:node |network )?layout|%(lay)s (?:the |this |my )?(?:mess|spaghetti|tangle) of (?:nodes|wires)|^\W*(?:auto ?)?(?:flow|layout)(?=\W*$)|(?:lay|space|spread|line|clean|tidy|sort) (?:the |my |these |those |all |this |selected )*(?:%(nodes)s) (?:out|up)|auto[- ]?(?:layout|arrange|organi[sz]e)" % {"lay": _LAY, "nodes": _NODES},
          "fix tangle neater tidier nicer boxes box positions position placement spacing arrangement declutter format line pane view flow scattered lay layout auto tidy clean cleaner cleanup organize organise arrange rearrange straighten neaten untangle sort network networks node nodes graph graph's editor nicely neatly nice neat properly automatically automatic better mess messy spaghetti ugly unreadable readable hard read overlapping overlap overlaps chaos "
          "everywhere total make so too it's looks selected can't cant of themselves its hot horrible terrible follow crowded easier",
          r"\b(?:how|why|what|which|where|when)\b|\b(?:nodes|graph|network) with\b|\bclean (?:the |this |my |these |out |up )*(?:network|nodes) (?:of|from)\b|\bsort (?:out )?(?:the |these |my )?nodes (?:by|into)\b", True),
    _page("wires_smooth",
          r"(?:smooth(?:er|ed)?|round(?:ed|er)?|curved|curvy|curvier|bendy|bezier)(?: (?:network|node|connection|looking))? (?:%(wire)s)|(?:%(wire)s)(?: (?:in|on|between|of|for|the|my|all|network|node|nodes|graph|editor|view|to|be|look|more|a bit|back|go))* (?:smooth(?:er|ed)?|round(?:ed|er)?|curved|curvy|curvier|bendy)|(?:toggle|switch|change|set) (?:the )?(?:%(wire)s|wire) (?:style|shape|look) to (?:smooth|round|rounded|curved|curvy)|(?:smooth|round|curve)(?: out)? (?:the |my |all |these |those )*(?:%(wire)s)" % {"wire": _WIRE},
          "wire style shape toggle drawn drawing curves curve view pane wires wiring noodles connection connections lines line links connectors cables smooth smoother round rounded curved curvy bendy network editor node nodes graph between switch change turn make draw use set style instead straight more nicer look type",
          r"\b(?:why|how|what|which|when|where)\b|(?:%(wire)s) (?:are|is|look|were) |\bstraight\b(?! (?:ones|to))|\b(?:to|be) straight\b" % {"wire": _WIRE}, True),
    _page("wires_straight",
          r"(?:%(wire)s) (?:in ?to|to) straight(?: lines?)?|(?:%(wire)s)\b.*\bstraight (?:lines|ones)|(?:straight(?:er|ened)?|angular|direct)(?: (?:network|node|connection|looking))? (?:%(wire)s)|(?:%(wire)s)(?: (?:in|on|between|of|for|the|my|all|network|node|nodes|graph|editor|view|to|be|look|more|a bit|back|go))* (?:straight(?:er)?|angular)|(?:toggle|switch|change|set) (?:the )?(?:%(wire)s|wire) (?:style|shape|look) to (?:straight|square|squared|angular)|(?:square off|square)(?: up)? (?:the |my |all )*(?:%(wire)s)|straighten(?: out)? (?:the |my |all |these |those )*(?:%(wire)s)" % {"wire": _WIRE},
          "wire shape square squared off toggle hate dislike bendy tired ditch drawn drawing curves curve view pane wires wiring noodles connection connections lines line links connectors cables straight straighter straighten angular direct network editor node nodes graph between switch change turn make draw use set style instead curved curvy smooth no more look type",
          r"\b(?:why|how|what|which|when|where)\b|(?:%(wire)s) (?:are|is|look|were) |\b(?:to|be) (?:curved|curvy|smooth)\b" % {"wire": _WIRE}, True),
)

_TEXT = re.compile(r"\b(?:text|font|fonts|letters|lettering|writing|type|words)\b")
_IN_PANEL = re.compile(r"\b(?:(?:can't|cant|cannot|hard to|can barely) read|(?:text|font) (?:size|is (?:huge|tiny))|panel|chat|synapse|ui|interface|your|here|window|you)\b")
_LARGER = re.compile(r"\b(?:bigger|larger|enlarge|increase|bump(?: \w+)? up|bump|zoom in|scale up|too (?:small|tiny|little)|so (?:small|tiny)|tiny|(?:can't|cant|cannot|hard to|can barely|barely) read|squinting|crank|up a (?:notch|bit|tad|step)|easier to read)\b")
_SMALLER = re.compile(r"\b(?:smaller|shrink|decrease|reduce|zoom out|scale down|too (?:big|large|huge)|so (?:big|huge)|huge|giant|normal|default|reset|(?:tone|dial|turn|bring|take)(?: (?:it|them|that|the (?:text|font)))? down|down a (?:notch|bit|tad|step))\b|\bzoom\b.*\bout\b")
_TEXT_WORDS = frozenset((
    "notch step dial tone huge replies reply answers answer messages message easier easy text font fonts letters lettering writing type words ui interface chat size sizes bigger larger enlarge increase bump smaller shrink decrease reduce zoom scale "
    "too small tiny little so big large huge giant normal default reset can't cant cannot hard barely read reading squinting eyes make made turn set way crank bit lot tad touch little more").split())


#: The names of the pages, for a name typed in a hurry: "updats", "commnads".
_NAMES = ("updates notifications notification commands models settings networks library documentation conversation summary "
          "overview diagnostics connections workspace setups").split()
_KNOWN = _AROUND | _TEXT_WORDS | frozenset(w for page in PAGES for w in page.also) | frozenset(_NAMES)


def _spelled(low: str) -> str:
    """A slip in a page's name put right, in a line whose other words are all known."""
    odd = [w for w in _tokens(low) if w not in _KNOWN]
    if len(odd) != 1 or len(odd[0]) < 5 or not odd[0].isalpha():
        return low
    near = [w for w in difflib.get_close_matches(odd[0], _NAMES, 1, 0.8) if w[0] == odd[0][0] and not odd[0].startswith(w) and odd[0][-3:] not in ("ive", "ing", "ted", "der")]
    return re.sub(r"\b%s\b" % odd[0], near[0], low) if near else low


def _tokens(low: str) -> set:
    return set(re.findall(r"[a-z0-9_/.-]*[a-z0-9_/-]+(?:'[a-z]+)?", low))


def _text_size(low: str) -> "str | None":
    """Text of the panel itself, larger or back. A text in the scene is said without the panel."""
    if not _TEXT.search(low) or not _IN_PANEL.search(low) or not _tokens(low) <= _AROUND | _TEXT_WORDS or re.search(r"\b(?:how|why)\b", low):
        return None
    larger, smaller = bool(_LARGER.search(low)), bool(_SMALLER.search(low))
    if larger and smaller:                      # "it's huge, smaller please": the order counts, not the complaint
        larger, smaller = bool(re.search(r"\b(?:bigger|larger|increase|enlarge)\b", low)), bool(re.search(r"\b(?:smaller|shrink|reduce|decrease|normal|default)\b", low))
    return None if larger == smaller else "text_larger" if larger else "text_default"


#: "Ive", "whats", "havent": the apostrophe left out.
_SHORT = re.compile(r"\b(?:(?:i|we|you|they)(ve)|(?:what|where|there|that|how|who)(s)|(?:is|are|was|were|do|does|did|has|have|had|ca|wo|could|would|should)n(t))\b")


def _plain(line: str) -> str:
    low = words.norm(line or "").lower().replace("\u2019", "'")
    low = _SHORT.sub(lambda m: m.group()[:-len(m.group(1) or m.group(2) or m.group(3))] + "'" + (m.group(1) or m.group(2) or m.group(3)), low)
    return " ".join(_WHEN.sub(" meanwhile ", low).split())


def beyond(line: str, known) -> set:
    """The words of the line that are neither in ``known`` nor words around any request."""
    return {w for w in _tokens(_plain(line)) if w not in _AROUND and w not in known and not re.fullmatch(r"[\d./]+|/.*", w)}


#: "The summary is wrong", "i saved this graph over the old one": told, and nothing is asked for.
_TOLD = ("open_updates", "open_commands", "open_model_picker", "open_setup_list", "open_render_workspace", "open_saved_networks", "scene_report",
         "identify_selected", "spatial_read")
_STATEMENT = re.compile(r"\b(?:is|are|was|were|isn't|aren't|wasn't)\b|\w's (?:broken|wrong|gone|too)\b|^\W*(?:i|we)(?:'ve)? \w+")
_REQUEST = re.compile(r"\b(?:show|see|open|where|where's|wheres|what|what's|whats|which|who|how|any|anything|browse|view|find|go|take|bring|pull|check|give|get|let|lets|lemme|can|could|want|wanna|"
                      r"need|like|love|launch|look|pls|please|plz|tell|catch|does|did|do|have|heard|missed|got|prefer)\b|\blist\b(?! (?:is|was|are)\b)|\?|^\W*(?:is|are|was|has)\b")


def _known(word: str, page: Page) -> bool:
    return word in _AROUND or word in page.also or "-" in word and all(w in _AROUND or w in page.also for w in word.strip("-").split("-"))


#: Names that mean the page and nothing in a scene. A line with one of these may hold two words nobody foresaw.
_CLEAR = {action: re.compile(r"\b(?:%s)\b" % says) for action, says in {
    "open_updates": r"(?:my|the|any|all|past|old|new|open|see|show|show me|check|read|of) (?:notifications|notifs|alerts)|(?:notifications?|alerts?|updates?) (?:list|log|page|history|panel|tab)|(?:show|open|check|see|view)(?: me)?(?: up)?(?: the| my| your| all| any)* updates(?=\W*$| (?:list|page|please|pls|from|since)\b)",
    "open_commands": r"(?:list|menu) of (?:commands|features)|commands? (?:list|menu|palette)|(?:your|synapse's) (?:commands|features|abilities)|(?:everything|what|things)(?: else)? you can do(?=\W*$|,| for)",
    "run_doctor": r"synapse(?:'s)? (?:install|installation|health|isn't working|is broken|setup)|(?:health ?check|diagnostics?|check-?up) (?:on|of|for) (?:synapse|yourself)|(?:diagnose|check) (?:synapse|yourself)",
    "open_model_picker": r"ai models?|llms?|language models?|which ai|model (?:picker|list|settings)",
    "open_connect_models": r"api[- ]keys?|ai (?:provider|service|account)s?",
    "open_setup_list": r"(?:ready[- ]?made|premade|pre-?built|starter|available) (?:scene )?setups|setups? (?:list|library|options)|list of (?:scene )?setups|scene templates",
    "open_render_workspace": r"render(?:ing)? (?:workspace|page|tab|screen)",
    "open_saved_networks": r"saved (?:networks?|node networks|setups|graphs|nodes|recipes)|(?:networks?|graphs?|setups|recipes) (?:that )?(?:i|we)(?:'ve| have)? (?:saved|stored|stashed)|(?:network|my) library|library of (?:my |saved )?networks",
    "open_help": r"(?:synapse|user) (?:help|manual|docs|documentation|guide|tutorials?)|(?:manual|docs|documentation|guide|help|tutorials?|instructions) (?:for|on|about) (?:synapse|this panel|using)|how to (?:use|work) (?:synapse|this panel)|about synapse|help (?:pages?|section|docs)",
    "new_conversation": r"(?:new|fresh|empty|blank|clean) (?:chat|conversation|convo)",
    "restore_session": r"(?:last|previous|old|earlier|lost) (?:chat|conversation|convo)",
    "scene_report": r"(?:scene|file|hip|project) (?:report|summary|overview|breakdown|rundown)|(?:report|summary|overview|breakdown|rundown) (?:of|on|for) (?:the|this|my|our) (?:whole |entire )?(?:scene|file|hip|project)|(?:summari[sz]e|break down) (?:the|this|my) (?:whole )?(?:scene|file|hip|project)",
    "identify_selected": r"what(?:'s| is| am| have)? (?:i|i'm|i've) (?:selecting|selected|got selected)",
}.items()}
#: Work on the scene, or words that make the page's name part of something else.
_WORKS = re.compile(
    r"\b(?:add|adds|build|builds|make|makes|making|create|creates|write|writes|draw|put|puts|set|sets|setting|change|changes|swap|replace|remove|delete|move|copy|rename|assign|apply|bake|cache|cook|cooks|"
    r"simulate|import|export|convert|connect|wire|drive|animate|scale|rotate|scatter|instance|light|shade|render|fire|fires|trigger|triggers|send|sends|when|whenever|every|each|after|until|unless|once|not|don't|dont|"
    r"never|no|why|without|instead|except|stop|mute|clear|hide|turn|disable|enable|off|node|nodes|sop|lop|top|dop|vop|chop|hda|asset|parm|parms|parameter|attribute|attrib|wrangle|vex|python|script|expression|geo|geometry|"
    r"shelf|runs|camera|material|texture|shader|sim|solver|frame|frames|point|points|prim|prims|usd|stage|obj|file|files|shot|sticky|note|title|sign|with|that)\b")


def _clearly(page: Page, low: str) -> bool:
    clear = _CLEAR.get(page.action)
    if clear is None or not clear.search(low) or page.not_so is not None and page.not_so.search(low):
        return False
    rest = clear.sub(" ", low)
    odd = [w for w in _tokens(rest) if not _known(w, page)]
    return len(odd) <= 2 and len(low.split()) <= 14 and not _WORKS.search(rest) and bool(_REQUEST.search(low) or len(low.split()) <= 4)


def fits(page: Page, low: str) -> bool:
    if _clearly(page, low):
        return True
    if not page.named.search(low) or page.not_so is not None and page.not_so.search(low):
        return False
    if not all(_known(word, page) for word in _tokens(page.named.sub(" ", low))):
        return False
    if page.action in _TOLD and _STATEMENT.search(low) and not _REQUEST.search(low):
        return False
    return not page.order or bool(_POLITE.search(low) or not re.search(r"\b(?:is|are|was|were|looks?|has|have)\b", low) or
                                  re.search(r"(?:^|[,.;! ]) *(?:please |can you |just )?(?:fix|%s) \w+" % _LAY, low))


#: The path's reading takes any object's name, so there the line has to begin by asking for a look.
_MEASURES = re.compile(
    r"\W*(?:(?:hey|hi|ok|okay|so|and|now|please|pls|plz|just|quick|quickly|synapse|(?:can|could|would|will) you|(?:can|could) (?:i|we)|i (?:want|need|would like) to|i'd like to|let's|let me|me|a|the|my)[ ,]+)*"
    r"(?:how (?:close|near|far)|check|show|see|view|measure|draw|trace|plot|display|analy[sz]e|review|inspect|run|do (?:a )?spatial|give me (?:the |a )?(?:spatial|cam\w*|distances?|clearance)|"
    r"tell me how|what(?:'s| is) the (?:gap|distance|clearance|space)|where (?:does|is)|(?:does|is|will|do|did) (?:the |my |our )?cam\w*|spatial (?:read|check|view|report)|cam\w* (?:clearance|path|distances?))\b")

_BY_ACTION = {page.action: page for page in PAGES}


def read(line: str) -> "str | None":
    """The action of the one page this line asks for, or None: then it is about the work."""
    if not line or len(line) > 160 or "\n" in line.strip():
        return None
    low = _plain(line)
    if not low or re.search(r"[\"`{};=<>*/\\]", low):
        return None
    fit = [page.action for page in PAGES if fits(page, low)]
    if not fit and _spelled(low) != low:
        low = _spelled(low)
        fit = [page.action for page in PAGES if fits(page, low)]
    return fit[0] if len(fit) == 1 else _text_size(low) if not fit else None


def only(action: str, line: str) -> bool:
    """Whether a page that some looser reading found is all that the line is about."""
    page = _BY_ACTION.get(action)
    if action == "spatial_read" and any(_MEASURES.match(part) for part in re.split(r"[.!?:;] *", _plain(line)) if part):
        return True
    if page is not None and page.not_so is not None and page.not_so.search(_plain(line)):
        return False
    return page is None or not (_tokens(_plain(line)) - _AROUND - page.also - _tokens(" ".join(page.named.findall(_plain(line)) or [""])))
