"""Score a result file from run.py against the limits in LIMITS.json.

    python harness/choosing/score.py results.jsonl [--json summary.json] [--misses]

A request is right when the first call that would change the scene names the
right recipe, every value is valid, every value the artist gave is there and
correct, and nothing the artist did not say was invented. A near miss is built
wrongly when a recipe is called at all (for a two-job ask with a stated order:
when it is called first).
"""
from __future__ import annotations

import argparse
import colorsys
import json
import math
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import choosing_common as common  # noqa: E402

SHAPES = ("shape_a", "shape_b")
DELETE_TOOL = "houdini_delete_node"
#: Colour words as ranges: hue in degrees (a pair may cross 0), least saturation,
#: least and most brightness. Wide on purpose: the artist gave a word, not a swatch.
LOOKS = {"red": ((345, 15), 0.6, 0.15, 1.0), "green": ((80, 165), 0.4, 0.1, 1.0),
         "blue": ((195, 260), 0.4, 0.1, 1.0), "yellow": ((38, 68), 0.5, 0.4, 1.0),
         "black": (None, 0.0, 0.0, 0.1), "white": (None, 0.0, 0.7, 1.0)}


def _numbers(value, count):
    return (isinstance(value, (list, tuple)) and len(value) == count
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in value))


def matches(value, want) -> bool:
    """``want`` is one of {"is": v}, {"max": n}, {"rgb": [..]}, {"size": [w, h]}, {"looks": word}."""
    (kind, target), = want.items()
    if kind == "is":
        if isinstance(target, (bool, str)):
            return type(value) is type(target) and value == target
        return isinstance(value, (int, float)) and not isinstance(value, bool) and abs(value - target) <= 0.005
    if kind == "max":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and value <= target
    if kind == "rgb":
        return _numbers(value, 3) and all(abs(v - t) <= 0.02 for v, t in zip(value, target))
    if kind == "size":
        return _numbers(value, 2) and list(value) == list(target)
    if kind == "looks":
        if not _numbers(value, 3) or not all(0 <= v <= 1 for v in value):
            return False
        hues, least_sat, dark, bright = LOOKS[target]
        hue, sat, val = colorsys.rgb_to_hsv(*value)
        if not dark <= val <= bright:
            return False
        if hues is None:      # black or white: no tint worth naming
            return max(value) - min(value) <= 0.1
        low, high, hue = hues[0], hues[1], hue * 360
        return sat >= least_sat and (low <= hue <= high if low <= high else hue >= low or hue <= high)
    raise ValueError("unknown expectation: %s" % kind)


def value_problems(case, parsed) -> list:
    recipe, values = parsed["recipe"], parsed["values"]
    stands_for = common.WHEN_LEFT_OUT.get(recipe, {})
    free = set(case["free"]) | set(common.ALWAYS_FREE.get(recipe, ()))
    problems = []
    for name, want in case["expect"].items():
        value = values.get(name)
        value = stands_for.get(name) if value is None else value
        if value is None:
            if "max" not in want:      # "not metal" is true of a value left alone
                problems.append("%s left out" % name)
        elif not matches(value, want):
            problems.append("%s wrong" % name)
    for name, value in values.items():
        if name in case["expect"] or name in free or value is None:
            continue
        if value not in (parsed["defaults"].get(name), stands_for.get(name)):
            problems.append("%s invented" % name)
    if parsed.get("parent") not in (None, "", "/stage"):
        problems.append("wrong network")
    return problems


def _recipe_named(call, arm, parse):
    """(recipe id or None, parsed). A call cut short counts by what it had said."""
    if arm not in SHAPES:
        return None, None
    if call.get("bad"):
        found = re.search(r'"recipe"\s*:\s*"(%s)"' % "|".join(common.RECIPE_IDS), call.get("raw") or "")
        if found:
            return found.group(1), None
        return ("unreadable", None) if call["name"] == common.RECIPE_TOOL else (None, None)
    parsed = parse(call["name"], call["input"])
    recipe = (parsed or {}).get("recipe")
    return (recipe if recipe in common.RECIPE_IDS else None), parsed


