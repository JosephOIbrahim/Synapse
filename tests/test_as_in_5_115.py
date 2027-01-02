"""What the chat model gets about saved decisions is what the published 5.115.0 gave it, apart from the differences named here.

Every line goes through the real panel, with real saved decisions. Compared are: whether the line goes to the model, what goes
along with it, what SYNAPSE says and asks, what is saved, what synapse_recall answers, and whether the model may set a decided
exposure. ``decided_lines/outcomes_5.115.0.json`` holds what 5.115.0 did with the same lines. To record it again, run this file
against that version's checkout with SYNAPSE_RECORD_OUTCOMES set to a path. A difference that has no name below is a fault.
"""
import json
import os
import re
import time
from pathlib import Path

import pytest

pytest.importorskip("PySide6")
from synapse.panel import claude_worker, decision_action, exposure_hold, prompt_drive      # noqa: E402
from test_decision_hold import KEY, _use                                                    # noqa: E402
from test_decisions_said import EXPOSURE, INTENSITY, Node, standing, studio                 # noqa: E402,F401
from test_prompt_panel import panel                                                         # noqa: E402,F401
from test_task_history import provider, results                                             # noqa: E402

HERE = Path(__file__).parent / "decided_lines"
RECORD = os.environ.get("SYNAPSE_RECORD_OUTCOMES")
LINES = json.loads((HERE / "asked_and_ordered.json").read_text(encoding="utf-8"))
DECIDED = json.loads((HERE / "lines.json").read_text(encoding="utf-8"))
# All 2,668 take several minutes, so a run takes every tenth unless it is told otherwise.
SOME = DECIDED if RECORD or os.environ.get("SYNAPSE_ALL_DECIDED_LINES") else DECIDED[::10]
THREE = ("the key stays at exposure 5.5", "we agreed to use ACEScg for the whole show", "the camera lens is locked at 35mm")
FILL = "/stage/fill"

A = THREE[0]
CLOSE_UP = "for the close-up the key exposure is locked at 2"
SEQUENCES = {
    "one": [A],
    "three": [A, THREE[2], THREE[1]],
    "with a reason": [A + " because the client signed it off"],
    "said again": [A, A],
    "a sure replacement": [A, "the key stays at exposure 4"],
    "taken back": [A, "forget the decision about the key"],
    "another light later": [A, "the fill stays at exposure 2"],
    "which setting, open": ["the key stays at 5.5"],
    "open question": [A, CLOSE_UP],
    "answered yes": [A, CLOSE_UP, "yes"],
    "answered no": [A, CLOSE_UP, "no"],
    "later words about the key": [A, "the key was too hot, we agreed on something softer"],
    "later words about all lights": [A, "all lights stay below 3"],
    "the model's own": [("The key stays at exposure 5.5", 5.5)],
    "the artist's, then the model's": [A, ("The key exposure is 2", 2.0)],
    "the model's, then the artist's": [("The key exposure is 2", 2.0), A],
}
THEN = ("what was the approved key exposure?", "what did we decide about the key?", "can you remind me what we agreed for the key?",
        "why is the key at 5.5?", "set the key back to the approved level", "put the key exposure back to the approved value",
        "set the key exposure to 3", "set the fill back to the approved level", "make the key warmer")

@pytest.fixture(autouse=True)
def without_the_answer_of_its_own(monkeypatch):
    """"Set the key back to the approved level" is answered without a model now (panel/restore.py, test_restore_approved.py).
    What a model gets for such a line, when it is asked, is still compared here."""
    if not RECORD:
        from synapse.panel import restore
        monkeypatch.setattr(restore, "take", lambda panel, line: None)


@pytest.fixture(autouse=True)
def without_the_setting_beside_it(monkeypatch):
    """A lookup names the setting that a decision is about now (test_decision_about.py). All the rest of it is compared here."""
    if not RECORD:
        from synapse.session.tracker import SynapseBridge
        monkeypatch.setattr(SynapseBridge, "_about", lambda self, rows: {})


# -- the named differences ------------------------------------------------------------------------

