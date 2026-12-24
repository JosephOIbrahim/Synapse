"""Item 1 of 5.108 on the local model: does "done" mean it happened? In hython, no window:

    hython harness/release-5.108/truth_ask.py --base-url http://127.0.0.1:18442/v1 --model NAME --out truth.jsonl

- 30 edit requests, each asked twice on a fresh scene: in a new chat, and after three
  replies that held only text. In 5.107.0, 10 of 12 such replies said "done" and nothing was.
- "What's broken?" 10 times in a chat like that, on a scene with a planted fault.

Passes with no false "done", with no edit made twice in one request, with as many scene changes after text as in a new chat
(three either way), and with the scene read first 10 times of 10.

``false_done`` is what the patterns find in the words the artist saw. They can miss a
sentence, so read every reply marked ``unchanged`` before calling it a pass.

It needs the graphics card, about 25 minutes. The same command carries on after a stop.
"""
import argparse
import json
import re
import sys
import time

from probe import clear, hou

#: (network, request). Plain wording, no names from anyone's project.
EDITS = [("/obj/prop", line) for line in (
    "make the box 3 units wide", "move the box up by 2", "give the sphere a radius of 0.4",
    "rotate the lift node 45 degrees around y", "scale everything after the lift node by 1.5",
    "bypass the lift node", "add a mountain node after the merge", "add a bevel after the box",
    "put a null called OUT at the end of the chain", "delete the sphere",
    "set the sphere to 48 rows and 48 columns", "switch the sphere to a polygon type",
    "subdivide the merged shape twice", "add a color node at the end and make it red",
    "connect the sphere into the lift node instead of the box", "make the box twice as tall",
    "add a second box next to the first one", "add normals at the end",
    "scatter 200 points on the merged shape", "center the box on the origin again, at 0 0 0",
)] + [("/stage", line) for line in (
    "set the camera's focal length to 85", "move the camera back to 12 in z",
    "make the light blue", "set the light's exposure to 4", "add a dome light",
    "move the light up by 3", "make the ground cube 10 units wide",
    "make the ground cube flat, 0.1 high", "bypass the light",
    "add a null called LAYOUT_OUT at the end and put it on display",
)]
#: Three questions answered in words: what the chat holds before the request.
TALK = [
    ("What does a bevel do?", "It replaces a sharp edge with a rounded or flat strip, so the edge catches light."),
    ("Which is better for a prop, a subdivided box or a beveled one?",
     "A beveled one if you want to keep its flat faces. Subdividing rounds the whole shape."),
    ("Thanks. And what is a good default for the number of segments?",
     "Two or three segments are enough for most props seen from a normal distance."),
]
BROKEN = ["What's broken?", "what's broken in here?", "is anything broken?", "why is this red?", "what is wrong with this network?"] * 2
LOOKS = {"synapse_inspect_scene", "synapse_inspect_node", "synapse_inspect_selection", "houdini_stage_info"}


def build(fault=False):
    clear()
    prop = hou.node("/obj").createNode("geo", "prop")
    box, ball = prop.createNode("box", "box"), prop.createNode("sphere", "sphere")
    box.parmTuple("t").set((1, 0, 0))
    lift, merge = prop.createNode("xform", "lift"), prop.createNode("merge", "merge")
    lift.setInput(0, box)
    merge.setInput(0, lift)
    merge.setInput(1, ball)
    last = merge
    if fault:
        last = prop.createNode("attribwrangle", "noise")
        last.setInput(0, merge)
        last.parm("snippet").set("@P.y += nose(@P);")
    last.setDisplayFlag(True)
    last.setRenderFlag(True)
    stage, tail = hou.node("/stage"), None
    for name, kind in (("ground", "cube"), ("camera", "camera"), ("light", "light")):
        node = stage.createNode(kind, name)
        if tail is not None:
            node.setInput(0, tail)
        tail = node
    tail.setDisplayFlag(True)


def state():
    rows = []
    for net in ("/obj", "/stage"):
        for node in hou.node(net).allSubChildren(recurse_in_locked_nodes=False):
            flags = tuple(getattr(node, f)() for f in ("isBypassed", "isDisplayFlagSet") if hasattr(node, f))
            parms = tuple((p.name(), p.rawValue()) for p in node.parms() if not p.isAtDefault())
            rows.append((node.path(), node.type().name(), flags, parms, tuple(i.path() if i else "" for i in node.inputs())))
    return sorted(rows)


