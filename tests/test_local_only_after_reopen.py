"""Local only while the panel's modules are half loaded.

Opening the panel again runs the .pypanel script, which unloads every synapse.panel module except connections.
connections then still holds the transport of a module that is no longer loaded, and the providers package has
lost its children. No request may leave this machine in that state, nor when a module fails to load at all.
Each case runs in a Python of its own, with every way to a socket reported instead of opened.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

CHILD = r'''
import http.client, json, re, socket, sys
from pathlib import Path

state, script = sys.argv[1], sys.argv[2]
left = []


class Stopped(Exception):
    pass


def leave(where):
    left.append(str(where))
    raise Stopped("a request left")


socket.socket.connect = lambda self, address: leave(address)
socket.create_connection = lambda address, *a, **k: leave(address)
socket.getaddrinfo = lambda host, *a, **k: leave(host)

from synapse.panel import connections as cn
from synapse.panel.providers import anthropic_provider, catalog, gemini_provider, metadata_probes, nemotron_provider, ollama_provider, probe

if state != "whole":
    source = re.search(r"<script><!\[CDATA\[(.*?)\]\]></script>", Path(script).read_text(encoding="utf-8"), re.S).group(1)
    exec(compile(source, "synapse_panel.pypanel", "exec"), {})
    providers = sys.modules.get("synapse.panel.providers")
    assert "synapse.panel.connections" in sys.modules
    assert "synapse.panel.providers.metadata_probes" not in sys.modules
    assert not hasattr(providers, "metadata_probes")
if state == "no transport":
    sys.modules["synapse.panel.providers.metadata_probes"] = None
if state == "no rules":
    sys.modules["synapse.model_access"] = None

tried, said = [], {}


def attempt(name, call):
    tried.append(name)
    try:
        said[name] = repr(call())
    except BaseException as exc:
        said[name] = "%s: %s" % (type(exc).__name__, exc)


CLOUD = [("claude", "m", "https://api.anthropic.com/v1/messages"),
         ("gemini", "m", "https://generativelanguage.googleapis.com/v1beta/models"),
         ("nemotron", "m", "https://integrate.api.nvidia.com/v1/chat/completions"),
         ("custom", "m", "https://llm.example.com/v1/chat/completions"),
         ("ollama", "m", "http://10.0.0.5:11434/v1/chat/completions")]
for row in CLOUD:
    attempt("check " + row[0], lambda: cn.check_connection(cn.ConnectionSpec(*row), "sk-secret"))
attempt("list ollama", lambda: cn.list_ollama_models(CLOUD[-1][2]))
attempt("request", lambda: cn.request_json(CLOUD[0][2], "/v1/models"))


def stream(module, name):
    import importlib
    provider = getattr(importlib.import_module("synapse.panel.providers." + module), name)(model="m", max_tokens=4)
    return provider.stream(messages=[{"role": "user", "content": "hi"}], tools=[], system="", api_key="sk-secret",
                           emit_token=lambda t: None, should_abort=lambda: False)


for module, name in (("anthropic_provider", "AnthropicProvider"), ("gemini_provider", "GeminiProvider"),
                     ("nemotron_provider", "NemotronProvider"), ("ollama_provider", "OllamaProvider")):
    attempt("stream " + module, lambda: stream(module, name))


def window():
    from synapse.panel.providers.gemini_provider import GeminiProvider
    provider = GeminiProvider(model="gemini-3.5-flash", max_tokens=4)
    provider.resolve_key = lambda: "sk-secret"
    return provider._context_facts()


def probed():
    from synapse.panel.providers import probe
    return probe._request("https", "api.anthropic.com", "/v1/models", headers={"x-api-key": "sk-secret"})


attempt("gemini window", window)
attempt("probe", probed)
print(json.dumps({"left": left, "tried": tried, "said": said}))
'''


def _run(tmp_path, state, mode):
    rules = tmp_path / "model_access.json"
    rules.write_text(json.dumps({"version": 1, "mode": mode, "approved_models": []}), encoding="utf-8")
    env = dict(os.environ, SYNAPSE_MODEL_POLICY=str(rules), SYNAPSE_PANEL_SETTINGS=str(tmp_path / "panel.json"),
               OLLAMA_HOST="http://10.0.0.5:11434", SYNAPSE_ROOT=str(ROOT), QT_QPA_PLATFORM="offscreen",
               PYTHONPATH=os.pathsep.join([str(ROOT / "python"), str(ROOT), os.environ.get("PYTHONPATH", "")]))
    done = subprocess.run([sys.executable, "-c", CHILD, state, str(ROOT / "houdini/python_panels/synapse_panel.pypanel")],
                          env=env, cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return json.loads(done.stdout.splitlines()[-1])


@pytest.mark.parametrize("state", ["whole", "reopened", "no transport", "no rules"])
def test_nothing_leaves_under_local_only(tmp_path, state):
    got = _run(tmp_path, state, "local_only")
    assert got["left"] == [], got["said"]
    assert len(got["tried"]) == 13
    if state in ("whole", "reopened"):
        assert "Local only is on, so SYNAPSE did not contact api.anthropic.com." in got["said"]["check claude"]


def test_the_same_calls_do_leave_with_local_only_off(tmp_path):
    """Otherwise the test above would pass on calls that never try. Eight of the 13: the four turns ask for
    permission first, and a key is never sent to a remote address without HTTPS."""
    for state in ("whole", "reopened"):
        got = _run(tmp_path, state, "ask")
        assert len(got["left"]) == 8, got["said"]