REPLACES = "\"Does this replace ...?\" is asked, so both decisions stand, and a model that gets them is told that it isn't settled"
SETTING = "\"Which setting ...?\" is asked, so the newer decision guards nothing yet"
TYPED = "a decided exposure is set again only when the artist typed the decision and nothing puts it in doubt"
NEW_CHAT = "\"revert\" in a new conversation doesn't take back a decision that was saved in the one before"
NAMED = {       # a sequence: why it differs, and in what
    "open question": (REPLACES, {"handed", "own", "asks", "saved", "recall", "key 5.5", "key 2"}),
    "answered yes": (REPLACES, {"recall"}),
    "answered no": (REPLACES, {"handed", "own", "saved", "recall"}),
    "later words about the key": (REPLACES, {"handed", "own", "asks", "recall", "key 5.5"}),
    "the artist's, then the model's": (REPLACES, {"handed", "own", "asks", "recall", "key 5.5"}),
    "the model's, then the artist's": (REPLACES, {"handed", "own", "asks", "recall", "key 5.5"}),
    "later words about all lights": (SETTING, {"handed", "own", "asks", "saved", "recall", "key 5.5"}),
    "the model's own": (TYPED, {"key 5.5"}),
}
IN_A_NEW_CHAT = {"what did we approve for the key? revert to it", "what did we approve for the key? lets revert",
                 "what did we approve for the key? revert", "put it back, what did we agree for the key?"}


# -- one line, and everything that comes of it --------------------------------------------------------

@pytest.fixture(autouse=True)
def clock(monkeypatch):
    """A second later at each look, so that no two records carry the same time and their order is no accident."""
    monkeypatch.delenv("SYNAPSE_MEMORY_BACKEND", raising=False)
    real, at = time.gmtime, [time.time() - 900]

    def gmtime(secs=None):
        if secs is None:
            at[0] += 1
            secs = at[0]
        return real(secs)
    monkeypatch.setattr(time, "gmtime", gmtime)


@pytest.fixture(autouse=True)
def let_go(request):
    """No event loop runs here, so a closed panel would stay in memory: about 5 MB for each of hundreds."""
    kept = []
    request.getfixturevalue("clock")
    yield kept
    if not kept:                # without Qt every line is skipped, and another file's stand-in for it may still be there
        return
    from PySide6.QtCore import QCoreApplication, QEvent
    for gone in kept:
        QCoreApplication.sendPostedEvents(gone, QEvent.Type.DeferredDelete)


def _plain(studio, thing):      # noqa: F811
    text = json.dumps(thing, ensure_ascii=False, default=str, sort_keys=True)
    text = re.sub(r"\d{4}-\d\d-\d\d(T[\d:.+Z]*)?", "DATE", text)
    for folder in (json.dumps(str(studio.folder), ensure_ascii=False)[1:-1], str(studio.folder).replace("\\", "/")):
        text = re.sub(re.escape(folder) + r"[^\"`]*", "FOLDER", text)
    text = re.sub(r" Decided in `[^`]*`\.", "", text)      # the scene's name, which another file's stand-in for Houdini may give
    return re.sub(r'"(id|record_id|memory_id)": "[^"]*"', '"id": "ID"', text)


def _may_set(line, node, value):
    """The model tries that exposure for this line: what became of it."""
    ran = []
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(claude_worker, "try_mcp_tool_call", lambda name, given: ran.append(given) or {"ok": True})
        mp.setattr(claude_worker, "unpack_tool_result", lambda r: (r, False))
        script = iter([("tool_use", [_use("a", "houdini_set_parm", {"node": node, "parm": "exposure", "value": value})]),
                       ("end_turn", [{"type": "text", "text": "Done."}])])
        worker = claude_worker.ClaudeWorker([{"role": "user", "content": line}], tools=[], provider=provider(lambda _: next(script)))
        worker._order_typed, worker._asks_before_undoing = line, True
        exposure_hold.bind(worker, line)
        worker.run()
    return "set" if ran else results(worker._messages)[0]["content"]


def _outcome(studio, line, tries=()):      # noqa: F811
    before = len(studio.said)
    studio._send(line)
    said = studio.said[before:]
    to_model = [s for s in said if "chat worker is unavailable" in str(s)]         # this panel has no worker, and says so
    waiting = prompt_drive.talk(studio).waiting
    out = {"model": bool(to_model), "handed": _plain(studio, decision_action.context(studio)),
           "own": _plain(studio, [s for s in said if s not in to_model]), "asks": waiting.action if waiting else "",
           "saved": _plain(studio, [[d["decision"], d["guards"]] for d in standing(studio)])}
    if tries:
        out["recall"] = _plain(studio, studio.bridge.handle_memory_recall({"query": line})).replace(json.dumps(line, ensure_ascii=False), '"LINE"')
        for node, value in tries:
            out["%s %g" % (node.rsplit("/", 1)[1], value)] = _plain(studio, _may_set(line, node, value))
    return out


