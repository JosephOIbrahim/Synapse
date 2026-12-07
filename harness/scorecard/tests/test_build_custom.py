"""The build part can score the model the seat actually uses: an OpenAI-compatible
server (llama.cpp) behind the panel's Custom engine (2026-12-07). Pure python:
the server is a canned HTTP fake, no Houdini, no synapse import.

    python -m pytest harness/scorecard/tests -q
"""
import io
import json
import os
import sys
import urllib.request
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[0] / "substrate_loop"))
os.environ["SCORECARD_FIXTURES"] = "public"

import metrics  # noqa: E402
import probe_build as pb  # noqa: E402
import run  # noqa: E402

REPLY = {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [
    {"id": "c1", "function": {"name": "houdini_create_node", "arguments": "{\"type\": \"camera\"}"}}]}}],
    "timings": {"prompt_n": 900, "cache_n": 4000, "prompt_ms": 300.0, "predicted_n": 40, "predicted_ms": 800.0},
    "usage": {"prompt_tokens": 4900, "completion_tokens": 40}}


@pytest.fixture
def server(monkeypatch):
    sent = []

    def fake_urlopen(req, timeout=None):
        sent.append((req.full_url, json.loads(req.data.decode())))
        return io.BytesIO(json.dumps(REPLY).encode())
    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(pb, "custom_max_tokens", lambda: 1536)
    return sent


def test_custom_chat_posts_where_the_seat_does_with_its_cap(server):
    calls, text, timing, assistant = pb.custom_chat("http://127.0.0.1:18442/", "seat", "sys",
                                                    [{"role": "user", "content": "add a camera"}], [{"x": 1}])
    url, body = server[-1]
    assert url == "http://127.0.0.1:18442/v1/chat/completions"
    assert body["max_tokens"] == 1536 and body["messages"][0] == {"role": "system", "content": "sys"}
    assert "temperature" not in body and "seed" not in body, "the server's own sampling stands"
    assert calls == [("houdini_create_node", {"type": "camera"}, "c1")]
    assert timing["prompt_s"] == 0.3 and timing["gen_s"] == 0.8 and timing["gen_tokens"] == 40
    assert assistant["tool_calls"][0]["id"] == "c1"


def test_the_build_part_hands_the_endpoint_to_the_probe(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(run, "hython_env", lambda args, tmp: ("hython", {}))

    def child(cmd, out, timeout, env=None):
        seen["cmd"] = cmd
        return {"rows": []}, ""
    monkeypatch.setattr(run, "run_child", child)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    args = type("A", (), {"split": "evolve", "model": "seat", "no_model": False, "timeout": 60,
                          "build_provider": "custom", "endpoint": "http://127.0.0.1:18442"})()
    run.part_build(args, "C:/tree", tmp_path, True, "")
    cmd = seen["cmd"]
    assert cmd[cmd.index("--provider") + 1] == "custom"
    assert cmd[cmd.index("--endpoint") + 1] == "http://127.0.0.1:18442"


def test_ollama_stays_the_default_build_provider(monkeypatch, tmp_path):
    seen = {}
    monkeypatch.setattr(run, "hython_env", lambda args, tmp: ("hython", {}))

    def child(cmd, out, timeout, env=None):
        seen["cmd"] = cmd
        return {"rows": []}, ""
    monkeypatch.setattr(run, "run_child", child)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    args = type("A", (), {"split": "evolve", "model": "m", "no_model": False, "timeout": 60,
                          "build_provider": "ollama", "endpoint": ""})()
    run.part_build(args, "C:/tree", tmp_path, True, "")
    assert seen["cmd"][seen["cmd"].index("--provider") + 1] == "ollama" and "--endpoint" not in seen["cmd"]


def test_custom_without_an_endpoint_is_refused():
    with pytest.raises(SystemExit):
        run.main(["--repo", ".", "--split", "evolve", "--model", "seat", "--build-provider", "custom",
                  "--out", "x"])
    with pytest.raises(SystemExit):
        pb.main(["--repo", "x", "--model", "seat", "--provider", "custom"])


def test_the_loop_metric_passes_the_provider_through(monkeypatch, tmp_path):
    seen = {}

    def fake_run(cmd, cwd, env, timeout):
        seen["cmd"] = cmd
        return ""
    monkeypatch.setattr(metrics, "_run", fake_run)
    with pytest.raises(metrics.MetricUnreadable):  # no card written: only the command matters here
        metrics._scorecard({"model": "seat", "build_provider": "custom", "endpoint": "http://127.0.0.1:18442",
                            "parts": "build", "key": "build_pass_rate"}, str(tmp_path), {}, 60)
    cmd = seen["cmd"]
    assert cmd[cmd.index("--build-provider") + 1] == "custom"
    assert cmd[cmd.index("--endpoint") + 1] == "http://127.0.0.1:18442"
