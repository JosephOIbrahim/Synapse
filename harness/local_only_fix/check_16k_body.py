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

A second digest covers Local only ON: with a local_only rules file in the
sandbox, a loopback CustomProvider bound with "local-key" must keep its key
(key_withheld None), and its guarded stream sends to a fake HTTPConnection;
method, host, path, body and headers are hashed. require_access is stubbed to
"local" the same way in both trees (the bytes are measured, not the permission).

``--negative-control`` changes one roster entry in the head build only; both
digests must then print DIFFERENT (exit 0), else the check is blind (exit 1).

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
import os
if os.environ.get("LO16K_MUTATE") == "1":   # negative control: one roster entry changed
    tools = [dict(tools[0], description=str(tools[0].get("description", "")) + " (mutated)")] + list(tools[1:])
provider = CustomProvider(base_url="http://127.0.0.1:18442/v1", model="local-16k")
body = provider._request_body("local-16k", messages, tools, me._system)
payload = json.dumps(body).encode("utf-8")

# Local only ON: the same request, sent by the guarded stream to a fake
# connection that records method, host, path, body and headers, then refuses.
# require_access is stubbed to "local" identically in both trees: the bytes are
# measured here, not the permission (tests cover that).
import http.client
rules = Path(os.environ["LO16K_RULES"])
rules.parent.mkdir(parents=True, exist_ok=True)
rules.write_text(json.dumps({"version": 1, "mode": "local_only", "approved_models": []}), encoding="utf-8")
os.environ["SYNAPSE_MODEL_POLICY"] = str(rules)
from synapse import model_access as ma
from synapse.panel import connections as cn
if ma.load_policy().mode != "local_only":
    sys.exit("the Local only rules file was not read")
lo = CustomProvider(base_url="http://127.0.0.1:18442/v1", model="local-16k")
bound = cn.bind_provider(lo, key="local-key")
if getattr(bound, "key_withheld", None) is not None or lo.resolve_key() != "local-key":
    sys.exit("Local only withheld the key of a service on this machine")
sent = []

class FakeConnection:
    def __init__(self, host, *a, **k):
        self.host = host

    def request(self, method, path, body=None, headers=None):
        if path.endswith("/chat/completions"):
            text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else (body or "")
            sent.append({"method": method, "host": self.host, "path": path, "body": text,
                         "headers": {str(k): str(v) for k, v in dict(headers or {}).items()}})
        raise OSError("16k check: recorded, nothing is sent")

    def close(self):
        pass

http.client.HTTPConnection = FakeConnection
http.client.HTTPSConnection = FakeConnection
ma.require_access = lambda *a, **k: "local"
try:
    lo.stream(messages=messages, tools=tools, system=me._system, api_key="local-key",
              emit_token=lambda _t: None, should_abort=lambda: False)
except Exception:
    pass
if not sent:
    sys.exit("Local only: the stream built no chat request")
wire = json.dumps(sent[0], sort_keys=True).encode("utf-8")
print(json.dumps({"sha256": hashlib.sha256(payload).hexdigest(), "bytes": len(payload),
                  "tools": len(tools), "system_chars": len(me._system),
                  "lo_sha256": hashlib.sha256(wire).hexdigest(), "lo_bytes": len(wire),
                  "lo_header_names": sorted(sent[0]["headers"]), "lo_requests": len(sent),
                  "synapse": str(Path(synapse.__file__).resolve())}))
'''


def build(ref, mutate=False):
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
                   PYTHONPATH=str(dest / "python"), PYTHONDONTWRITEBYTECODE="1",
                   LO16K_RULES=str(box / "rules" / "model_access.json"),
                   LO16K_MUTATE="1" if mutate else "0")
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
    parser.add_argument("--negative-control", action="store_true",
                        help="change one roster entry in the head build; must print DIFFERENT")
    args = parser.parse_args()
    results = {}
    for label, ref in (("base", args.base), ("head", args.head)):
        sha = subprocess.run(["git", "-C", str(REPO), "rev-parse", ref], check=True,
                             capture_output=True, text=True).stdout.strip()
        body, error = build(sha, mutate=args.negative_control and label == "head")
        if body is None:
            print("%s %s: body could not be built\n%s" % (label, sha[:8], error))
            return 2
        results[label] = body
        print("%s %s  body sha256 %s  %d bytes  %d tools  system %d chars" % (
            label, sha[:8], body["sha256"], body["bytes"], body["tools"], body["system_chars"]))
        print("%s %s  Local only wire sha256 %s  %d bytes  headers %s  requests %d" % (
            label, sha[:8], body["lo_sha256"], body["lo_bytes"],
            ",".join(body["lo_header_names"]), body["lo_requests"]))
    same = results["base"]["sha256"] == results["head"]["sha256"]
    same_wire = results["base"]["lo_sha256"] == results["head"]["lo_sha256"]
    print("16k body: %s" % ("BYTE-IDENTICAL" if same else "DIFFERENT"))
    print("16k Local only body+headers: %s" % ("BYTE-IDENTICAL" if same_wire else "DIFFERENT"))
    if args.negative_control:
        blind = same or same_wire
        print("negative control: %s" % ("BLIND (the check cannot see a change)" if blind
                                         else "OK (both digests moved)"))
        return 1 if blind else 0
    return 0 if same and same_wire else 1


if __name__ == "__main__":
    sys.exit(main())
