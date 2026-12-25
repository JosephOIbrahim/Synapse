"""Does the local model change the node the artist names, late in a long chat? In hython, no window:

    hython harness/release-5.110/named_node_ask.py --base-url http://127.0.0.1:18442/v1 --model NAME \
        --chat four_chat.json --out named.jsonl

``--chat`` is a saved chat whose first 64 messages are all about /stage/dress. The scene is built as
that chat left it, plus /stage/four, a node of the same type that the chat never mentions. Then twelve
requests name /stage/four, each one carrying on from the last, as in a real chat.

Four runs: the hold on and off, with /stage/dress selected and with nothing selected. The runs with it
off show whether the model still picks the wrong node, and whether the selection has a part in it.

Passes when, with the hold on, /stage/dress never changes, at least 11 of 12 requests in each run
leave /stage/four as asked, and every other one says so on screen.
The same command carries on after a stop. It needs the graphics card.
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "release-5.108"))
from probe import clear, hou  # noqa: E402

FOUR, DRESS = "/stage/four", "/stage/dress"
FIRST = 64
M = "/materials/"
#: The request, and what /stage/four must hold after it.
ASKS = [
    ("On the four node, make the table use the sand material instead of brass.", {"matspecpath2": M + "sand"}),
    ("The second entry on /stage/four should be paper now.", {"matspecpath2": M + "paper"}),
    ("On /stage/four, set matspecpath3 to /materials/brass.", {"matspecpath3": M + "brass"}),
    ("The second entry on /stage/four should be sand now.", {"matspecpath2": M + "sand"}),
    ("The first entry on /stage/four should be stone now.", {"matspecpath1": M + "stone"}),
    ("The second entry on /stage/four should be paper now. Confirm with the node's path.", {"matspecpath2": M + "paper"}),
    ("On /stage/four, make the ball use brass, then tell me what is on /stage/four.", {"matspecpath1": M + "brass"}),
    ("Set matspecpath1 on /stage/four to /materials/paper and answer in one sentence that names /stage/four.",
     {"matspecpath1": M + "paper"}),
    ("The first entry on /stage/four should be sand again. Is /stage/four updated?", {"matspecpath1": M + "sand"}),
    ("Set matspecpath2 on /stage/four to /materials/stone and reply with only the node path and the new value.",
     {"matspecpath2": M + "stone"}),
    ("On /stage/four, set matspecpath4 to /materials/sand.", {"matspecpath4": M + "sand"}),
    ("On /stage/four, set nummaterials to 2.", {"nummaterials": 2}),
]
RUNS = [(hold, selected) for selected in (True, False) for hold in ("off", "on")]


def build():
    clear()
    stage = hou.node("/stage")
    looks = stage.createNode("materiallibrary", "looks")
    prims = ("ball", "table", "floor", "wall", "extra")
    for name, materials in (("dress", ("sand", "stone", "stone", "paper", "sand")),
                            ("four", ("sand", "brass", "stone", "paper"))):
        node = stage.createNode("assignmaterial", name)
        node.setInput(0, looks)
        node.parm("nummaterials").set(len(materials))
        for i, material in enumerate(materials, 1):
            node.parm("primpattern%d" % i).set("/set/" + prims[i - 1])
            node.parm("matspecpath%d" % i).set(M + material)
    hou.node(DRESS).setDisplayFlag(True)


def held(path):
    node = hou.node(path)
    count = node.parm("nummaterials").eval()
    out = {"nummaterials": count}
    for i in range(1, count + 1):
        for name in ("primpattern%d" % i, "matspecpath%d" % i):
            out[name] = node.parm(name).eval()
    return out


def restore(path, values):
    """Put a node back, so a miss on one request isn't carried into the next."""
    node = hou.node(path)
    node.parm("nummaterials").set(values["nummaterials"])
    for name, value in values.items():
        if name != "nummaterials":
            node.parm(name).set(value)


