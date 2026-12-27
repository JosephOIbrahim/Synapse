"""The one question that may wait, and what each new line does to it. No Qt, no hou.

``Conversation.take`` says what to do next with a typed line. It runs nothing.

- One question waits at most. A yes belongs to exactly the values it showed,
  is used once, and cannot be left over for a later line.
- A line that only looks at something is answered, and the same question stays.
- Any other request, or a line for the model, drops the question and says so.
"""
from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field, replace
from typing import Any, Mapping

from synapse.scene_recipes.values import COLORS

from . import one_light, opinion, reader, reply
from .actions import ACTIONS, CONSENT, LOOK
from .world import World

RUN, SHOW, SAY, MODEL = "run", "show", "say", "model"
NOTHING_WAITS = "Nothing is waiting for an answer. Say what you would like."
DROPPED = "Dropped. Nothing was changed."
NOT_A_YES = "That wasn't a plain yes, so nothing was changed. To go ahead, ask again and answer yes."
NO_SHADE = ("This setup has no value for %s, so nothing was built yet. It takes %s, or three numbers from 0 to 1, such as 0, 0.5, 0.5. "
            "Type one of those with the rest of your change, yes for what is shown above, or no.")
_IDS = itertools.count(1)


@dataclass(frozen=True)
class Question:
    action: str
    values: Mapping[str, Any]
    asks: str | None = None                    # None: yes or no
    options: tuple[str, ...] = ()
    left: tuple[str, ...] = ()                 # words SYNAPSE did not use
    line: str = ""                             # what the artist typed first
    id: int = field(default_factory=lambda: next(_IDS))

    @property
    def consent(self) -> bool:
        return ACTIONS[self.action].risk_of(self.values) == CONSENT


@dataclass(frozen=True)
class Step:
    """``run``: do ``action`` with ``values``. ``show``: put ``question`` on screen.
    ``say``: words only. ``model``: the ordinary turn. ``dropped`` is a question this ended."""
    kind: str
    action: str | None = None
    values: Mapping[str, Any] = field(default_factory=dict)
    question: Question | None = None
    text: str = ""
    dropped: Question | None = None
    confirmed: Question | None = None          # the question a typed yes answered


class Conversation:
    def __init__(self):
        self.waiting: Question | None = None

    def ask(self, question: Question) -> Step:
        old, self.waiting = self.waiting, question
        return Step(SHOW, question=question, dropped=old if old and old.id != question.id else None)

    def drop(self) -> Question | None:
        old, self.waiting = self.waiting, None
        return old

    def confirm(self, question_id: int) -> Step:
        """The button's yes, for the question that is on screen now."""
        if self.waiting is None or self.waiting.id != question_id or self.waiting.asks:
            return Step(SAY, text=NOTHING_WAITS)
        done = self.drop()
        return Step(RUN, done.action, dict(done.values), confirmed=done)

    def take(self, line: str, world: World, *, model_asked: bool = False) -> Step:
        """``model_asked``: the model's last reply ended in a question, so a bare
        yes is for the model. It never reaches a question of SYNAPSE's own."""
        waiting = self.waiting
        if waiting is not None:
            said = reply.read(line, waiting, world)
            if said.kind == reply.CONFIRM:
                return self.confirm(waiting.id)
            if said.kind == reply.CANCEL:
                return Step(SAY, text=NOT_A_YES if said.why == reply.UNCLEAR else DROPPED, dropped=self.drop())
            if said.kind == reply.NO_VALUE:
                return Step(SAY, text=NO_SHADE % (said.why, ", ".join(sorted(set(COLORS) - {"grey"}))), question=waiting)
            if said.kind in (reply.AMEND, reply.ANSWER):
                return self._changed(waiting, said, opinion.asks(line))     # "should it be grey?" is shown, not built
        elif bare_answer(line) and not model_asked:
            return Step(SAY, text=NOTHING_WAITS)
        got = reader.read(line, world)
        if got.route == reader.PASS or model_asked and (got.action == "one_light" and one_light.says_only_what(line) or got.values.get("vague")):
            return Step(MODEL, dropped=self.drop())
        if got.route == reader.ACT and ACTIONS[got.action].risk == LOOK:
            return Step(RUN, got.action, dict(got.values), question=waiting)
        if reader.waits(got):
            return self.ask(Question(got.action, dict(got.values), got.asks, got.options, got.left, line))
        return Step(RUN, got.action, dict(got.values), dropped=self.drop())

    def _changed(self, waiting: Question, said, only_asked: bool = False) -> Step:
        """New values always make a new question, or run the change they completed."""
        values = {**waiting.values, **said.values}
        values.pop("after", None)
        if waiting.action == "light_exposure":
            new = replace(waiting, values=values, asks=None if values["about"] else "about", id=next(_IDS),
                          options=() if values["about"] else tuple(x[0] for x in values["lights"] if x[3] is not None and x[0] in (values.get("few") or (x[0],))))
            if new.asks or new.consent or only_asked:
                return self.ask(new)
            self.waiting = None
            return Step(RUN, new.action, values, confirmed=new)
        if said.options:
            asks = waiting.asks or next((s for s in ACTIONS[waiting.action].slots
                                         if s in ("subject", "look_at", "camera", "target", "object", "source", "node")), None)
            return self.ask(replace(waiting, values=values, asks=asks, options=said.options, id=next(_IDS)))
        missing = next((s for s in ACTIONS[waiting.action].required if values.get(s) is None), None)
        if waiting.asks and waiting.asks not in said.values:
            missing = missing or waiting.asks
        new = replace(waiting, values=values, asks=missing, options=() if missing != waiting.asks else waiting.options,
                      id=next(_IDS))
        if missing or new.consent or said.stepped or only_asked:
            return self.ask(new)
        # "yeah but wider, 24" and "the lamp" both say go: one change, one undo step.
        self.waiting = None
        return Step(RUN, new.action, values, confirmed=new)


_BARE = re.compile(r"^\W*(?:yes|yeah|yep|yup|no|nope|nah|ok|okay|sure|go|go ahead|do it|build it|confirm|proceed|start|"
                   r"yes please|no thanks|y|n)\W*$", re.I)


def bare_answer(line: str) -> bool:
    return bool(_BARE.match(line or ""))
