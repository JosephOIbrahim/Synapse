"""harness/probes/shot_facts_probe.py runs in Houdini only, so a changed product call
would break it unseen."""
import ast
import inspect
from pathlib import Path

from synapse.sight import live

PROBE = Path(__file__).resolve().parents[1] / "harness" / "probes" / "shot_facts_probe.py"


def test_the_probe_calls_the_scene_read_as_it_is_now():
    calls = [n for n in ast.walk(ast.parse(PROBE.read_text(encoding="utf-8")))
             if isinstance(n, ast.Call) and ast.unparse(n.func) == "live._read"]
    assert len(calls) == 4
    for call in calls:
        inspect.signature(live._read).bind(*call.args, **{k.arg: k.value for k in call.keywords})
