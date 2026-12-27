"""Panel buttons and menus, by name. Matched on the whole line, so "help" opens
Help and "help me light this" does not.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping

from . import words
from .kinds import CHANGE, CONSENT, LOOK, TIGHTEN


@dataclass(frozen=True)
class Command:
    id: str
    title: str
    risk: str
    says: str                      # the whole request, without the polite words
    values: Mapping[str, Any] | None = None


_OPEN = r"(?:(?:open|show|show me|bring up|pull up|go to|launch|see|view|get|take me to|give me) )"
_WINDOW = r"(?: (?:window|panel|page|dialog|list|form|screen|settings))?"


def _window(name: str) -> str:
    return r"%s(?:the |my )?(?:%s)%s" % (_OPEN, name, _WINDOW)


_ON = r"(?:turn|switch) on (?:%s)|(?:turn|switch) (?:%s) on|enable (?:%s)"
_OFF = r"(?:turn|switch) off (?:%s)|(?:turn|switch) (?:%s) off|disable (?:%s)"


def _switch(name, to):
    return (_ON if to else _OFF) % (name, name, name)


_NET = r"(?:(?:this|the|my|these|those|all the|all|selected|current) )*(?:network|nodes|graph|selection|selected|layout|it|this|node graph|tree)"
_LAY = r"(?:lay out|layout|tidy(?: up)?|clean up|organi[sz]e|arrange|straighten(?: out| up)?|neaten(?: up)?|flow)"
#: "Straighten it" and "arrange this" can mean a pole or a row of chairs. "Tidy this" can't.
_LAY_NET = (r"(?:(?!(?:clean up|arrange|straighten(?: out| up)?|neaten(?: up)?) (?:it|this|the selection|selection|(?:the )?selected)\b(?! (?:network|nodes|graph|layout)))"
            + _LAY + " " + _NET + ")")

_WIRES = r"(?:(?:the|my|all|these|those|this|network|node|flow) )*(?:wires?|wiring)"
_WIRED = r"(?: (?:between|in|for|on) (?:(?:the|my|all|these|those|this|selected) )*(?:nodes|network|graph|flow))?"


def _wires(style: str) -> str:
    """Asks for one wire style: "smooth wires", "make the wires smooth", "turn on smooth wires"."""
    named = r"(?:the |my )?(?:%s) (?:wires?|wiring)(?: style)?" % style
    return (r"(?:(?:(?:use|draw|set|give me|show|switch to|change to|make) )?%s|(?:make|draw|turn|set|switch|change) %s (?:to )?(?:%s)|%s)%s"
            % (named, _WIRES, style, _switch(named, True), _WIRED))


_SMOOTH, _STRAIGHT = r"smooth(?:er|ed)?|round(?:ed)?|curved|curvy", r"straight"

COMMANDS: tuple[Command, ...] = (
    Command("network_progress", "Network progress", LOOK,
            r"how(?:'s| is|s) (?:the |my |this )?(?:network|node network|node graph|node tree|graph)"
            r"(?: (?:coming(?: along| on| together)?|going|doing|looking|progressing|shaping up))(?: so far)?|"
            r"how far (?:along )?is (?:the |my |this )?(?:network|node graph)|"
            r"(?:(?:show me |what's |what is )?(?:the )?)?(?:network progress|progress (?:on|of) (?:the |my |this )?(?:network|node graph))"),
    Command("open_commands", "Commands", LOOK, _window("commands|command(?: palette| list| menu| window| page)")),
    Command("run_doctor", "Doctor", LOOK, _window("doctor") + r"|(?:run |start )?(?:the )?doctor|"
            r"(?:check|verify|diagnose) (?:the |my |this )?(?:synapse )?(?:install|installation|setup of synapse)"),
    Command("open_model_picker", "Model list", LOOK, _window("models|model(?: picker| menu| list| page| window)") +
            r"|(?:change|switch|pick|choose|swap)(?: to)?(?: the| my| a| another| a different)? (?:model|ai engine)"),
    Command("open_connect_models", "Connect models", LOOK, _window("connect models|model connections?|connections? (?:page|window|settings|panel|list)") +
            r"|(?:open|go to|take me to|bring up) (?:the |my )?connections" +
            r"|connect (?:a |another |my )?models?|(?:add|change|update|remove|replace) (?:my |the |an |a )?api keys?"),
    Command("see_connection_details", "Connection details", LOOK, _window("connection details") +
            r"|where (?:does|is) (?:my|this|the) (?:work|data|scene|project|prompt|content|stuff) (?:go|going|sent|being sent)(?: to)?"),
    Command("open_setup_list", "Setup list", LOOK, _window("(?:solaris |build(?:able)? |scene )?(?:setups|setup (?:list|page|menu|window))") +
            r"|what (?:setups )?can you build"),
    Command("open_hda_form", "Build HDA form", LOOK, _window("(?:build )?hda(?: build)?") + r"|build hda"),
    Command("open_selected_network", "Selected network", LOOK, _window("selected network|selection inspector")),
    Command("open_worldlabs", "World Labs", LOOK, _window("world ?labs") + r"|world ?labs"),
    Command("open_lookdev_suggestion", "Lookdev suggestion", LOOK, _window("(?:saved )?lookdev suggestions?") +
            r"|(?:suggest|any|a) (?:a )?lookdev(?: suggestions?)?"),
    Command("open_help", "Help", LOOK, _window("help|manual|documentation|docs") + r"|help"),
    Command("text_larger", "Larger text", LOOK, r"make (?:the |your )?(?:text|font|panel) (?:bigger|larger)(?: text| font)?|(?:use )?(?:a )?(?:bigger|larger) (?:text|font)|"
            r"(?:increase|bump) (?:the )?(?:text|font)(?: size)?"),
    Command("text_default", "Default text", LOOK, r"(?:make (?:the |your )?(?:text|font) (?:smaller|normal)|(?:default|normal|smaller) (?:text|font)(?: size)?|"
            r"reset (?:the )?(?:text|font)(?: size)?)"),
    Command("new_conversation", "New conversation", LOOK,
            r"(?:(?:start|open|begin|create|make|give me|i want|let's start|let's have) )?(?:a |an |the )?(?:brand )?(?:new|fresh|empty|blank) (?:conversation|convo|chat(?: thread| session)?)|"
            r"(?:clear|reset|restart|wipe|forget) (?:the |this |our |my )?(?:whole |entire )?(?:conversation|convo|chat)(?: history)?"),
    Command("copy_conversation", "Copy conversation", LOOK, r"copy (?:this|the|our|my) (?:conversation|chat|whole chat)(?: to (?:the |my )?clipboard)?"),
    Command("clear_bubbles", "Clear bubbles", LOOK, r"(?:clear|hide|close) (?:the |all the |those )?bubbles"),
    Command("mark_updates_read", "Mark updates read", LOOK, r"mark (?:all |the |my )*(?:updates|notifications)(?: as)? read"),
    Command("alerts_quiet", "Quiet updates", LOOK, r"(?:mute|silence|quiet) (?:the |my |all )?(?:updates|notifications|alerts)|" + _switch("quiet mode|quiet updates", True)),
    Command("alerts_normal", "Updates with alerts", LOOK, r"unmute (?:the |my |all )?(?:updates|notifications|alerts)|" + _switch("quiet mode|quiet updates", False)),
    Command("watch_selected", "Watch the selected work", LOOK, r"(?:watch|monitor|track|keep an eye on) (?:the |this |my )?(?:selected|selection)(?: (?:nodes?|render|cache|cook|work|job))?|"
            r"(?:watch|monitor) this (?:render|cache|cook|node|job)"),
    Command("stop_watching", "Stop watching", TIGHTEN, r"(?:stop|quit) (?:watching|monitoring)(?: (?:the |this |my )?(?:selected|selection|render|cache|cook|work|node|job|everything|it))?"),
    Command("clear_updates", "Clear finished updates", CONSENT, r"(?:clear|remove|delete) (?:all |the |my )*finished (?:updates|notifications)|"
            r"clear (?:all |the |my )*(?:updates|notifications)"),
    Command("revoke_models", "Revoke model permissions", TIGHTEN, r"(?:revoke|end|cancel|remove|withdraw|take back) (?:all |the |my )*(?:session )?(?:model )?permissions"),
    Command("organize_on", "Organize after each build", CHANGE, _switch(r"organi[sz](?:e|ing)(?: after)?(?: each| every)? builds?", True) +
            r"|(?:always )?organi[sz]e after (?:each|every) build"),
    Command("organize_off", "Do not organize after each build", CHANGE, _switch(r"organi[sz](?:e|ing)(?: after)?(?: each| every)? builds?", False) +
            r"|(?:stop organi[sz]ing|don't organi[sz]e) after (?:each|every) build"),
    Command("flow_across", "Lay out across", CHANGE, _LAY_NET + r" (?:across|left to right|horizontally|sideways)"),
    Command("flow_down", "Lay out down", CHANGE, _LAY_NET + r" (?:down|downwards?|top to bottom|vertically)"),
    Command("flow_compact", "Compact layout", CHANGE, _LAY_NET + r" (?:compact(?:ly)?|tight(?:ly)?)|compact (?:layout|" + _NET + ")"),
    Command("flow", "Lay out the network", CHANGE, _LAY_NET),
    Command("wires_smooth", "Smooth wires", CHANGE, _wires(_SMOOTH) + r"|(?:smooth(?: out)?|round|curve) " + _WIRES + _WIRED),
    Command("wires_straight", "Straight wires", CHANGE, _wires(_STRAIGHT) + r"|straighten(?: out)? " + _WIRES + _WIRED +
            "|" + _switch(r"(?:the |my )?(?:%s) (?:wires?|wiring)" % _SMOOTH, False)),
    Command("connect_bridge", "Connect", CHANGE, r"(?:connect|start) (?:the )?(?:synapse|bridge|server|synapse server)(?: to houdini)?"),
)
#: Read while a task runs. A stop has to be the whole line.
STOP = re.compile(r"(?:please )?(?:stop|halt|abort|cancel|stop it|stop that|stop now|stop please|cancel it|cancel that|abort it|"
                  r"cancel (?:the |this )?task|stop (?:the |this )?task)(?: please| pls| now)?")
HALT = re.compile(r"(?:emergency (?:halt|stop)|halt everything|stop everything|kill everything)(?: now)?")
CANCEL_COOK = re.compile(r"(?:please )?(?:cancel|stop|abort|kill) (?:the |this )?(?:cook|cooking)")

_BEFORE = re.compile(r"^(?:(?:hey|hi|ok|okay|so|and|now|synapse|please|pls|can you|could you|would you|can we|can i|could i|let's|lets|just|"
                     r"i want to|i'd like to|i need to|quickly|go ahead and)[ ,]+)+")
_AFTER = re.compile(r"(?:[ ,]+(?:please|pls|plz|for me|now|thanks|thank you|thx|again))+$")

#: Shapes of a key. A line that holds one is never sent and never kept.
_SECRET = re.compile(r"\b(?:sk-[\w-]{16,}|AIza[\w-]{30,}|gsk_\w{20,}|hf_\w{20,}|xai-[\w-]{20,}|ghp_\w{20,}|github_pat_\w{20,}|AKIA[A-Z0-9]{12,})")
SECRET_SAYS = ("That looks like a key or password, so it was not sent or saved. "
               "Keys go in Connect models. Remove it from the prompt.")


def plain(line: str) -> str:
    """The line without the polite words around it."""
    low = words.norm(line).lower().strip(" .!?")
    return _AFTER.sub("", _BEFORE.sub("", low)).strip(" ,.!?")


def match(line: str) -> Command | None:
    low = plain(line)
    if not low or len(low) > 90:
        return None
    return next((c for c in COMMANDS if re.fullmatch(c.says, low)), None)


def is_stop(line: str) -> bool:
    return bool(STOP.fullmatch(words.norm(line).lower().strip(" .!")))


def is_halt(line: str) -> bool:
    return bool(HALT.fullmatch(plain(line)))


def is_cancel_cook(line: str) -> bool:
    return bool(CANCEL_COOK.fullmatch(plain(line)))


def holds_secret(line: str) -> bool:
    return bool(_SECRET.search(line or ""))
