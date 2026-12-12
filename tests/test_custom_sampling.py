"""Opt-in sampling for the custom (llama.cpp) endpoint (ML report item 2).

Unset env sends nothing, so the server keeps its launch values; set values
are sent as numbers; bad values are ignored, never sent. /props parsing reads
what the server actually samples with. Qt-free, hou-free, network-free."""
from synapse.panel.providers import custom_provider as cp
from synapse.panel.providers.custom_provider import CustomProvider
from synapse.panel.providers.nemotron_provider import NemotronProvider


def _prov():
    return CustomProvider(base_url="http://127.0.0.1:18442", model="m", max_tokens=4096)


def test_unset_sends_nothing(monkeypatch):
    monkeypatch.delenv(cp.TEMPERATURE_ENV, raising=False)
    monkeypatch.delenv(cp.SEED_ENV, raising=False)
    assert _prov()._sampling_params() == {}


def test_set_values_are_sent(monkeypatch):
    monkeypatch.setenv(cp.TEMPERATURE_ENV, "0")
    monkeypatch.setenv(cp.SEED_ENV, "42")
    assert _prov()._sampling_params() == {"temperature": 0.0, "seed": 42}


def test_bad_values_are_ignored(monkeypatch):
    monkeypatch.setenv(cp.TEMPERATURE_ENV, "hot")
    monkeypatch.setenv(cp.SEED_ENV, "4.2")
    assert _prov()._sampling_params() == {}
    monkeypatch.setenv(cp.TEMPERATURE_ENV, "7")
    assert _prov()._sampling_params() == {}


def test_nemotron_sends_no_sampling():
    assert NemotronProvider(model="x", max_tokens=8)._sampling_params() == {}


def test_props_sampling_parses_both_shapes():
    flat = {"default_generation_settings": {"temperature": 0.8, "seed": -1, "n_ctx": 16384}}
    nested = {"default_generation_settings": {"n_ctx": 16384,
                                              "params": {"temperature": 0.6, "seed": 7, "top_k": 20}}}
    assert cp._parse_props_sampling(flat) == {"temperature": 0.8, "seed": -1}
    assert cp._parse_props_sampling(nested) == {"temperature": 0.6, "seed": 7, "top_k": 20}
    assert cp._parse_props_sampling({"default_generation_settings": {"temperature": True}}) is None
    assert cp._parse_props_sampling(None) is None


def test_server_sampling_remote_is_none():
    p = CustomProvider(base_url="https://example.invalid", model="m", max_tokens=8)
    assert p.server_sampling() is None


def test_body_carries_sampling(monkeypatch):
    """The request body stream() sends includes the configured fields, and
    nothing else changes in it."""
    monkeypatch.setenv(cp.TEMPERATURE_ENV, "0.2")
    monkeypatch.setenv(cp.SEED_ENV, "42")
    body = _prov()._request_body("m", [{"role": "user", "content": "hi"}], [], "s")
    assert body["temperature"] == 0.2 and body["seed"] == 42
    assert body["max_tokens"] == 4096 and body["stream"] is True
    monkeypatch.delenv(cp.TEMPERATURE_ENV)
    monkeypatch.delenv(cp.SEED_ENV)
    body = _prov()._request_body("m", [{"role": "user", "content": "hi"}], [], "s")
    assert "temperature" not in body and "seed" not in body


# -- llama.cpp timings (ML report item 2) ------------------------------------

def test_llamacpp_timings_land_on_last_timings():
    import json
    from synapse.panel.providers.nemotron_provider import _TIMING_FIELDS

    class _Resp:
        def __init__(self, data):
            self._buf = data

        def read(self, n=4096):
            chunk, self._buf = self._buf[:n], self._buf[n:]
            return chunk

    final = {"choices": [{"delta": {}, "finish_reason": "stop"}],
             "timings": {"prompt_n": 37, "cache_n": 10450, "prompt_ms": 812.5,
                         "predicted_n": 12, "predicted_ms": 400.0, "other": "x"}}
    lines = ["data: " + json.dumps({"choices": [{"delta": {"content": "ok"}}]}), "",
             "data: " + json.dumps(final), "", "data: [DONE]", ""]
    p = _prov()
    p._parse_sse_stream(_Resp(("\n".join(lines) + "\n").encode()), lambda t: None, lambda: False)
    assert p.last_timings == {"prompt_n": 37, "cache_n": 10450, "prompt_ms": 812.5,
                              "predicted_n": 12, "predicted_ms": 400.0}
    assert set(p.last_timings) <= set(_TIMING_FIELDS)


def test_no_timings_is_none():
    import json

    class _Resp:
        def __init__(self, data):
            self._buf = data

        def read(self, n=4096):
            chunk, self._buf = self._buf[:n], self._buf[n:]
            return chunk

    lines = ["data: " + json.dumps({"choices": [{"delta": {"content": "ok"}, "finish_reason": "stop"}]}),
             "", "data: [DONE]", ""]
    p = _prov()
    p._parse_sse_stream(_Resp(("\n".join(lines) + "\n").encode()), lambda t: None, lambda: False)
    assert p.last_timings is None


def test_ledger_seed_of_record_is_the_seed_sent():
    """12-12 audit: the ledger read the server default (4294967295) as the
    seed on every row. The seed of record is what the request sent."""
    from synapse.panel.sampling_ledger import sampling_record
    rec = sampling_record({"temperature": 0.6, "seed": 42},
                          {"temperature": 0.6, "seed": 4294967295}, 4096, 1024)
    assert rec["seed"] == 42 and rec["seed_source"] == "sent"
    assert rec["server_defaults"]["seed"] == 4294967295 and "server" not in rec
    rec = sampling_record({}, {"temperature": 0.8, "seed": 4294967295}, 4096, 1024)
    assert rec["seed"] is None and rec["seed_source"] == "server_default"
    assert rec["temperature"] == 0.8 and rec["temperature_source"] == "server_default"
    rec = sampling_record(None, None, None, 1024)
    assert rec["seed"] is None and rec["temperature"] is None and rec["temperature_source"] is None
