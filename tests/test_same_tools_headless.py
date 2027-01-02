"""A turn without a window (the checks on a real model) gets the tools and the prompt the panel's own turn gets, fitted once."""
import pytest

from synapse.panel import turn_tools


class Small:
    id, model, model_identity = "custom", "small", "small"

    def context_window(self): return 16384
    def context_window_source(self): return "reported"
    def resolve_key(self): return "x"
    def key_error_message(self): return "no key"


@pytest.mark.parametrize("line", ["add a softbox on the left", "one more camera on the vase", "70mm on shot_cam", "make the rock rougher", "what light is there?",
                                  "set up a three-point light rig", "tidy up the network", "brass on the vase and a warm sun"])
def test_one_fit_and_the_same_list(monkeypatch, line):
    from synapse.panel import claude_worker as cw
    from synapse.panel.system_prompt import build_system_prompt
    seen, fits, real = [], [], turn_tools.fit
    monkeypatch.setattr(turn_tools, "fit", lambda *a: fits.append(1) or real(*a))
    monkeypatch.setattr(cw.ClaudeWorker, "_conversation_loop", lambda self, key: seen.append(self))
    monkeypatch.setattr(cw.ClaudeWorker, "_say_if_silent", lambda self: None)
    monkeypatch.setattr("synapse.panel.connections.provider_spec", lambda provider: type("S", (), {"endpoint": "http://127.0.0.1:1/v1"})())
    monkeypatch.setattr("synapse.model_access.local_only_refusal", lambda endpoint: "")
    prompt = build_system_prompt({"network": "/stage"})
    cw.run_turn_blocking(line, system_prompt=prompt, provider=Small())
    assert len(fits) == 1
    worker = cw.ClaudeWorker([{"role": "user", "content": line}], system_prompt=prompt, provider=Small())
    worker.run()
    assert len(fits) == 2 and len(seen) == 2
    headless, panel = seen
    assert [t["name"] for t in headless._tools] == [t["name"] for t in panel._tools] and headless._tools == panel._tools
    assert headless._system == panel._system and 0 < len(panel._tools) < 60
