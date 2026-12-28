"""The words a prompt gets back: the question on screen, and how to answer it. No Qt, no hou."""
from __future__ import annotations

from synapse.panel.recipe_action import FIELDS, SUMMARIES
from synapse.prompts.actions import ACTIONS
from synapse.prompts.conversation import Question

SIGNED = "SYNAPSE · no model request"
YES_NO = "Type yes or no."
CHANGES = "Type yes or no, or change a value, such as \u201c%s\u201d."
_EXAMPLE = {"camera": "35mm", "karma_settings": "1280x720", "material": "roughness 0.4", "light_rig": "no rim",
            "scatter_copies": "50 copies", "sop_import": "put it at /world/rock", "render": "frames 1-10"}
SAVE_NAME = ("What should the file be called? Type a name, or a whole path to pick the folder. "
             "Without a path it goes beside the scene that is open. You see the whole path before anything is written.")
_SENTENCES = {
    "clear_updates": "Clear every finished update from the list? They can't be brought back.",
    "sight_on": "Turn the picture check on with this Python? SYNAPSE starts it once now to test it.\n%(python)s",
    "cache_add": ("There is no File Cache node in this scene yet. Add one right after %(node)s?\n"
                  "Nothing is simulated or written by this. You start that yourself, by saying \u201ccache the sim\u201d again."),
    "cache_stop": "Stop caching %(node)s? Frames already written stay on disk.",
}


def shown(value) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, (tuple, list)):
        return ("%dx%d" % tuple(value) if len(value) == 2 else ", ".join("%g" % v for v in value))
    return "%g" % value if isinstance(value, float) else str(value)


def label(action: str, slot: str) -> str:
    field = FIELDS.get(action, {}).get(slot)
    return field[0].split(",")[0] if field else slot.replace("_", " ").capitalize()


def _choose(q: Question) -> str:
    ask = {"node": "Which node?", "model": "Which model?", "job": "Which render?",
           "saved": "Which saved network?"}.get(
        q.asks, "%s: which one?" % label(q.action, q.asks))
    if q.action == "network_save" and not q.options:
        return "What should it be called?"
    if not q.options:
        return ask + " Type its name or path."
    return "\n".join([ask, *("%d. %s" % (i, o) for i, o in enumerate(q.options, 1)), "", "Type its number or name."])


def question(q: Question, plan: str = "") -> str:
    """``plan`` is what the thing itself says it would do, when it can say."""
    title = ACTIONS[q.action].title
    lines = ["**%s**" % title]
    told = [] if plan and not q.asks else [
            "%s: %s" % (label(q.action, slot), shown(q.values[slot]))
            for slot in ACTIONS[q.action].slots if slot in q.values and slot not in ("request_id", "digest", "on", "nodes")]
    if q.action == "scene_save" and q.asks:
        lines.append(SAVE_NAME)
    elif q.asks:
        lines += [*told, _choose(q)]
    elif plan:
        lines.append(plan)
    elif q.action in _SENTENCES:
        lines.append(_SENTENCES[q.action] % q.values)
    else:
        lines += [SUMMARIES.get(q.action, ""), *told, "Build this?" if ACTIONS[q.action].recipe else "Do this?"]
    if q.left:
        lines.append("Not used: %s." % ", ".join("\u201c%s\u201d" % w for w in q.left))
    if not q.asks:
        lines.append(CHANGES % _EXAMPLE[q.action] if q.action in _EXAMPLE else YES_NO)
    return "\n\n".join("\n".join(part.rstrip() for part in line.splitlines()) for line in lines if line)


NOT_SETTLED = ("Left open: whether that decision replaces an earlier one. Both stay saved, and SYNAPSE gives neither to the model. "
               "Say the new one again, and SYNAPSE asks again.")


NO_SETTING = ("Left open: which setting \u201c%s\u201d means. It is saved as a note, and nothing is guarded. "
              "Say it again with the setting's name, or in the same words to be asked again.")


def set_aside(q: Question) -> str:
    if q.action == "decision_setting":
        return NO_SETTING % " ".join(q.values["decision"].split())
    if q.action == "decision_replaces":
        return NOT_SETTLED
    known = ACTIONS.get(q.action)       # said while a task ends, where an error would lose the rest of the ending
    return "Set aside: %s. Nothing was changed. Ask again if you still want it." % (
        "the change that goes against a saved decision" if q.action == "held_edit" else known.title if known else "the last question")


def local_only(on: bool) -> str:
    return ("Turn Local only off? SYNAPSE then asks before it sends project content to another service, "
            "unless Project rules already allow that model." if not on else "Turn Local only on?")
