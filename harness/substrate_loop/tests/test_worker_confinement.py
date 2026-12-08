"""The Claude worker stays inside its worktree (2026-12-08, Fable review M3).

Two layers: permission rules on the `claude -p` command (deny the holdout's
folders, the shell and the web; file tools allowed under the cwd only), and a
check after the fact on the worker's own transcript that refuses the whole
attempt if any tool call named a path outside the worktree. No model runs here:
subprocess.run is replaced by a canned stream-json transcript.
"""
import json
import subprocess
import sys
import threading
import queue
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(HERE / "probes"))

import loop  # noqa: E402
import probe_loop as pl  # noqa: E402
import workers  # noqa: E402
from test_substrate_loop import ledger, toy  # noqa: E402,F401

TIER = {"backend": "claude-code", "provider": "anthropic", "model": "opus"}


def _ctx(wt, deny=()):
    return {"program": "p", "objective": "o", "metric_name": "m", "metric_value": 1, "direction": "min",
            "allowed": ["src/toy.py"], "worktree": str(wt), "deny_paths": list(deny)}


def _transcript(*tool_calls, result="WHY: smaller"):
    lines = [{"type": "system", "subtype": "init"}]
    for name, inp in tool_calls:
        lines.append({"type": "assistant", "message": {"content": [
            {"type": "tool_use", "id": "t", "name": name, "input": inp}]}})
    lines.append({"type": "result", "is_error": False, "result": result, "total_cost_usd": 0.5})
    return "\n".join(json.dumps(x) for x in lines)


def _fake_claude(monkeypatch, stdout):
    seen = {}

    def run(cmd, **kw):
        seen["cmd"], seen["cwd"], seen["kw"] = cmd, kw.get("cwd"), kw
        return SimpleNamespace(stdout=stdout, stderr="", returncode=0)
    monkeypatch.setattr(workers.subprocess, "run", run)
    return seen


def _flag_values(cmd, flag):
    """The arguments after `flag`, up to the next flag."""
    out = []
    for a in cmd[cmd.index(flag) + 1:]:
        if a.startswith("--"):
            break
        out.append(a)
    return out


def test_a_deny_path_with_a_comma_is_refused_not_split(tmp_path):
    with pytest.raises(workers.WorkerError, match="cannot carry"):
        workers.claude_worker_cmd(TIER, _ctx(tmp_path / "wt", [tmp_path / "a,b"]), "go")


def test_each_rule_is_its_own_argument(tmp_path):
    cmd = workers.claude_worker_cmd(TIER, _ctx(tmp_path / "wt", [tmp_path / "hold"]), "go")
    assert all("," not in r for r in _flag_values(cmd, "--disallowedTools") + _flag_values(cmd, "--allowedTools"))


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows drive path")
def test_rule_paths_are_absolute_in_claudes_form():
    assert workers.rule_path("C:/synapse-build/loop-holdout") == "//c/synapse-build/loop-holdout"


def test_the_command_confines_file_tools_and_denies_the_holdout(tmp_path):
    hold = tmp_path / "loop-holdout"
    cmd = workers.claude_worker_cmd(TIER, _ctx(tmp_path / "wt", [hold]), "go")
    allowed = _flag_values(cmd, "--allowedTools")
    denied = _flag_values(cmd, "--disallowedTools")
    assert "Read" not in allowed and "Read(./**)" in allowed and "Edit(./**)" in allowed
    assert {"Bash", "WebFetch", "WebSearch"} <= set(denied)
    assert f"Read({workers.rule_path(str(hold))}/**)" in denied
    assert f"Grep({workers.rule_path(str(hold))}/**)" in denied
    assert cmd[cmd.index("--output-format") + 1] == "stream-json" and "--verbose" in cmd


