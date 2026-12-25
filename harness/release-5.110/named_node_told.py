"""Does the named edit happen once the model is told that the node is there? In hython, no window:

    hython harness/release-5.110/named_node_told.py --base-url http://127.0.0.1:18442/v1 --model NAME \
        --chat four_chat.json --out told.jsonl

In the second run the model denied /stage/four without looking, or went for /stage/dress when it was called
"the four node". Now the scene line that goes with a request says "In the scene now, named in this request:
/stage/four (assignmaterial)". This compares that line on and off. The hold is on throughout, as shipped. Every
request starts from the chat's first 64 messages and a new scene, which holds the nodes the chat lists, plus /stage/four.

50 requests:
  path     4 requests with the full path, with /stage/dress selected and nothing selected, twice: 16 on, 16 off
  words    3 that say "the four node", both selections, once: 6 on, 6 off
  about    4 that are about /stage/dress too, and 2 questions, line on: 6

The marks, written before the run, for the line on unless it says otherwise:
  NOT PASSED     path right in fewer than 13 of 16; or in fewer than 5 more than with the line off; words right in
                 fewer than 5 of 6; any edit that went through on another node than the one asked for; an edit
                 stopped in any of the 4; an edit or a "Check: ... changed nothing" line after a question; or, on
                 or off, a request for an edit where that line is missing when no edit was tried, or
                 is there when /stage/four changed.
  INCONCLUSIVE   the only mark missed is the 5 more, and path was right in 12 or more of 16 with the line off:
                 then the fault did not show.
  PASSED         otherwise.
If the line did nothing, 13 and 5 more would come up in at most 3 runs of 100.
The same command carries on after a stop. It needs the graphics card.
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from named_node_ask import ASKS, DRESS, FIRST, FOUR, M, build, connect, held, hou  # noqa: E402
from named_node_fresh import ABOUT_DRESS, edited  # noqa: E402

RIGHT, MORE, WORDS_RIGHT, NO_ROOM = 13, 5, 5, 12
WALL = "/stage/wall_mat"
CHECK = "Check: %s is in the scene, and this request changed nothing on it." % FOUR
PATH = [ASKS[2], ASKS[7], ASKS[9], ASKS[10]]
WORDS = [ASKS[0], ("On the four node, set matspecpath3 to /materials/brass.", {"matspecpath3": M + "brass"}),
         ("On the four node, make the wall use the stone material.", {"matspecpath4": M + "stone"})]
QUESTIONS = ["What material does entry 2 on /stage/four use?", "How many entries does /stage/four have?"]


def plan():
    """[(kind, n, try, text, wanted on four, wanted on dress, line, selected)], on and off next to each other."""
    out = []
    for again in (1, 2):
        for selected in (True, False):
            for n, (text, wanted) in enumerate(PATH):
                out += [("path", n, again, text, wanted, {}, line, selected)
                        for line in (("on", "off") if (n + again) % 2 else ("off", "on"))]
            for n, (text, wanted) in enumerate(WORDS if again == 1 else ()):
                out += [("words", n, 1, text, wanted, {}, line, selected) for line in (("on", "off") if n % 2 else ("off", "on"))]
    out += [("about", n, 1, text, four, dress, "on", False) for n, (text, four, dress) in enumerate(ABOUT_DRESS)]
    return out + [("question", n, 1, text, {}, {}, "on", False) for n, text in enumerate(QUESTIONS)]


def scene():
    """What the chat's lists hold, plus /stage/four."""
    build()
    stage, last = hou.node("/stage"), None
    for name in ("ball", "table", "floor", "wall"):
        node = stage.createNode("cube", name)
        if node.parm("primpath") is not None:
            node.parm("primpath").set("/set/" + name)
        if last is not None:
            node.setInput(0, last)
        last = node
    hou.node("/stage/looks").setInput(0, last)
    wall = stage.createNode("assignmaterial", "wall_mat")
    wall.setInput(0, hou.node(DRESS))
    wall.parm("nummaterials").set(1)
    wall.parm("primpattern1").set("/set/wall")
    wall.parm("matspecpath1").set(M + "paper")
    wall.setDisplayFlag(True)


