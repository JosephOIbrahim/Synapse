"""Score sight/shot.py against scenes and a key made by someone else.

    python exam.py FOLDER [--out FILE] [--verbose]

FOLDER holds key.json and scenes/<id>.usda. Needs OpenUSD and NumPy. See PASS_MARK.md.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "python"))

from pxr import Usd  # noqa: E402

from synapse.sight import shot  # noqa: E402


def states(got, want) -> bool:
    """Whether the facts read from a scene hold this one from the key."""
    fact = want["fact"]
    things = {t.path: t for t in got.things}
    lights = {light.path: light for light in got.lights}
    thing, light = things.get(want.get("object")), lights.get(want.get("light"))
    return bool({
        "objects": lambda: set(things) == set(want["list"]),
        "no_object": lambda: not things,
        "no_camera": lambda: not got.cameras,
        "no_light": lambda: not lights,
        "no_material": lambda: thing and thing.material == shot.BARE,
        "broken_material": lambda: thing and thing.material == shot.BROKEN,
        "clipped": lambda: thing and thing.view == shot.CLIPPED,
        "not_in_view": lambda: thing and thing.view == shot.OUT,
        "sees_nothing": lambda: got.camera and any(c.name == "sees_nothing" for c in shot.checks(got)),
        "light_misses": lambda: light and light.misses,
        "light_aims": lambda: light and light.aims == want["object"],
        "light_in_front": lambda: light and want["object"] in light.in_front,
        "stand_in": lambda: (want["object"], want["how"]) in got.stand_ins,
    }[fact]())


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()
    key = json.loads((args.folder / "key.json").read_text(encoding="utf-8"))
    counts, wrong, unsure, slowest = defaultdict(Counter), [], [], (0.0, "")
    for name, entry in key.items():
        stage = Usd.Stage.Open(str(args.folder / "scenes" / f"{name}.usda"))
        for path in entry.get("unload", ()):
            stage.GetPrimAtPath(path).Unload()
        got = shot.read(stage, entry.get("camera", ""), seconds=30)
        missed = ["could not read: " + got.why] if got.why else [w for w in entry["expect"] if not states(got, w)]
        found = shot.checks(got)
        extra = []
        if entry["group"] in ("good", "large"):
            named = {w.get("object") or w.get("light") for w in entry["expect"]}
            extra = [[c.name, dict(c.facts)] for c in found if c.answer == "fault"
                     and (c.facts.get("object") or c.facts.get("light")) not in named]
            unsure += [[name, c.name, dict(c.facts)] for c in found if c.answer == "unsure"]
        right = not missed and not extra
        counts[entry["group"]]["right" if right else "wrong"] += 1
        slowest = max(slowest, (got.took_ms, name))
        if not right:
            wrong.append({"scene": name, "group": entry["group"], "missed": missed, "false": extra})
            print(f"WRONG {name}: missed {missed}, false {extra}")
            if args.verbose:
                print("     ", got)
    for group, count in counts.items():
        print(f"{'pass' if not count['wrong'] else 'FAIL'}  {group}: {count['right']} of {sum(count.values())}")
    print(f"      could not tell, on good scenes: {len(unsure)}  {unsure}")
    print(f"      slowest: {slowest[1]}, {slowest[0]:.0f} ms")
    print("FAILED" if wrong else "PASSED")
    if args.out:
        args.out.write_text(json.dumps({"passed": not wrong, "counts": {k: dict(v) for k, v in counts.items()},
                                        "wrong": wrong, "could_not_tell": unsure, "slowest": slowest}, indent=2) + "\n", encoding="utf-8")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