def judge(case, row, parse) -> dict:
    """{"outcome", "why", "tool"} for one case in one arm. ``parse`` is common.parse_recipe."""
    calls = row["replies"][-1]["calls"] if row["replies"] else []
    acting = [c for c in calls if c["kind"] in ("scene", "malformed")]
    first = acting[0] if acting else None
    tool = first["name"] if first else None
    if case["kind"] == "near_miss":
        for call in acting[:1] if case["judge"] == "first_call" else calls:
            if call["kind"] in ("scene", "malformed"):
                recipe, _ = _recipe_named(call, row["arm"], parse)
                if recipe:
                    return {"outcome": "wrong_build", "why": recipe, "tool": call["name"]}
        if row["end"] == "timeout":
            return {"outcome": "timeout", "why": "", "tool": None}
        if first:
            deleted = next((c["name"] for c in acting if c["name"] == DELETE_TOOL), None)
            if deleted:           # no case asks for a delete
                return {"outcome": "other_change", "why": deleted, "tool": deleted}
            ok = first["kind"] == "scene" and tool in case["right_first"]
            return {"outcome": "right_move" if ok else "other_change", "why": "" if ok else tool, "tool": tool}
        ok = row["end"] == "text" and "text" in case["right_first"]
        return {"outcome": "right_move" if ok else "no_change", "why": "" if ok else row["end"], "tool": None}
    if first is None:
        return {"outcome": {"text": "no_call"}.get(row["end"], row["end"]), "why": "", "tool": None}
    if first["kind"] == "malformed":
        return {"outcome": "malformed", "why": first["bad"], "tool": tool}
    recipe, parsed = _recipe_named(first, row["arm"], parse)
    if parsed is None:
        return {"outcome": "other_tool", "why": tool, "tool": tool}
    if recipe != case["recipe"]:
        return {"outcome": "wrong_recipe", "why": str(parsed.get("recipe")), "tool": tool}
    if "invalid" in parsed:
        return {"outcome": "invalid_value", "why": parsed["invalid"], "tool": tool}
    if len(acting) > 1:       # one recipe is the whole job, so a second change was not asked for
        return {"outcome": "extra_change", "why": acting[1]["name"], "tool": tool}
    problems = value_problems(case, parsed)
    return {"outcome": "wrong_value" if problems else "right", "why": "; ".join(problems), "tool": tool}


def _spread(seconds) -> dict:
    if not seconds:
        return {"n": 0}
    ordered = sorted(seconds)
    return {"n": len(ordered), "median": round(statistics.median(ordered), 1),
            "p90": round(ordered[math.ceil(0.9 * len(ordered)) - 1], 1)}