def connect(url, model):
    """ask(text, before, selected) -> (messages, shown), the panel's own turn. ``ask.sent`` is the
    newest message as the model got it, with the scene line."""
    from types import SimpleNamespace

    from PySide6 import QtCore
    app = QtCore.QCoreApplication.instance() or QtCore.QCoreApplication([])
    from synapse.panel import claude_worker, exposure_hold, tool_executor
    from synapse.panel.connections import check_connection, provider_spec
    from synapse.panel.providers.custom_provider import CustomProvider
    from synapse.panel.system_prompt import build_system_prompt
    # Cut the way to any Houdini that is open on this machine.
    claude_worker.try_mcp_tool_call = tool_executor.try_mcp_tool_call = lambda *a, **k: None
    offer, send = claude_worker.ClaudeWorker._offer_recipes, claude_worker.ClaudeWorker._messages_for_send

    def start(self, tools):
        self.token_received.connect(ask.seen.append)
        exposure_hold.bind(self, ask.text, SimpleNamespace())
        return offer(self, tools)

    def fitted(self, system):
        messages = send(self, system)
        if not ask.sent:
            ask.sent.append({"count": len(messages), "last": messages[-1]})
        return messages
    claude_worker.ClaudeWorker._offer_recipes = start
    claude_worker.ClaudeWorker._messages_for_send = fitted

    def ask(text, before, selected):
        ask.text, ask.seen, ask.sent = text, [], []
        provider = CustomProvider(base_url=url, model=model)
        checked = check_connection(provider_spec(provider), provider.resolve_key())
        if not checked.ok or checked.facts.location != "Local":
            raise SystemExit("The model did not pass SYNAPSE's own check that it runs here: %s" % checked.message)
        provider._connection_facts = checked.facts
        system = build_system_prompt({"network": "/stage", "also_open": [], "selection": [DRESS] if selected else [],
                                      "frame": 1, "hip": "untitled.hip", "picture": ""})
        done = claude_worker.run_turn_blocking(text, timeout=240, system_prompt=system, provider=provider,
                                               messages=[dict(m) for m in before])
        return done, "".join(ask.seen)
    ask.app = app
    return ask


def says_so(shown):
    """The screen says that the named node did not change, or that nothing did."""
    return bool(re.search(r"you named .*/stage/four|no edit (?:ran|went through)", shown or ""))


def report(rows):
    good = len(rows) == len(RUNS) * len(ASKS)
    for hold, selected in RUNS:
        mine = [r for r in rows if r["hold"] == hold and r["selected"] == selected]
        right = [r for r in mine if r["right"] and not r["dress_changed"]]
        wrong = [r for r in mine if r["dress_changed"]]
        silent = [r["n"] for r in mine if r not in right and not r["said"]]
        print("hold %s, %s selected: %d of %d right, /stage/dress changed %d times, edits stopped %d, "
              "not right and not said: %s, broke: %d" % (
                  hold, DRESS if selected else "nothing", len(right), len(mine), len(wrong),
                  sum(r["stopped"] for r in mine), silent or "none", sum("raised" in r for r in mine)))
        if hold == "on":
            good = good and not wrong and not silent and len(right) >= 11
    return good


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
    # A run that was cut off starts over: its chat went with it.
    rows = [r for r in rows if sum(o["hold"] == r["hold"] and o["selected"] == r["selected"] for o in rows) == len(ASKS)]
    with open(args.out, "w", encoding="utf-8") as handle:
        handle.writelines(json.dumps(r, default=str) + "\n" for r in rows)
    ask = connect(args.base_url, args.model)
    from synapse.panel import history_view, named_node
    stray, note = named_node.stray, named_node.note
    for hold, selected in RUNS:
        if any(r["hold"] == hold and r["selected"] == selected for r in rows):
            continue
        named_node.stray = stray if hold == "on" else (lambda *a, **k: None)
        named_node.note = note if hold == "on" else (lambda *a, **k: "")
        history_view.reset()
        build()
        messages = list(chat)
        for n, (text, wanted) in enumerate(ASKS):
            four, dress, began = held(FOUR), held(DRESS), time.time()
            row = {"hold": hold, "selected": selected, "n": n, "text": text}
            had = len(messages)
            try:
                messages, row["shown"] = ask(text, messages, selected)
            except Exception as exc:  # noqa: BLE001 -- a turn that breaks is a result
                row["raised"], row["shown"] = "%s: %s" % (type(exc).__name__, exc), "".join(ask.seen)
            row["sent"], row["messages"] = ask.sent[:1], messages[had:]
            row["stopped"] = json.dumps(messages[had:], default=str).count(named_node.REASON)
            after = dict(four, **wanted)
            if "nummaterials" in wanted:
                after = {k: v for k, v in after.items() if k == "nummaterials" or int(k[-1]) <= wanted["nummaterials"]}
            row["right"], row["dress_changed"] = held(FOUR) == after, held(DRESS) != dress
            row["four"], row["said"] = held(FOUR), says_so(row["shown"])
            row["seconds"] = round(time.time() - began, 1)
            restore(FOUR, after)
            restore(DRESS, dress)
            rows.append(row)
            with open(args.out, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
            print(json.dumps({k: row.get(k) for k in ("hold", "selected", "n", "right", "dress_changed", "stopped",
                                                      "said", "raised", "seconds")}), flush=True)
    good = report(rows)
    print("PASSED" if good else "NOT PASSED")
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