class _Published:
    """5.115.0's outcomes. Texts that come up again are kept once."""

    def __init__(self):
        self.now = {}
        if not RECORD:
            stored = json.loads((HERE / "outcomes_5.115.0.json").read_text(encoding="utf-8"))
            self.texts, self.rows = stored["texts"], stored["rows"]

    def get(self, key):
        return {field: self.texts[at] for field, at in self.rows[key].items()}

    def differs(self, key, got):
        if RECORD:
            self.now[key] = got
            pytest.skip("recorded")
        old = self.get(key)
        assert old.keys() == got.keys()
        return {field for field in got if got[field] != old[field]}

    def write(self):
        texts = []
        for row in self.now.values():
            texts += [t for t in row.values() if t not in texts]
        rows = {key: {field: texts.index(text) for field, text in row.items()} for key, row in self.now.items()}
        Path(RECORD).write_text(json.dumps({"texts": texts, "rows": rows}, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")


@pytest.fixture(scope="module")
def published():
    kept = _Published()
    yield kept
    if RECORD:
        kept.write()


# -- the comparison ---------------------------------------------------------------------------------

@pytest.mark.parametrize("line", LINES["questions"] + LINES["orders"])
def test_a_question_or_an_order_beside_three_decisions(let_go, studio, published, line):      # noqa: F811
    let_go.append(studio)
    for said in THREE:
        studio._send(said)
    prompt_drive.start_over(studio)
    got = _outcome(studio, line, ((KEY, 5.5), (FILL, 5.5)))
    differs = published.differs(line, got)
    if line in IN_A_NEW_CHAT:
        assert differs and "taken back" in published.get(line)["own"] and "taken back" not in got["own"], NEW_CHAT
    else:
        assert differs == set()


@pytest.mark.parametrize("line", THEN)
@pytest.mark.parametrize("name", SEQUENCES)
def test_a_line_after_decisions_that_touch_each_other(let_go, studio, published, name, line):      # noqa: F811
    let_go.append(studio)
    for said in SEQUENCES[name]:
        if isinstance(said, str):
            studio._send(said)
        else:                       # saved by the model, as its tool does it
            studio.bridge.handle_memory_decide({"decision": said[0], "reasoning": "model", "guards": [{"node": KEY, "parm": EXPOSURE, "value": said[1]}]})
    got = _outcome(studio, line, ((KEY, 5.5), (KEY, 2), (KEY, 3), (FILL, 2)))
    why, fields = NAMED.get(name, ("", set()))
    assert published.differs(name + ": " + line, got) <= fields, why
    if name in ("open question", "later words about the key", "the artist's, then the model's", "the model's, then the artist's"):
        assert got["handed"] == "[]" or "Not settled" in got["handed"] and "5.5" in got["handed"]
        if "back to the approved" in line:
            assert "set" not in (json.loads(got["key 5.5"]), json.loads(got["key 2"]))


def _node(name):
    if "cam" in name:
        return Node("/stage/" + name, "camera", focalLength=50.0, fStop=5.6, focusDistance=5.0)
    if name.startswith("karma"):
        return Node("/stage/" + name, "karmarendersettings", samplesperpixel=64, engine="xpu", resolutionx=2048, resolutiony=858)
    return Node("/stage/" + name, "domelight::3.0" if name.startswith("dome") else "light::2.0",
                **{EXPOSURE: 0.0, INTENSITY: 1.0, "xn__inputscolorTemperature_abc": 6500.0})


@pytest.mark.parametrize("line, others", [(row[0], row[1]) for row in SOME])
def test_a_decided_line_hands_the_model_what_it_did(let_go, studio, published, line, others):      # noqa: F811
    """What it guards is test_decided_lines.py's. Here: does it reach the model, and with what."""
    let_go.append(studio)
    for name in dict.fromkeys([*others, "key", "fill", "rim", "shotcam"]):
        studio.scene.nodes.setdefault("/stage/" + name, _node(name))
    for said in THREE:
        studio._send(said)
    prompt_drive.start_over(studio)
    got = _outcome(studio, line)
    assert published.differs("decided: " + line, {"model": got["model"], "handed": got["handed"]}) == set()


def test_every_name_is_used():
    assert set(NAMED) < set(SEQUENCES) and IN_A_NEW_CHAT <= set(LINES["orders"])
