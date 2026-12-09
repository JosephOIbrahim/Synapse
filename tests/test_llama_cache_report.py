"""scripts/latency/llama_cache_report.py reads a llama.cpp server log.

The lines below are the shape of the 12-09 log (llama-18442-...log): one
cold request, one cache hit, one prefix miss at 8,040 tokens.
"""
import importlib.util
from pathlib import Path

_LOG = """\
0.19.418.470 I srv    load_model: initializing, n_slots = 1, n_ctx_slot = 16384, kv_unified = 'false'
53.05.412.882 I slot launch_slot_: id  0 | task 0 | processing task, is_child = 0
53.16.461.072 I slot print_timing: id  0 | task 0 | prompt eval time =   10492.61 ms /  9750 tokens (    1.08 ms per token,   929.23 tokens per second)
53.16.461.079 I slot print_timing: id  0 | task 0 |        eval time =     555.41 ms /    42 tokens (   13.55 ms per token,    73.82 tokens per second)
53.16.461.485 I slot      release: id  0 | task 0 | stop processing: n_tokens = 9791, truncated = 0
53.16.621.496 I slot       select: id  0 | task -1 | selected slot by LCP similarity, f_sim_best = 0.981 (> 0.100 thold), f_keep = 1.000
53.16.622.396 I slot launch_slot_: id  0 | task 52 | processing task, is_child = 0
53.18.954.760 I slot print_timing: id  0 | task 52 | prompt eval time =     373.10 ms /   188 tokens (    1.98 ms per token,   503.89 tokens per second)
53.18.954.770 I slot print_timing: id  0 | task 52 |        eval time =    1959.24 ms /   150 tokens (   13.15 ms per token,    76.05 tokens per second)
53.18.955.081 I slot      release: id  0 | task 52 | stop processing: n_tokens = 10128, truncated = 0
53.30.583.336 I slot       select: id  0 | task -1 | selected slot by LCP similarity, f_sim_best = 0.695 (> 0.100 thold), f_keep = 0.800
53.30.584.237 I slot launch_slot_: id  0 | task 769 | processing task, is_child = 0
53.38.353.647 I slot print_timing: id  0 | task 769 | prompt eval time =    3300.20 ms /  4142 tokens (    0.80 ms per token,  1255.08 tokens per second)
53.38.353.652 I slot print_timing: id  0 | task 769 |        eval time =    4469.19 ms /   347 tokens (   12.92 ms per token,    77.42 tokens per second)
53.38.354.041 I slot      release: id  0 | task 769 | stop processing: n_tokens = 12529, truncated = 0
"""


def _module():
    path = Path(__file__).parents[1] / "scripts/latency/llama_cache_report.py"
    spec = importlib.util.spec_from_file_location("llama_cache_report", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_requests_and_the_miss_are_read():
    m = _module()
    requests = m.parse(_LOG.splitlines())
    assert [r["task"] for r in requests] == ["0", "52", "769"]
    cold, hit, miss = requests
    assert cold["full_reread"] and cold["prompt_tokens_read"] == 9750
    assert not hit["broken"] and hit["prompt_tokens_read"] == 188
    assert miss["broken"] and miss["lcp"] == round(0.8 * 10128)
    # 12,529 - 347 generated = 12,182 prompt tokens; 10,128 were cached before,
    # so a stable prefix reads 2,054. It read 4,142: 2,088 avoidable.
    assert miss["avoidable_tokens"] == 4142 - (12182 - 10128)
    s = m.summarize(requests)
    assert (s["requests"], s["f_keep_1"], s["f_keep_lt_1"], s["full_rereads"]) == (3, 1, 2, 1)
    assert s["lcp_buckets_of_broken"]["4096-8191"] == 1          # 8,102: the miss
    assert s["lcp_buckets_of_broken"]["0-255"] == 1               # the cold request
    assert s["prompt_eval_s"] == round((10492.61 + 373.10 + 3300.20) / 1000, 1)
    assert s["generation_s"] == round((555.41 + 1959.24 + 4469.19) / 1000, 1)
    assert s["avoidable_prompt_s"] == round(2088 * 3300.20 / 4142 / 1000, 1)


def test_the_time_window_is_in_the_log_s_own_stamps():
    m = _module()
    assert m.stamp_seconds("53.16") == 53 * 60 + 16
    assert m.stamp_seconds("53.16.461") == 53 * 60 + 16.461
    requests = m.parse(_LOG.splitlines(), since=m.stamp_seconds("53.16.5"), until=None)
    assert [r["task"] for r in requests] == ["52", "769"]
    requests = m.parse(_LOG.splitlines(), since=None, until=m.stamp_seconds("53.20"))
    assert [r["task"] for r in requests] == ["0", "52"]


def test_the_cli_prints_a_summary(tmp_path, capsys):
    m = _module()
    log = tmp_path / "server.log"
    log.write_text(_LOG, encoding="utf-8")
    assert m.main([str(log)]) == 0
    out = capsys.readouterr().out
    assert "f_keep_lt_1" in out and "avoidable_prompt_s" in out
