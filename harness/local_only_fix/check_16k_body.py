"""Is the 16k request body byte-identical between two commits?

    C:/Python314/python.exe -B harness/local_only_fix/check_16k_body.py [--base 91c74eef] [--head HEAD]

The body is the one a local llama.cpp server with a 16,384-token window gets:
the worker's roster fit for that window (_fit_roster_to_window, compiled from
claude_worker.py source as tests/test_small_system_prompt.py does), the system
prompt that fit leaves, a fixed three-message conversation through
neutral_endings, and CustomProvider._request_body for a loopback endpoint.
No request is sent; nothing touches a model server.

Each commit is copied with ``git archive <ref> -- python`` into a temp dir and
the body is built there in a child process whose environment has no SYNAPSE_*,
PYTHON* or sampling variables, and HOME, USERPROFILE, SYNAPSE_DATA_DIR and
SYNAPSE_USAGE_LEDGER in the temp dir. The child checks that ``synapse``
imports from its copy.

Prints both sha256 digests and byte counts. Exit 0 when identical, 1 when not,
2 when a body could not be built (including a fit that left the roster or the
system prompt at full size). Determinism control: ``--head 91c74eef`` compares
the tip with itself and must print BYTE-IDENTICAL.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]

BUILD = r'''
import ast, hashlib, json, sys, types
from pathlib import Path
from unittest.mock import Mock
root = Path.cwd().resolve()
import synapse
if not Path(synapse.__file__).resolve().is_relative_to(root):
    sys.exit("synapse imports from %s, not %s" % (synapse.__file__, root))
from synapse.panel import system_prompt as sp
from synapse.panel.tool_bridge import get_anthropic_tools_for_worker
from synapse.panel.providers.custom_provider import CustomProvider
try:
    from synapse.panel.history_view import neutral_endings
except ImportError:
    neutral_endings = lambda messages: messages
source = root / "python/synapse/panel/claude_worker.py"
tree = ast.parse(source.read_text(encoding="utf-8"))
found = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "_fit_roster_to_window"]
keep = [n for n in tree.body if isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "")
        in ("_NOT_LOADED_SOURCE", "_SHORT_ROSTER_NOTE")]
assert len(found) == 1, "fit function not found"
ns = {"logger": Mock(), "json": json, "_window_too_small": lambda *a: None,
      "__package__": "synapse.panel", "__name__": "synapse.panel.claude_worker"}
exec(compile(ast.Module(body=keep + found, type_ignores=[]), str(source), "exec"), ns)
ctx = {"network": "/stage", "selection": [], "frame": 1, "hip": "a.hip"}
me = types.SimpleNamespace(_system=sp.build_system_prompt(ctx), _provider=types.SimpleNamespace(
    context_window=lambda: 16384, context_window_source=lambda: "reported"))
roster = get_anthropic_tools_for_worker()
tools = ns["_fit_roster_to_window"](me, roster)
# The fit swallows its own errors and returns the roster unchanged; then both
# trees would match without a 16k body. Refuse that.
if not 0 < len(tools) < len(roster):
    sys.exit("the roster was not fitted to 16k (%d of %d tools)" % (len(tools), len(roster)))
from synapse.panel.system_prompt_small import build_small_system_prompt
if not me._system.startswith(build_small_system_prompt()):
    sys.exit("the small system prompt was not selected at 16k")
messages = neutral_endings([
    {"role": "user", "content": "Build a sphere in /obj and light it with one key light."},
    {"role": "assistant", "content": [
        {"type": "text", "text": "Building the sphere first."},
        {"type": "tool_use", "id": "toolu_16k_1", "name": "houdini_create_node",
         "input": {"parent": "/obj", "type": "geo", "name": "sphere1"}}]},
    {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": "toolu_16k_1", "content": "{\"path\": \"/obj/sphere1\"}"}]},
])
provider = CustomProvider(base_url="http://127.0.0.1:18442/v1", model="local-16k")
body = provider._request_body("local-16k", messages, tools, me._system)
payload = json.dumps(body).encode("utf-8")
print(json.dumps({"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload),
                  "tools": len(tools), "system_chars": len(me._system),
                  "synapse": str(Path(synapse.__file__).resolve())}))
'''


def build(ref):
    dest = Path(tempfile.mkdtemp(prefix="lo-16k-"))
    try:
        raw = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", ref, "--", "python"],
                             check=True, capture_output=True).stdout
        with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
            tar.extractall(dest, filter="data")
        box = dest / "_sandbox"
        for sub in ("home", "data", "usage"):
            (box / sub).mkdir(parents=True, exist_ok=True)
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("SYNAPSE_", "PYTHON", "GIT_"))
               and "TEMPERATURE" not in k.upper() and "SEED" not in k.upper()}
        env.update(HOME=str(box / "home"), USERPROFILE=str(box / "home"),
                   SYNAPSE_DATA_DIR=str(box / "data"),
                   SYNAPSE_USAGE_LEDGER=str(box / "usage" / "turns.jsonl"),
                   PYTHONPATH=str(dest / "python"), PYTHONDONTWRITEBYTECODE="1")
        proc = subprocess.run([sys.executable, "-B", "-c", BUILD], cwd=dest, env=env,
                              capture_output=True, text=True, timeout=300)
        if proc.returncode != 0:
            return None, (proc.stderr or proc.stdout)[-3000:]
        return json.loads(proc.stdout.strip().splitlines()[-1]), None
    finally:
        shutil.rmtree(dest, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--base", default="91c74eef", help="pinned tip (default 91c74eef)")
    parser.add_argument("--head", default="HEAD", help="commit under test (default HEAD)")
    args = parser.parse_args()
    results = {}
    for label, ref in (("base", args.base), ("head", args.head)):
        sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", ref], check=True,
                             capture_output=True, text=True).stdout.strip()
        body, error = build(sha)
        if body is None:
            print("%s %s: body could not be built\n%s" % (label, sha[:8], error))
            return 2
        results[label] = body
        print("%s %s  sha256 %s  %d bytes  %d tools  system %d chars" % (
            label, sha[:8], body["sha256"], body["bytes"], body["tools"], body["system_chars"]))
    same = results["base"]["sha256"] == results["head"]["sha256"]
    print("16k body: %s" % ("BYTE-IDENTICAL" if same else "DIFFERENT"))
    return 0 if same else 1


if __name__ == "__main__":
    sys.exit(main())
