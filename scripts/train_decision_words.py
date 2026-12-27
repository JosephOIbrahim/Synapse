"""Weigh the words of plain statements: is something being settled? Writes prompts/decision_words.py.

Run: python scripts/train_decision_words.py [--check]. ``--check`` trains on all but one set of
lines, scores that one, and writes nothing. The lines are tests/data/decisions/lines.json, all
invented, and the typed lines of tests/data/prompts, which settle nothing. Needs numpy; the
panel, which only reads the weights, does not."""
import json
import sys
from collections import Counter
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

from synapse.prompts import decisions as D  # noqa: E402

OUT = ROOT / "python" / "synapse" / "prompts" / "decision_words.py"
HEAD = '''"""How much each word, pair of words and word ending says that a statement settles something.

Written by scripts/train_decision_words.py. Read by prompts/decisions.py, for lines that its
own marks leave open. Don't edit by hand.
"""
BIAS = %r
WEIGHTS = {
%s}
'''


def lines():
    """``({set name: [(text, settles something)]}, [typed lines that settle nothing])``."""
    sets = {}
    for row in json.loads((ROOT / "tests/data/decisions/lines.json").read_text(encoding="utf-8")):
        if row["label"] in ("SAVE", "NOT") and D.is_statement(row["text"]) and not (    # a correction is told apart by what came before it
                row["label"] == "NOT" and row.get("after_edit") and D.corrects(row["text"], True)):
            sets.setdefault(row["set"], []).append((row["text"], row["label"] == "SAVE"))
    typed = set()
    for path in (ROOT / "tests/data/prompts").iterdir():
        for raw in path.read_text(encoding="utf-8").splitlines():
            row = json.loads(raw) if path.suffix == ".jsonl" and raw.strip() else raw.strip()
            found = [row.get(k) for k in ("line", "text", "prompt", "typed", "ask")] if isinstance(row, dict) else [row]
            typed.update(t for t in found if isinstance(t, str) and t and t[0] != "#")
    return sets, sorted(t for t in typed if D.is_statement(t) and not D.by_marks(t).kind)


def train(data, strength=0.2, steps=400):
    marks = [D.word_marks(text) for text, _ in data]
    seen = Counter(m for found in marks for m in found)
    index = {m: i for i, m in enumerate(sorted(m for m, n in seen.items() if n > 1))}
    x = np.zeros((len(data), len(index) + 1))
    x[:, -1] = 1
    for i, found in enumerate(marks):
        known = [index[m] for m in found if m in index]
        x[i, known] = len(known) ** -.5 if known else 0
    y = np.array([float(label) for _, label in data])
    w = np.zeros(x.shape[1])
    first, second = np.zeros_like(w), np.zeros_like(w)
    for t in range(1, steps + 1):
        slope = (x.T @ (1 / (1 + np.exp(-x @ w)) - y) + strength * np.r_[w[:-1], 0]) / len(y)
        first, second = .9 * first + .1 * slope, .999 * second + .001 * slope ** 2
        w -= .1 * (first / (1 - .9 ** t)) / (np.sqrt(second / (1 - .999 ** t)) + 1e-8)
    return {m: round(float(w[i]), 2) for m, i in index.items()}, round(float(w[-1]), 2)


def check(sets, typed):
    for name, held in sets.items():
        weights, bias = train([row for other, rows in sets.items() if other != name for row in rows] + [(t, False) for t in typed[::2]])
        left = [(text, label, D.settles(text, weights, bias)) for text, label in held]
        print(name, {"missed by the marks, now asked": "%d of %d" % (
                         sum(p > D.ASK_ABOVE for t, s, p in left if s and not D.by_marks(t).kind), sum(s and not D.by_marks(t).kind for t, s, _ in left)),
                     "asked for nothing": "%d of %d" % (
                         sum(p > D.ASK_ABOVE for t, s, p in left if not s and not D.by_marks(t).kind), sum(not s for _, s, _ in left)),
                     "typed lines asked about": "%d of %d" % (sum(D.settles(t, weights, bias) > D.ASK_ABOVE for t in typed[1::2]), len(typed[1::2]))})


def main():
    sets, typed = lines()
    if "--check" in sys.argv:
        return check(sets, typed)
    weights, bias = train([row for rows in sets.values() for row in rows] + [(t, False) for t in typed])
    rows, line = [], "   "
    for mark, weight in sorted(weights.items()):
        item = " %s: %s," % (json.dumps(mark), weight)
        if len(line) + len(item) > 160:
            rows.append(line)
            line = "   "
        line += item
    OUT.write_text(HEAD % (bias, "\n".join(rows + [line, ""])), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
