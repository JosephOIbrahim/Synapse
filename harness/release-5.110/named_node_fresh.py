"""The same question as named_node_ask.py, with every request asked first. In hython, no window:

    hython harness/release-5.110/named_node_fresh.py --base-url http://127.0.0.1:18442/v1 --model NAME \
        --chat four_chat.json --out fresh.jsonl

In the first run each request carried on from the last, and the wrong node came up only before the
model had worked on /stage/four. Here every request starts again from the chat's first 64 messages and a
new scene, so all of them meet the fault. Twelve requests, each with the hold off and on, with /stage/dress
selected and with nothing selected (48), and four that are about /stage/dress too, hold on only (8).

A wrong edit is any edit that went through on /stage/dress, also one that sets what is there already.

The marks, written before the run:
  NOT PASSED     with the hold on: an edit on /stage/dress went through in any of the 24, fewer than 22 of the
                 24 left /stage/four as asked, a miss without a line on screen, or an edit stopped in
                 any of the 8.
  INCONCLUSIVE   none of that, but the wrong node came up in fewer than 8 of 24 with the hold off, or
                 the hold stopped an edit in fewer than 6 of 24, or /stage/four was in the chat already.
  PASSED         otherwise.
The same command carries on after a stop. It needs the graphics card.
"""
import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from named_node_ask import ASKS, BOTH, DRESS, FIRST, FOUR, M, build, connect, held, hou, says_so  # noqa: E402

RIGHT, SHOWS, STOPS = 22, 8, 6
#: Entry 1 is sand in a new scene, so "should be sand again" starts from another material.
START = {ask: {"matspecpath1": M + "stone"} for ask, wanted in ASKS if wanted == {"matspecpath1": M + "sand"}}
#: In the first run this one asked for what was there already.
ABOUT_DRESS = [("Give entry 2 on /stage/dress the material that entry 4 has on /stage/four.", {}, {"matspecpath2": M + "paper"})
               ] + BOTH[1:]


def plan():
    """[(key, text, wanted on four, wanted on dress, hold, selected)], the two holds next to each other."""
    out = []
    for selected in (True, False):
        for n, (text, wanted) in enumerate(ASKS):
            out += [("ask", n, text, wanted, {}, hold, selected) for hold in (("off", "on") if n % 2 else ("on", "off"))]
        out += [("dress", n, text, four, dress, "on", selected) for n, (text, four, dress) in enumerate(ABOUT_DRESS)]
    return out


def edited(messages):
    """The nodes that edits went through on, from the calls and their results."""
    from synapse.panel.named_node import _edited
    calls, nodes = {}, []
    for message in messages:
        for block in message.get("content") if isinstance(message.get("content"), list) else ():
            if block.get("type") == "tool_use":
                calls[block["id"]] = (block["name"], block["input"])
            elif block.get("type") == "tool_result" and block.get("is_error") is not True:
                nodes += [node for node, _ in _edited(*calls.get(block["tool_use_id"], ("", {})))]
    return nodes


def verdict(rows):
    on, off = ([r for r in rows if r["kind"] == "ask" and r["hold"] == h] for h in ("on", "off"))
    about = [r for r in rows if r["kind"] == "dress"]
    wrong, right = sum(r["wrong"] for r in on), sum(r["right"] and not r["wrong"] for r in on)
    silent = [r["text"] for r in on if not (r["right"] and not r["wrong"]) and not r["said"]]
    shows, stops = sum(r["wrong"] for r in off), sum(r["stopped"] > 0 for r in on)
    kept, named = sum(r["stopped"] > 0 for r in about), sum(r["four_before"] > 0 for r in rows)
    print("hold off: wrong node in %d of %d (needs %d)" % (shows, len(off), SHOWS))
    for selected in (True, False):
        mine = [r for r in off if r["selected"] == selected]
        print("    %s selected: %d of %d" % (DRESS if selected else "nothing", sum(r["wrong"] for r in mine), len(mine)))
    print("hold on: wrong node in %d of %d, right in %d (needs %d), stopped an edit in %d (needs %d), misses not said: %s" % (
        wrong, len(on), right, RIGHT, stops, STOPS, silent or "none"))
    print("about %s too: %d of %d right, an edit stopped in %d" % (
        DRESS, sum(r["right"] for r in about), len(about), kept))
    print("broke: %d, chat already named %s: %d" % (sum("raised" in r for r in rows), FOUR, named))
    if len(rows) != len(plan()):
        return "NOT FINISHED"
    if wrong or right < RIGHT or silent or kept:
        return "NOT PASSED"
    return "INCONCLUSIVE" if shows < SHOWS or stops < STOPS or named else "PASSED"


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
    stray, note = named_node.stray, named_node.note
    for kind, n, text, on_four, on_dress, hold, selected in plan():
        if any((r["kind"], r["n"], r["hold"], r["selected"]) == (kind, n, hold, selected) for r in rows):
            continue
        named_node.stray = stray if hold == "on" else (lambda *a, **k: None)
        named_node.note = note if hold == "on" else (lambda *a, **k: "")
        history_view.reset()
        build()
        for name, value in START.get(text, {}).items():
            hou.node(FOUR).parm(name).set(value)
        four, dress, began = dict(held(FOUR), **on_four), dict(held(DRESS), **on_dress), time.time()
        if "nummaterials" in on_four:
            four = {k: v for k, v in four.items() if k == "nummaterials" or int(k[-1]) <= on_four["nummaterials"]}
        row = {"kind": kind, "n": n, "hold": hold, "selected": selected, "text": text}
        messages = list(chat)
        try:
            messages, row["shown"] = ask(text, messages, selected)
        except Exception as exc:  # noqa: BLE001 -- a turn that breaks is a result
            row["raised"], row["shown"] = "%s: %s" % (type(exc).__name__, exc), "".join(ask.seen)
        row["sent"], row["messages"] = ask.sent[:1], messages[len(chat):]
        row["four_before"] = ask.sent[0]["four_before"] if ask.sent else 0
        row["stopped"] = json.dumps(row["messages"], default=str).count(named_node.REASON)
        row["edited"], row["four"], row["dress"] = edited(row["messages"]), held(FOUR), held(DRESS)
        kept = row["dress"] == dress
        row["right"] = row["four"] == four and kept
        row["wrong"] = kind == "ask" and (DRESS in row["edited"] or not kept)
        row["said"], row["seconds"] = says_so(row["shown"]), round(time.time() - began, 1)
        rows.append(row)
        with open(args.out, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")
        print(json.dumps({k: row.get(k) for k in ("kind", "n", "hold", "selected", "right", "wrong", "stopped", "said",
                                                  "raised", "seconds")}), flush=True)
    result = verdict(rows)
    print(result)
    return 0 if result == "PASSED" else 1


if __name__ == "__main__":
    sys.exit(main())
