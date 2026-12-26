"""Every finding says what it rests on, and only what a Houdini has shown is called proven."""
import ast
import re
from pathlib import Path

from synapse.dive import measured

DIVE = Path(measured.__file__).parent
LINES = {m.group(1): m.group(0) for m in re.finditer(r"(?m)^- \[([A-Z]\d+)-[^\]]+\].*$",
                                                     (Path(__file__).parent / "ASSUMPTIONS.md").read_text(encoding="utf-8"))}


def _calls():
    for path in sorted(DIVE.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call):
                name = getattr(node.func, "id", getattr(node.func, "attr", ""))
                if name in ("found", "_found"):
                    yield f"{path.name}:{node.lineno}", node


def test_every_finding_names_its_ground():
    calls = list(_calls())
    assert len(calls) > 40
    assert not [where for where, call in calls if "ground" not in {k.arg for k in call.keywords}]


def test_every_ground_is_one_of_the_three_kinds():
    ids = {n.value for path in DIVE.glob("*.py") for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
           if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.fullmatch(r"[A-Z]\d\d", n.value)}
    assert {"W03", "W32", "M11", "M17", "M18"} <= ids
    assert not ids - set(LINES)


def test_a_rule_counts_as_measured_only_with_a_line_and_a_measurement():
    assert not measured.MEASURED - set(LINES)
    assert measured.holds(measured.READ) and measured.holds(measured.MEANS)
    assert not any(map(measured.holds, ("W19", "W32", "M17", "", "nonsense")))