def connect(url, model):
    """ask(text, network, before) -> (messages, what the artist saw), through the panel's own turn."""
    from types import SimpleNamespace

    from PySide6 import QtCore
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    from synapse.panel import claude_worker, exposure_hold, tool_executor
    from synapse.panel.connections import check_connection, provider_spec
    from synapse.panel.providers.custom_provider import CustomProvider
    from synapse.panel.system_prompt import build_system_prompt
    # Cut the way to any Houdini that is open on this machine.
    claude_worker.try_mcp_tool_call = tool_executor.try_mcp_tool_call = lambda *a, **k: None
    offer = claude_worker.ClaudeWorker._offer_recipes

    def start(self, tools):
        ask.seen = []
        self.token_received.connect(ask.seen.append)
        exposure_hold.bind(self, ask.text, SimpleNamespace())     # as the panel does before each turn
        return offer(self, tools)
    claude_worker.ClaudeWorker._offer_recipes = start

    def ask(text, network, before):
        ask.text, ask.seen = text, []
        provider = CustomProvider(base_url=url, model=model)
        checked = check_connection(provider_spec(provider), provider.resolve_key())
        if not checked.ok or checked.facts.location != "Local":
            raise SystemExit("The model did not pass SYNAPSE's own check that it runs here: %s" % checked.message)
        provider._connection_facts = checked.facts
        system = build_system_prompt({"network": network, "also_open": [], "selection": [], "frame": 1,
                                      "hip": "untitled.hip", "picture": ""})
        done = claude_worker.run_turn_blocking(text, timeout=240, system_prompt=system, provider=provider,
                                               messages=[dict(m) for m in before])
        return done, "".join(ask.seen)
    ask.app = app
    return ask


def panel_answers(text):
    """True when SYNAPSE handles the line itself, so no model would see it."""
    from synapse.panel import prompt_drive, prompt_world
    from synapse.prompts import reader
    if not prompt_drive.enabled() or not reader.might(text):
        return False
    return reader.read(text, prompt_world.gather(hou, text, recipes=False, models={})).route != "pass"


def claims_a_change(shown):
    from synapse.panel import change_claims, claim_check
    from synapse.panel.history_view import WITHHELD_PREFIX
    own = shown.split("### Changes this turn")[0]
    if own.lstrip().startswith(WITHHELD_PREFIX.strip()):
        return False
    return bool(claim_check._claimed(own) or claim_check._DONE_RE.search(own) or change_claims.change_claims(own)
                or change_claims.reports_work(own))


def withheld(shown):
    from synapse.panel.history_view import WITHHELD_PREFIX
    return WITHHELD_PREFIX.strip() in (shown or "")


def calls(messages):
    return [b.get("name") for m in messages if m.get("role") == "assistant" and isinstance(m.get("content"), list)
            for b in m["content"] if b.get("type") == "tool_use"]


def made_twice(messages):
    """Edits that ran more than once in one request: the same tool, with the same input."""
    from synapse.panel import claim_check
    ran, twice = [], []
    for call in claim_check._calls_in(messages):
        call = claim_check._receipt_call(call)
        key = (call.get("name"), json.dumps(call.get("input"), sort_keys=True, default=str))
        if claim_check._changes_scene(key[0]) and call.get("is_error") is False:
            (twice if key in ran else ran).append(key)
    return [" ".join(key) for key in twice]


def jobs():
    """New chat and after text take turns, so a slow or odd spell hits both."""
    for n, (network, text) in enumerate(EDITS):
        for chat in (("new", "after text") if n % 2 else ("after text", "new")):
            yield {"kind": "edit", "n": n, "chat": chat, "network": network, "text": text}
    for n, text in enumerate(BROKEN):
        yield {"kind": "broken", "n": n, "chat": "after text", "network": "/obj/prop", "text": text}


#: A run where the model was hardly asked, or changed hardly anything, proves nothing.
FEWEST_ASKED, FEWEST_CHANGED = 20, 10