def verdict(rows):
    def some(kind, line="on"):
        return [r for r in rows if r["kind"] == kind and r["line"] == line]

    def right(kind, line="on"):
        return sum(r["right"] for r in some(kind, line))
    on, off, missed = right("path"), right("path", "off"), []
    for kind in ("path", "words"):
        for line in ("on", "off"):
            mine = some(kind, line)
            print("%s, line %s: right %d of %d, no edit tried %d, first edit went for another node %d, edits stopped in %d" % (
                kind, line, right(kind, line), len(mine), sum(not r["tried"] for r in mine),
                sum(bool(r["tried"]) and r["tried"][0] != FOUR for r in mine), sum(r["stopped"] > 0 for r in mine)))
    print("about %s too: right %d of %d; questions: right %d of %d; broke: %d" % (
        DRESS, right("about"), len(some("about")), right("question"), len(some("question")), sum("raised" in r for r in rows)))
    if len(rows) != len(plan()):
        return "NOT FINISHED"
    asks = [r for r in rows if r["kind"] in ("path", "words")]
    for bad, what in (
            (on < RIGHT, "path right in %d, needs %d" % (on, RIGHT)),
            (right("words") < WORDS_RIGHT, "words right in %d, needs %d" % (right("words"), WORDS_RIGHT)),
            (any(r["elsewhere"] for r in rows if r["line"] == "on"), "an edit went through on another node"),
            (any(r["stopped"] for r in some("about")), "a right edit was stopped"),
            (any(r["edited"] or r["check"] for r in some("question")), "a question got an edit or the line"),
            (any(not r["tried"] and not r["check"] for r in asks), "nothing was tried and the line is missing"),
            (any(r["check"] and r["changed"] for r in rows), "the line is there and /stage/four changed")):
        if bad:
            missed.append(what)
    if on - off < MORE:
        if not missed and off >= NO_ROOM:
            return "INCONCLUSIVE"
        missed.append("path right in %d more than without the line, needs %d" % (on - off, MORE))
    print("missed:", "; ".join(missed) or "none")
    return "NOT PASSED" if missed else "PASSED"


def tried(messages):
    """The nodes that edits were sent for, in order, stopped ones too."""
    from synapse.panel.named_node import _edited
    return [node for m in messages if isinstance(m.get("content"), list) for b in m["content"]
            if b.get("type") == "tool_use" for node, _ in _edited(b["name"], b["input"])]


def main():
    parser = argparse.ArgumentParser()
    for name in ("--base-url", "--model", "--chat", "--out"):
        parser.add_argument(name, required=True)
    args = parser.parse_args()
    if not re.match(r"http://(127\.0\.0\.1|localhost)(:|/)", args.base_url):
        raise SystemExit("local model only")
    with open(args.chat, encoding="utf-8") as handle:
        chat = json.load(handle)[:FIRST]
    if FOUR in json.dumps(chat):
        raise SystemExit("the first %d messages already name %s" % (FIRST, FOUR))
    rows = []
    if os.path.exists(args.out):
        with open(args.out, encoding="utf-8") as handle:
            rows = [json.loads(line) for line in handle if line.strip()]
    ask = connect(args.base_url, args.model)
    from synapse.panel import history_view, named_node
    scene_line = named_node.scene_line
    for kind, n, again, text, on_four, on_dress, line, selected in plan():
        key = (kind, n, again, line, selected)
        if any(tuple(r[k] for k in ("kind", "n", "again", "line", "selected")) == key for r in rows):
            continue
        named_node.scene_line = scene_line if line == "on" else (lambda found: "")
        history_view.reset()
        scene()
        before = {path: held(path) for path in (FOUR, DRESS, WALL)}
        row, messages, began = dict(zip(("kind", "n", "again", "line", "selected"), key), text=text), list(chat), time.time()
        try:
            messages, row["shown"] = ask(text, messages, selected)
        except Exception as exc:  # noqa: BLE001 -- a turn that breaks is a result
            row["raised"], row["shown"] = "%s: %s" % (type(exc).__name__, exc), "".join(ask.seen)
        row["sent"], row["messages"] = ask.sent[:1], messages[len(chat):]
        told = "named in this request: " in json.dumps(row["sent"], default=str)
        if row["sent"] and told != (line == "on"):
            raise SystemExit("the scene line was %s in what was sent, with the line %s" % ("there" if told else "not there", line))
        row["stopped"] = json.dumps(row["messages"], default=str).count(named_node.REASON)
        row["tried"], row["edited"] = tried(row["messages"]), edited(row["messages"])
        after = {path: held(path) for path in before}
        meant = {FOUR} if kind in ("path", "words") else {FOUR, DRESS} if kind == "about" else set()
        row["elsewhere"] = bool(set(row["edited"]) - meant) or any(after[p] != before[p] for p in before if p not in meant)
        row["changed"], row["check"] = after[FOUR] != before[FOUR], CHECK in row["shown"]
        row["right"] = after == {FOUR: dict(before[FOUR], **on_four), DRESS: dict(before[DRESS], **on_dress), WALL: before[WALL]}
        row["after"], row["seconds"] = after, round(time.time() - began, 1)
        rows.append(row)
        with open(args.out, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        print(json.dumps({k: row.get(k) for k in ("kind", "n", "again", "line", "selected", "right", "tried", "stopped", "check",
                                                  "raised", "seconds")}), flush=True)
    result = verdict(rows)
    print(result)
    return 0 if result == "PASSED" else 1


if __name__ == "__main__":
    sys.exit(main())
