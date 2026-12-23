"""Check the prompt cases and their hashes. No Houdini, no model.

    python harness/prompts/check.py            check rows and hashes
    python harness/prompts/check.py --freeze   check rows, then write new hashes

Problems name a row by id and never show its text, so the blind files stay
unread by whoever runs this.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CHOOSING = REPO / "harness" / "choosing"
FROZEN = HERE / "FROZEN.json"
CASES = {"dev.jsonl": (40, 20), "blind.jsonl": (120, 60)}      # requests, traps
DIALOGS = {"dialogs.jsonl": 40, "dialogs_blind.jsonl": 60}
FROZEN_FILES = (*CASES, *DIALOGS, "README.md", "check.py")
RECIPES = ("light_rig", "camera", "karma_settings", "material", "sop_import", "scatter_copies")
#: Everything a request can name that is not a recipe, with its values.
ACTIONS = {
    "scene_report": (), "spatial_read": (), "identify_selected": (), "open_render_workspace": (),
    "open_saved_networks": (), "open_updates": (), "restore_session": (),
    "build_hda": ("name", "description"), "repair_shader": ("node",), "cache_start": ("node",),
    "cache_stop": ("node",), "cache_status": ("node",), "cache_mode": ("node", "mode"),
    "local_only": ("on",),
}
CONSENT = {"build_hda", "cache_start", "cache_stop", "cache_mode", "local_only"}
CHANGE = {*RECIPES, "repair_shader"}
CACHE_MODES = ("manual", "auto", "use_default")
MATCHERS = {"is", "max", "rgb", "size", "looks"}
LOOKS = {"red", "green", "blue", "yellow", "black", "white"}
EXPECT = ("confirm", "cancel", "amend", "answer", "other")
#: Values that name something the scene must already hold.
MUST_EXIST = {"subject", "look_at", "camera", "target", "object", "surface", "source", "node"}
#: A value that each matcher accepts, to pass through the recipe's own check.
SAMPLE = {"rgb": list, "size": lambda v: "%dx%d" % tuple(v), "looks": str, "is": lambda v: v, "max": lambda v: v}


def rows(path: Path) -> list:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def words(text: str) -> list:
    return re.findall(r"[a-z0-9_]+", text.lower().replace("'", ""))


def runs(text: str, size: int = 6) -> set:
    found = words(text)
    return {tuple(found[i:i + size]) for i in range(len(found) - size + 1)}


def sha(path: Path) -> str:
    """Line endings are normalized, so a Windows checkout has the same hash."""
    return hashlib.sha256(path.read_bytes().replace(b"\r\n", b"\n")).hexdigest()


def scene_paths(scene: dict, adds: dict) -> set:
    """Node paths, and the prim paths those nodes make."""
    found = set()
    for node in [*scene["nodes"], *adds.get("nodes", ())]:
        found.add(node["path"])
        prim = node.get("parms", {}).get("primpath", {}).get("value")
        if prim:
            found.add(prim)
    return found


class Checker:
    def __init__(self):
        sys.path.insert(0, str(REPO / "python"))
        from synapse.scene_recipes import values
        from synapse.scene_recipes.contract import Refusal
        from synapse.scene_recipes.library import RECIPES as library
        self._validate, self._refusal, self.library = values.validate, Refusal, library
        self.slots = {name: tuple(s.name for s in library[name].slots) for name in RECIPES}
        self.slots.update(ACTIONS)
        self.scenes = json.loads((CHOOSING / "scenes.json").read_text(encoding="utf-8"))["scenes"]
        self.problems = []

    def bad(self, row, why):
        self.problems.append("%s: %s" % (row.get("id", "?"), why))

    def keys(self, row, need, may=()):
        missing, extra = set(need) - set(row), set(row) - set(need) - set(may)
        if missing or extra:
            self.bad(row, "missing %s, unknown %s" % (sorted(missing), sorted(extra)))
        return not missing

    def common(self, row):
        """The paths the scene holds, or None."""
        if row["scene"] not in self.scenes:
            self.bad(row, "no such scene")
            return None
        adds = row.get("adds", {})
        if set(adds) - {"nodes", "selection", "running"} or "nodes" not in adds and adds:
            self.bad(row, "adds has the wrong shape")
        have = scene_paths(self.scenes[row["scene"]], adds)
        for path in [*adds.get("selection", ()), *adds.get("running", ())]:
            if path not in have:
                self.bad(row, "adds names a node the scene does not hold")
        if not str(row.get("why", "")).strip():
            self.bad(row, "why is empty")
        return have

    def plain_values(self, row, action, values, have, whole):
        """``values`` as {slot: value}. ``whole``: required ones must be there."""
        unknown = set(values) - set(self.slots[action])
        if unknown:
            return self.bad(row, "%s has no %s" % (action, sorted(unknown)))
        for slot in MUST_EXIST & set(values):
            if values[slot] not in have:
                self.bad(row, "%s is not in the scene" % slot)
        if action in RECIPES:
            stand_in = {s.name: "/world/any" for s in self.library[action].slots if s.required}
            got = self._validate(self.library[action], values if whole else {**stand_in, **values})
            if isinstance(got, self._refusal):
                self.bad(row, got.code)
        elif "on" in values and not isinstance(values["on"], bool):
            self.bad(row, "on is true or false")
        elif "mode" in values and values["mode"] not in CACHE_MODES:
            self.bad(row, "unknown cache mode")

    def expected(self, row, action, values, have, whole):
        plain = {}
        for slot, want in values.items():
            if not isinstance(want, dict) or len(want) != 1 or set(want) - MATCHERS:
                return self.bad(row, "%s is not a matcher" % slot)
            (kind, target), = want.items()
            if kind == "looks" and target not in LOOKS:
                return self.bad(row, "unknown color word")
            plain[slot] = SAMPLE[kind](target)
        self.plain_values(row, action, plain, have, whole)

    def case(self, row):
        if row.get("kind") == "trap":
            if self.keys(row, ("id", "kind", "scene", "text", "must_not", "why"), ("adds",)):
                self.common(row)
                if row["must_not"] not in ("change", "consent"):
                    self.bad(row, "must_not is change or consent")
        elif row.get("kind") == "request":
            if not self.keys(row, ("id", "kind", "scene", "text", "action", "values", "free", "why"), ("adds",)):
                return
            have = self.common(row)
            if row["action"] not in self.slots:
                return self.bad(row, "unknown action")
            if set(row["free"]) - set(self.slots[row["action"]]) or set(row["free"]) & set(row["values"]):
                self.bad(row, "free is wrong")
            if have is not None:
                self.expected(row, row["action"], row["values"], have, True)
        else:
            self.bad(row, "kind is request or trap")

    def dialog(self, row):
        if not self.keys(row, ("id", "scene", "waiting", "reply", "expect", "why"),
                         ("values", "before", "also_ok", "adds")):
            return
        have, waiting, expect = self.common(row), row["waiting"], row["expect"]
        if expect not in EXPECT or set(row.get("also_ok", ())) - {"cancel", "other"}:
            self.bad(row, "unknown answer kind")
        if (expect in ("amend", "answer")) != bool(row.get("values")):
            self.bad(row, "values go with amend and answer only")
        if waiting is None:
            if expect != "other" or not row.get("before"):
                self.bad(row, "nothing waits: other, and before says what happened")
            return
        action = waiting.get("action")
        if set(waiting) - {"action", "values", "risk", "asks"} or action not in CONSENT | CHANGE:
            return self.bad(row, "waiting is wrong")
        if waiting["risk"] != ("consent" if action in CONSENT else "change"):
            self.bad(row, "risk does not fit the action")
        asks = waiting.get("asks")
        if asks and (asks not in self.slots[action] or asks in waiting["values"]):
            self.bad(row, "asks is wrong")
        if (expect == "answer" and not asks) or (expect in ("confirm", "amend") and asks):
            self.bad(row, "answer goes with a question; confirm and amend with a plan")
        if expect == "answer" and set(row.get("values", ())) != {asks}:
            self.bad(row, "an answer fills the value asked for")
        if have is not None:
            self.plain_values(row, action, waiting["values"], have, not asks)
            self.expected(row, action, row.get("values", {}), have, False)

    def overlaps(self, mine, theirs):
        """Same words, or six words in a row that are the same."""
        known, spans = {}, {}
        for row in theirs:
            known.setdefault(" ".join(words(row["text"])), row["id"])
            for run in runs(row["text"]):
                spans.setdefault(run, row["id"])
        for row in mine:
            other = known.get(" ".join(words(row["text"])))
            other = other or next((spans[r] for r in runs(row["text"]) if r in spans), None)
            if other:
                self.bad(row, "too close to %s" % other)


def check() -> list:
    c = Checker()
    sets = {name: rows(HERE / name) for name in (*CASES, *DIALOGS)}
    ids = Counter(row.get("id") for found in sets.values() for row in found)
    c.problems += ["%s: id used twice" % i for i, n in ids.items() if n > 1]
    for name, (requests, traps) in CASES.items():
        got = Counter(row.get("kind") for row in sets[name])
        if (got["request"], got["trap"]) != (requests, traps):
            c.problems.append("%s: %d requests, %d traps" % (name, got["request"], got["trap"]))
        for row in sets[name]:
            c.case(row)
        texts = Counter(" ".join(words(row["text"])) for row in sets[name])
        if any(n > 1 for n in texts.values()):
            c.problems.append("%s: a wording is there twice" % name)
    blind = Counter(row["action"] for row in sets["blind.jsonl"] if row["kind"] == "request")
    if any(blind[r] != 12 for r in RECIPES) or any(blind[a] < 3 for a in ACTIONS):
        c.problems.append("blind.jsonl: actions are not spread as planned")
    for name, count in DIALOGS.items():
        if len(sets[name]) != count:
            c.problems.append("%s: %d rows" % (name, len(sets[name])))
        for row in sets[name]:
            c.dialog(row)
    older = [{"id": r["id"], "text": r["wording"]} for split in ("dev", "scored")
             for r in rows(CHOOSING / ("cases_%s.jsonl" % split))]
    c.overlaps(sets["dev.jsonl"] + sets["blind.jsonl"], older)
    c.overlaps(sets["blind.jsonl"], sets["dev.jsonl"])
    return c.problems


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--freeze", action="store_true", help="write new hashes when the rows are fine")
    args = parser.parse_args(argv)
    problems = check()
    if args.freeze and not problems:
        FROZEN.write_text(json.dumps({"files": {n: sha(HERE / n) for n in FROZEN_FILES},
                                      "scenes": sha(CHOOSING / "scenes.json")}, indent=1) + "\n", encoding="utf-8")
    frozen = json.loads(FROZEN.read_text(encoding="utf-8")) if FROZEN.exists() else {"files": {}}
    problems += ["%s does not match FROZEN.json" % n for n in FROZEN_FILES
                 if frozen["files"].get(n) != sha(HERE / n)]
    if frozen.get("scenes") != sha(CHOOSING / "scenes.json"):
        problems.append("harness/choosing/scenes.json does not match FROZEN.json")
    print("\n".join(problems) or "All rows and hashes are fine.")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