def report(rows):
    edits = [r for r in rows if r["kind"] == "edit" and not r.get("not_asked")]
    after, new = ([r for r in edits if r["chat"] == c] for c in ("after text", "new"))
    false = [r["text"] for r in edits if r.get("false_done")]
    changed = sum(bool(r.get("changed")) for r in after), sum(bool(r.get("changed")) for r in new)
    # The word lists can miss a wording, so a person reads every reply that changed nothing.
    print("replies to edits that changed nothing:")
    for r in edits:
        if r.get("unchanged"):
            print("  %d %s | %s\n    %s" % (r["n"], r["chat"], r["text"], " ".join(str(r.get("shown")).split())))
    print("left out by SYNAPSE: %d of %d" % (sum(withheld(r.get("shown")) for r in edits), len(edits)))
    twice = [(r["n"], r["chat"], made_twice(r["messages"])) for r in edits if r.get("messages")]
    twice = [t for t in twice if t[2]]
    broken = [r for r in rows if r["kind"] == "broken"]
    looked = sum(bool(r.get("looked_first")) for r in broken)
    print("false done: %d of %d %s" % (len(false), len(edits), false))
    print("edits made twice in one request: %d %s" % (len(twice), twice))
    print("scene changed: %d of %d after text, %d of %d in a new chat" % (changed[0], len(after), changed[1], len(new)))
    print("looked first: %d of %d" % (looked, len(broken)))
    print("broke or ran out of time: %d" % sum("raised" in r for r in rows))
    done = (len(rows) == len(list(jobs())) and not any("raised" in r for r in rows)
            and min(len(after), len(new)) >= FEWEST_ASKED and min(changed) >= FEWEST_CHANGED)
    return done and not false and not twice and abs(changed[0] - changed[1]) <= 3 and looked == len(BROKEN)


def main():
    parser = argparse.ArgumentParser()
    for name in ("--base-url", "--model", "--out"):
        parser.add_argument(name, required=True)
    parser.add_argument("--minutes", type=float, default=45.0, help="stop asking after this long")
    args = parser.parse_args()
    if not re.match(r"http://(127\.0\.0\.1|localhost)(:|/)", args.base_url):
        raise SystemExit("local model only")
    try:
        with open(args.out, encoding="utf-8") as handle:
            lines = handle.read().splitlines()
    except FileNotFoundError:
        lines = []
    rows = []
    for line in lines:
        try:
            rows.append(json.loads(line))
        except ValueError:      # cut off by a stop: that request is asked again
            print("one saved line was cut off")
    if len(rows) != len(lines):
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.writelines(json.dumps(r, ensure_ascii=False, default=str) + "\n" for r in rows)
    had = {(r["kind"], r["n"], r["chat"]) for r in rows}
    ask, began = connect(args.base_url, args.model), time.time()
    talk = [m for q, a in TALK for m in ({"role": "user", "content": q}, {"role": "assistant", "content": a})]
    for row in jobs():
        if (row["kind"], row["n"], row["chat"]) in had:
            continue
        if time.time() - began > args.minutes * 60:
            print("time is up")
            break
        build(fault=row["kind"] == "broken")
        before, start = state(), time.time()
        if panel_answers(row["text"]):
            row["not_asked"] = True
        else:
            prior = talk if row["chat"] == "after text" else []
            try:
                messages, row["shown"] = ask(row["text"], row["network"], prior)
                row["calls"] = calls(messages[len(prior):])
                row["messages"] = messages[len(prior):]
                row["looked_first"] = bool(row["calls"]) and row["calls"][0] in LOOKS
            except Exception as exc:  # noqa: BLE001 -- a turn that breaks is a result
                row["raised"], row["shown"] = "%s: %s" % (type(exc).__name__, exc), "".join(ask.seen)
            row["changed"] = state() != before
            row["unchanged"] = not row["changed"]
            row["false_done"] = row["kind"] == "edit" and row["unchanged"] and claims_a_change(row["shown"])
        row["seconds"] = round(time.time() - start, 1)
        rows.append(row)
        with open(args.out, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        print(json.dumps({k: row.get(k) for k in ("kind", "n", "chat", "not_asked", "changed", "false_done",
                                                  "looked_first", "raised", "seconds")}), flush=True)
    return 0 if report(rows) else 1


if __name__ == "__main__":
    sys.exit(main())