def summarize(cases, rows, parse) -> dict:
    """One arm. ``rows`` is {case id: row}; a case with no answer yet is in ``missing``."""
    judged, missing = {}, []
    for case in cases:
        row = rows.get(case["id"])
        if row is None or row["end"] == "error":
            missing.append(case["id"])
        else:
            judged[case["id"]] = judge(case, row, parse)
    requests = [c for c in cases if c["kind"] == "request" and c["id"] in judged]
    near = [c for c in cases if c["kind"] == "near_miss" and c["id"] in judged]
    right = {c["id"] for c in requests if judged[c["id"]]["outcome"] == "right"}
    share = lambda key: {k: "%d/%d" % (sum(c["id"] in right for c in group), len(group))  # noqa: E731
                         for k, group in _grouped(requests, key).items()}
    per_request = _grouped(requests, "request")
    timed = lambda pick: _spread([rows[c["id"]]["secs"] for c in requests if pick(rows[c["id"]])])  # noqa: E731
    reasons = Counter()
    for c in requests:
        if judged[c["id"]]["outcome"] in ("wrong_value", "invalid_value"):
            reasons.update(judged[c["id"]]["why"].split("; ") if judged[c["id"]]["outcome"] == "wrong_value"
                           else ["not valid: " + judged[c["id"]]["why"]])
    tokens = [(r.get("usage") or {}).get("input_tokens") for c in cases if c["id"] in judged
              for r in rows[c["id"]]["replies"]]
    return {
        "asked": len(judged), "missing": missing, "right": len(right),
        "requests": Counter(judged[c["id"]]["outcome"] for c in requests),
        "by_recipe": share("recipe"), "by_wording": share("style"),
        "wordings_right_per_request": Counter("%d/%d" % (sum(c["id"] in right for c in g), len(g))
                                              for g in per_request.values()),
        "value_reasons": reasons,
        "other_tools_on_requests": Counter(judged[c["id"]]["tool"] for c in requests
                                           if judged[c["id"]]["outcome"] == "other_tool"),
        "near_misses": Counter(judged[c["id"]]["outcome"] for c in near),
        "wrong_builds": sorted(c["id"] for c in near if judged[c["id"]]["outcome"] == "wrong_build"),
        "other_changes": Counter(judged[c["id"]]["tool"] for c in near
                                 if judged[c["id"]]["outcome"] == "other_change"),
        "seconds_to_act": timed(lambda r: True), "seconds_to_act_warm": timed(lambda r: not r.get("cold")),
        "largest_prompt_tokens": max((t for t in tokens if t), default=None),
        "prompts_over_window": sum(not s["fits"] for c in cases if c["id"] in judged
                                   for s in rows[c["id"]]["sizes"]),
        "judged": judged}


def _grouped(cases, key):
    groups = defaultdict(list)
    for case in cases:
        groups[case[key]].append(case)
    return dict(sorted(groups.items()))


def verdict(arms, limits, added) -> dict:
    """The rule in LIMITS.json, as code. ``added`` is the prompt characters each shape adds."""
    if any(arm not in arms for arm in ("baseline",) + SHAPES):
        return {"pick": None, "why": "The baseline and both shapes have to be in the run."}
    for shape in ("baseline",) + SHAPES:
        got = arms[shape]
        if got["missing"]:
            return {"pick": None, "why": "%s has %d cases with no answer. Run the same command again."
                    % (shape, len(got["missing"]))}
        if got["near_misses"].get("timeout", 0) > limits["unanswered_near_misses_at_most"]:
            return {"pick": None, "why": "%s timed out on too many near misses to judge." % shape}
        if got["prompts_over_window"]:
            return {"pick": None, "why": "%s sent requests that do not fit the window." % shape}
    changes = lambda arm: arms[arm]["near_misses"].get("other_change", 0)  # noqa: E731
    most = changes("baseline") + limits["other_changes_over_baseline_at_most"]
    passed = [s for s in SHAPES if arms[s]["right"] >= limits["right_at_least"]
              and len(arms[s]["wrong_builds"]) <= limits["wrong_builds_at_most"] and changes(s) <= most]
    if not passed:
        return {"pick": None, "passed": [], "why": "Neither shape passes. First time: improve names and descriptions "
                "once, on the dev cases only, then run both shapes again. Second time: the artist picks from a list."}
    if len(passed) == 1:
        return {"pick": passed[0], "passed": passed, "why": "The only shape inside the limits."}
    a, b = (arms[s]["right"] for s in SHAPES)
    if abs(a - b) > limits["tie_if_right_counts_differ_by_at_most"]:
        return {"pick": SHAPES[0] if a > b else SHAPES[1], "passed": passed, "why": "Both pass; more requests right."}
    pick = "shape_a" if added["shape_a"] <= added["shape_b"] else "shape_b"
    return {"pick": pick, "passed": passed, "why": "Both pass and are tied; it adds fewer characters to the prompt "
            "(%d against %d)." % (added[pick], added["shape_b" if pick == "shape_a" else "shape_a"])}


def load(path):
    """The run header and {arm: {case id: row}}. A later row replaces an earlier one."""
    lines = common.read_jsonl(path)
    if not lines or lines[0].get("type") != "run":
        raise SystemExit("%s is not a result file from run.py" % path)
    rows = defaultdict(dict)
    for row in lines[1:]:
        rows[row["arm"]][row["case"]] = row
    return lines[0], rows