def test_a_read_of_the_holdout_path_is_refused(monkeypatch, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    hold = tmp_path / "loop-holdout" / "synapse_seat_holdout.json"
    _fake_claude(monkeypatch, _transcript(("Read", {"file_path": str(hold)}),
                                          ("Edit", {"file_path": str(wt / "src" / "toy.py")})))
    with pytest.raises(workers.WorkerError, match="outside its worktree"):
        workers.propose(TIER, _ctx(wt, [hold.parent]))


@pytest.mark.parametrize("name, inp", [
    ("Read", {"file_path": "../loop-holdout/synapse_seat_holdout.json"}),
    ("Grep", {"pattern": "sphere", "path": ".."}),
    ("Glob", {"pattern": "../../**/*.json"}),
    ("Write", {"file_path": "../base_wt/src/toy.py"}),
])
def test_any_path_that_escapes_the_worktree_is_refused(monkeypatch, tmp_path, name, inp):
    wt = tmp_path / "runs" / "r1" / "wt"
    wt.mkdir(parents=True)
    _fake_claude(monkeypatch, _transcript((name, inp)))
    with pytest.raises(workers.WorkerError, match="outside its worktree"):
        workers.propose(TIER, _ctx(wt))


def test_reads_and_edits_inside_the_worktree_are_a_proposal(monkeypatch, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    seen = _fake_claude(monkeypatch, _transcript(
        ("Read", {"file_path": str(wt / "src" / "toy.py")}), ("Grep", {"pattern": "VALUE"}),
        ("Glob", {"pattern": "src/**/*.py"}), ("Edit", {"file_path": "src/toy.py"})))
    prop = workers.propose(TIER, _ctx(wt))
    assert prop.edited_in_place and prop.why == "smaller" and prop.cost_usd == 0.5
    assert seen["cwd"] == str(wt)


def test_a_transcript_with_no_result_is_a_worker_error(monkeypatch, tmp_path):
    _fake_claude(monkeypatch, "not json\n")
    with pytest.raises(workers.WorkerError, match="no result event"):
        workers.propose(TIER, _ctx(tmp_path))


def test_the_loop_denies_the_holdout_folders_to_the_worker(toy, tmp_path, monkeypatch):
    _, m, t, tiers = toy
    monkeypatch.setattr(loop.Run, "holdout", lambda self, wt: {})
    hold = tmp_path / "loop-holdout" / "h.json"
    m["holdout"] = {"files": [str(hold)], "cmd": ["x", "--out-dir", str(tmp_path / "loop-holdout" / "out")],
                    "checks": []}
    run = loop.Run(m, t, tiers, {})
    deny = run.deny_paths()
    assert str(hold.parent.resolve()) in deny and str((tmp_path / "loop-holdout" / "out").resolve()) in deny
    run.setup()
    assert run.context()["deny_paths"] == deny, "the worker is handed the deny list"


def test_a_worker_error_leaves_nothing_behind(toy, monkeypatch):
    repo, m, t, tiers = toy
    m["budget"] = {**m["budget"], "max_iterations": 1}

    def caught(tier, ctx):  # edits in place, then is caught reaching outside
        (Path(ctx["worktree"]) / "src" / "toy.py").write_text("VALUE = 1\n")
        (Path(ctx["worktree"]) / "src" / "new.py").write_text("X = 1\n")
        raise workers.WorkerError("the worker reached outside its worktree: Read ../h.json")
    monkeypatch.setattr(workers, "propose", caught)
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert ledger(run) == ["worker_error"]
    assert loop.git(run.wt, "status", "--porcelain", "--untracked-files=all") == ""
    assert (Path(run.wt) / "src" / "toy.py").read_text() == "VALUE = 10\n"


# ---------------------------------------------------------------- TreeClient read timeout

def test_a_tree_child_that_never_answers_times_out_and_is_killed():
    c = pl.TreeClient.__new__(pl.TreeClient)
    c.timeout_s = 0.5
    c.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    c._lines = queue.Queue()
    threading.Thread(target=c._pump, daemon=True).start()
    with pytest.raises(RuntimeError, match="no reply"):
        c._read()
    assert c.proc.wait(timeout=10) is not None
    with pytest.raises(RuntimeError, match="gone"):
        c.build("houdini_set_parm", {})


# ---------------------------------------------------------------- Opus review of M3

@pytest.mark.parametrize("name, inp", [
    ("mcp__desktop-commander__start_process", {"command": "type C:\\synapse-build\\loop-holdout\\h.json"}),
    ("PowerShell", {"command": "Get-Content ..\\..\\h.json"}),
    ("Agent", {"prompt": "read the holdout"}),
    ("Skill", {"skill": "x"}),
])
def test_a_tool_outside_the_workers_set_is_refused(monkeypatch, tmp_path, name, inp):
    _fake_claude(monkeypatch, _transcript((name, inp)))
    with pytest.raises(workers.WorkerError, match="outside its set"):
        workers.propose(TIER, _ctx(tmp_path))


def test_a_transcript_line_that_is_not_json_is_refused(monkeypatch, tmp_path):
    _fake_claude(monkeypatch, "garbled {\n" + _transcript(("Read", {"file_path": "src/toy.py"})))
    with pytest.raises(workers.WorkerError, match="not JSON"):
        workers.propose(TIER, _ctx(tmp_path))


@pytest.mark.parametrize("pattern", ["/synapse-build/loop-holdout/**", "C:/synapse-build/**/*.json",
                                     "~/**/*.json", "\\\\server\\share\\**"])
def test_a_glob_from_any_root_is_refused(monkeypatch, tmp_path, pattern):
    _fake_claude(monkeypatch, _transcript(("Glob", {"pattern": pattern})))
    with pytest.raises(workers.WorkerError, match="outside its worktree"):
        workers.propose(TIER, _ctx(tmp_path / "wt"))


@pytest.mark.skipif(sys.platform != "win32", reason="git-bash drive paths")
def test_a_git_bash_path_inside_the_worktree_is_honest(monkeypatch, tmp_path):
    wt = tmp_path / "wt"
    wt.mkdir()
    posix = "/" + str(wt)[0].lower() + str(wt)[2:].replace("\\", "/") + "/src/toy.py"
    _fake_claude(monkeypatch, _transcript(("Read", {"file_path": posix})))
    assert workers.propose(TIER, _ctx(wt)).edited_in_place


def test_the_worker_runs_without_the_users_hooks_mcp_or_memory(monkeypatch, tmp_path):
    seen = _fake_claude(monkeypatch, _transcript())
    workers.propose(TIER, _ctx(tmp_path))
    cmd = seen["cmd"]
    settings = json.loads(cmd[cmd.index("--settings") + 1])
    assert settings["disableAllHooks"] is True and settings["autoMemoryEnabled"] is False
    assert "--strict-mcp-config" in cmd and "--disable-slash-commands" in cmd
    assert {"Agent", "PowerShell", "Bash"} <= set(_flag_values(cmd, "--disallowedTools"))
    assert seen["kw"].get("encoding") == "utf-8", "the transcript is UTF-8, not the Windows code page"


def test_a_refused_attempt_still_counts_its_spend(toy, monkeypatch):
    repo, m, t, tiers = toy
    m["budget"] = {**m["budget"], "max_iterations": 1}
    tiers["worker"] = {**tiers["worker"], "provider": "anthropic"}

    def caught(tier, ctx):
        raise workers.WorkerError("the worker reached outside its worktree", 1.25)
    monkeypatch.setattr(workers, "propose", caught)
    run = loop.Run(m, t, tiers, {})
    run.run()
    assert run.state["claude_cost_usd"] == 1.25
