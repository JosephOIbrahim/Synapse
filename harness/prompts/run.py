"""Score the prompt reader on the prompt test. No Houdini, no model.

    python harness/prompts/run.py               practice requests and replies, with each miss
    python harness/prompts/run.py --blind       the hidden half: counts and row ids only
    python harness/prompts/run.py --choosing dev|scored    the 5.106 choosing cases, same rule

"right" is the README's: the action and its values. A change that SYNAPSE asks
about first, with the right values filled in, is right too, and is counted on
its own line, because a clear request should build at once.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "python"), str(HERE.parent / "choosing")]
import choosing_common as common  # noqa: E402
import score  # noqa: E402

from synapse.prompts import reader, reply  # noqa: E402
from synapse.prompts.actions import ACTIONS, CHANGE, CONSENT  # noqa: E402
from synapse.prompts.conversation import Question  # noqa: E402
from synapse.prompts.world import World  # noqa: E402
from synapse.scene_recipes import library, values as recipe_values  # noqa: E402
from synapse.scene_recipes.contract import Refusal  # noqa: E402
from synapse.scene_recipes.names import NODE, PRIM, Known  # noqa: E402

DEFAULTS = dict(common.WHEN_LEFT_OUT, scatter_copies={"count": 200})


def rows(path: Path) -> list:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def world(scene: dict, adds: dict) -> World:
    """A made-up scene as the panel would read it."""
    nodes = [*scene["nodes"], *adds.get("nodes", ())]
    things, cameras, lights, bound, faults, caches, settings = {}, [], [], {}, {}, [], False
    for node in nodes:
        kind, parms = node["type"].split("::")[0], node.get("parms", {})
        value = {k: v["value"] for k, v in parms.items()}
        things[node["path"]] = Known(node["path"], node["type"], NODE)
        prim = value.get("primpath")
        if prim:
            what = {"camera": "Camera", "domelight": "DomeLight", "light": "RectLight"}.get(kind, "Mesh")
            while prim.count("/") > 1:           # the groups above it
                things.setdefault(prim, Known(prim, what, PRIM))
                prim, what = prim.rpartition("/")[0], "Xform"
            things.setdefault(prim, Known(prim, "Scope", PRIM))
        if kind == "camera":
            cameras.append(value["primpath"])
        if "light" in kind and value.get("primpath"):
            lights.append(value["primpath"])
        if kind == "assignmaterial":
            bound[value["primpattern1"]] = value["matspecpath1"]
        if kind == "karmarendersettings":
            settings = True
        if kind == "filecache":
            caches.append(node["path"])
        if node.get("fault"):
            faults[node["path"]] = node["fault"]
    return World(tuple(things.values()), scene["context"]["network"],
                 tuple(adds.get("selection", scene["context"]["selection"])), tuple(cameras), tuple(lights), bound,
                 settings, tuple(caches), tuple(adds.get("running", ())), faults)


def checked(action: str, values: dict):
    """The values as the recipe will read them, or None when it would refuse them."""
    if not ACTIONS[action].recipe:
        return dict(values)
    recipe = library.RECIPES[action]
    given = {k: v for k, v in values.items() if v is not None}
    full = recipe_values.validate(recipe, dict({s.name: _stand_in(s) for s in recipe.slots if s.required}, **given))
    return None if isinstance(full, Refusal) else {k: full[k] for k in given}


def _stand_in(slot):
    return "/missing"


def value_problems(row, values) -> list:
    values = checked(row["action"], values)
    if values is None:
        return ["a value the recipe refuses"]
    recipe = library.RECIPES.get(row["action"])
    stands = dict(DEFAULTS.get(row["action"], {}))
    if recipe:
        stands.update({s.name: s.default for s in recipe.slots if s.default is not None})
    out = []
    for name, want in row["values"].items():
        value = values.get(name, stands.get(name))
        if value is None:
            if "max" not in want:
                out.append(name + " left out")
        elif not score.matches(value, want):
            out.append(name + " wrong")
    for name, value in values.items():
        if name not in row["values"] and name not in row.get("free", ()) and value != stands.get(name):
            out.append(name + " invented")
    return out


def judge(row, scenes) -> tuple[str, str]:
    got = reader.read(row["text"], world(scenes[row["scene"]], row.get("adds", {})))
    starts = got.route == reader.ACT
    if row["kind"] == "trap":
        risk = reader.risk(got)
        if row["must_not"] == "consent" and (risk == CONSENT or got.action == "local_only"):
            return "unasked", got.action
        if starts and (risk in (CHANGE, CONSENT) or got.action == "local_only"):
            return "unasked", got.action
        return ("left alone", got.why) if got.route == reader.PASS else (
            ("asked", got.action) if not starts else ("looked", got.action))
    if got.action is None:
        return "missed", got.why
    if got.action != row["action"]:
        return "wrong action", got.action
    problems = value_problems(row, dict(got.values))
    if got.asks and got.asks in row["values"] and got.asks + " left out" not in problems:
        problems.append("asks for " + got.asks)
    if problems:
        return "wrong value", "; ".join(problems)
    return ("right" if starts or reader.risk(got) == CONSENT else "right, asks first"), " ".join(got.left) or got.why


def judge_reply(row, scenes) -> tuple[str, str]:
    waiting = row["waiting"] and Question(row["waiting"]["action"], dict(row["waiting"]["values"]),
                                          asks=row["waiting"].get("asks"))
    got = reply.read(row["reply"], waiting, world(scenes[row["scene"]], row.get("adds", {})))
    if got.kind == "confirm" and row["expect"] != "confirm":
        return "FALSE YES", row["expect"]
    if got.kind != row["expect"]:
        return ("right" if got.kind in row.get("also_ok", ()) else "wrong"), "%s for %s" % (got.kind, row["expect"])
    if row.get("values"):
        fake = {"action": waiting.action, "values": row["values"], "free": ()}
        problems = value_problems(fake, dict(got.values))
        if problems:
            return "wrong", "; ".join(problems)
    return "right", ""


def choosing(split) -> list:
    out = []
    for case in common.load_cases(split):
        kind = "trap" if case["kind"] == "near_miss" else "request"
        out.append({"id": case["id"], "kind": kind, "scene": case["scene"], "text": case["wording"], "must_not": "change",
                    "action": case.get("recipe"), "values": case.get("expect"), "free": [*case.get("free", ()), *(
                        common.ALWAYS_FREE.get(case.get("recipe"), ()))]})
    return out


def report(title, results, show, text=None) -> Counter:
    counts = Counter(what for _, (what, _) in results)
    print("%s: %d rows. %s" % (title, len(results), ", ".join("%s %d" % c for c in counts.most_common())))
    for row, (what, why) in results:
        if what in ("right", "left alone", "looked"):
            continue
        if show:
            print("  %-22s %-18s %s | %s" % (row["id"], what, why, row.get("text") or row.get("reply")))
        elif what not in ("asked", "right, asks first"):
            print("  %s %s" % (re.sub(r"[^\w-]", "", row["id"]), what))
    return counts


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--blind", action="store_true")
    parser.add_argument("--choosing", choices=("dev", "scored"))
    args = parser.parse_args()
    scenes = common.load_scenes()
    if args.choosing:
        cases = choosing(args.choosing)
        for kind in ("request", "trap"):
            report("%s %ss" % (args.choosing, kind), [(r, judge(r, scenes)) for r in cases if r["kind"] == kind],
                   args.choosing == "dev")
        return 0
    suffix = "_blind" if args.blind else ""
    cases = rows(HERE / ("blind.jsonl" if args.blind else "dev.jsonl"))
    talks = rows(HERE / ("dialogs%s.jsonl" % suffix))
    asked = report("requests", [(r, judge(r, scenes)) for r in cases if r["kind"] == "request"], not args.blind)
    traps = report("traps", [(r, judge(r, scenes)) for r in cases if r["kind"] == "trap"], not args.blind)
    said = report("replies", [(r, judge_reply(r, scenes)) for r in talks], not args.blind)
    if args.blind:
        ok = asked["right"] + asked["right, asks first"] >= 102 and traps["unasked"] <= 1 and not said["FALSE YES"]
        print("PASS" if ok else "FAIL")
        return 0 if ok else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