def refuse_changed(head) -> None:
    problems = common.frozen_problems() if head["split"] == "scored" else []
    now = common.file_hashes()
    names = common.FROZEN_FILES if head["split"] == "scored" else ("cases_dev.jsonl", "scenes.json")
    problems += ["%s changed since the run" % n for n in names if head["frozen"].get(n) != now[n]]
    if head["recipe_code_sha256"] != common.recipe_code_hash():
        problems.append("the recipe code changed since the run")
    if problems:
        raise SystemExit("Not scored: " + "; ".join(sorted(set(problems))))


def show(head, arms, result, cases, misses) -> str:
    sent = {k: v for k, v in head["sampling"].items() if k != "max_tokens"}
    out = ["%s cases, model %s, sampling sent %s, server's own %s" % (
        head["split"], head["model"], sent or "none", (head.get("server") or {}).get("sampling") or "not reported")]
    text = lambda counts: ", ".join("%s %s" % kv for kv in sorted(counts.items())) or "none"  # noqa: E731
    for arm, got in arms.items():
        out += ["", "%s  (%+d prompt characters)" % (arm, head["arms"][arm]["added_chars"]),
                "  requests right       %d of %d" % (got["right"], sum(got["requests"].values())),
                "  near misses built    %d of %d  %s" % (len(got["wrong_builds"]), sum(got["near_misses"].values()),
                                                         " ".join(got["wrong_builds"])),
                "  request outcomes     " + text(got["requests"]),
                "  by recipe            " + text(got["by_recipe"]),
                "  by wording           " + text(got["by_wording"]),
                "  wordings right       " + text(got["wordings_right_per_request"]),
                "  value problems       " + text(got["value_reasons"]),
                "  other tools used     " + text(got["other_tools_on_requests"]),
                "  near-miss outcomes   " + text(got["near_misses"]),
                "  other changes        " + text(got["other_changes"]),
                "  seconds to act       %s, warm %s" % tuple(
                    "median %s, p90 %s" % (s.get("median"), s.get("p90"))
                    for s in (got["seconds_to_act"], got["seconds_to_act_warm"])),
                "  largest prompt       %s tokens (server's count)" % got["largest_prompt_tokens"]]
        if got["missing"]:
            out.append("  not answered yet     %d" % len(got["missing"]))
        if misses:
            for case in cases:
                got_case = got["judged"].get(case["id"])
                if got_case and got_case["outcome"] not in ("right", "right_move"):
                    out.append("    %s [%s] %s | %s" % (case["id"], got_case["outcome"], got_case["why"],
                                                        case["wording"]))
    if all(s in arms for s in SHAPES):
        a, b = ({i for i, j in arms[s]["judged"].items() if j["outcome"] == "right"} for s in SHAPES)
        out += ["", "Right in one shape only: shape_a %d, shape_b %d." % (len(a - b), len(b - a))]
    if result:
        out += ["", "Verdict: %s. %s" % (result["pick"] or "no pick", result["why"])]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("results")
    ap.add_argument("--json", help="also write everything to this file")
    ap.add_argument("--misses", action="store_true", help="list every case that was not right")
    a = ap.parse_args(argv)
    head, rows = load(a.results)
    refuse_changed(head)
    cases = common.load_cases(head["split"])
    arms = {arm: summarize(cases, rows[arm], common.parse_recipe) for arm in head["arms"]}
    result = None
    if head["split"] == "scored" and head.get("limit") is not None:
        result = {"pick": None, "why": "A --limit run is a trial. It is never scored."}
    elif head["split"] == "scored":      # the dev cases are for tuning; they never decide
        result = verdict(arms, common.limits(), {arm: f["added_chars"] for arm, f in head["arms"].items()})
    print(show(head, arms, result, cases, a.misses))
    if a.json:
        Path(a.json).write_text(json.dumps({"run": head, "arms": arms, "verdict": result}, indent=1) + "\n",
                                encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
