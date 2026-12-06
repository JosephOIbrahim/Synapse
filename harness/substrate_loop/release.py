"""Closing release step - Joe's standing rule for a repo the loop changed.

    python harness/substrate_loop/loop.py release --run <run dir name>            # plan only
    python harness/substrate_loop/loop.py release --run <run dir name> --execute  # do it

"For every repo that gets updated the following gets updated as well: tags,
mermaid diagrams, ADHD-friendly README, git release, git push." (Joe,
2026-12-05.) Once per RUN that kept at least one change, never per commit and
never for a run that kept nothing.

Which repos: only a target whose targets.json entry carries a "release" block
(Moneta, Hanish, Octavius: straight to main, Joe 2026-12-05 "Straight").
SALUS and the SALUS-Moneta shim stay branch-only. SYNAPSE releases through
its own ritual at Gate C, never from here.

What --execute does, in order; any refusal stops it with nothing pushed after:

  1. fetch; the run's base must still be the tip of origin/<branch> (main
     moved -> refuse: no rebase, no merge, no force)
  2. the scorecard check passed (the caller says so with --scorecard-ok and
     the before/after it compared; nothing is pushed without it)
  3. a release worktree at the run's last kept commit; bump the version by
     the repo's convention; README gets its ADHD-friendly head block and an
     import-graph mermaid diagram (created if missing, refreshed between
     markers, human text never rewritten); RELEASE_NOTES.md gets the run's
     changes with the metric before and after. One release commit.
  4. the target's own gates on the release worktree
  5. tag the current origin/<branch> pre-selfimprove-<date>-<n> and push it
  6. push the commits (fast-forward only) and the annotated vX.Y.Z tag
  7. gh release create, notes from step 3
  8. one line per kept commit in runs/review_log.tsv

Never: force push, history rewrite, --no-verify, a push to a repo without a
"release" block. A hook or branch protection that refuses a push is reported,
never worked around.
"""
from __future__ import annotations

import ast
import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path


class ReleaseRefused(RuntimeError):
    pass


def default_run(cmd, cwd=None, check=True) -> str:
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    if check and p.returncode != 0:
        raise ReleaseRefused(f"{' '.join(map(str, cmd[:4]))} failed: {(p.stderr or p.stdout).strip()[-500:]}")
    return p.stdout.strip()


# ---------------------------------------------------------------- versions

SEMVER = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")


def parse(v: str) -> tuple[int, int, int] | None:
    m = SEMVER.match(v.strip())
    return tuple(int(x) for x in m.groups()) if m else None


def bump(v: tuple[int, int, int], part: str = "patch") -> tuple[int, int, int]:
    major, minor, patch = v
    if part == "major":
        return major + 1, 0, 0
    if part == "minor":
        return major, minor + 1, 0
    return major, minor, patch + 1


def fmt(v) -> str:
    return ".".join(map(str, v))


def pyproject_version(text: str) -> str | None:
    m = re.search(r'(?m)^\[project\][^\[]*?^version\s*=\s*"([^"]+)"', text, re.DOTALL)
    return m.group(1) if m else None


def set_pyproject_version(text: str, new: str) -> str:
    return re.sub(r'(?m)(^\[project\][^\[]*?^version\s*=\s*")[^"]+(")', rf"\g<1>{new}\g<2>", text,
                  count=1, flags=re.DOTALL)


def next_version(tags: list[str], pyproject_text: str | None, mode: str, part: str) -> str:
    """mode 'pyproject': bump the [project] version; it must not trail the newest tag.
    mode 'tag': bump the newest stable vX.Y.Z tag (Octavius keeps pyproject at 0.0.0)."""
    newest = max((p for p in (parse(t) for t in tags) if p), default=None)
    if mode == "pyproject":
        cur = parse(pyproject_version(pyproject_text or "") or "")
        if cur is None:
            raise ReleaseRefused("version mode is 'pyproject' but [project] version is missing or not X.Y.Z")
        if newest and newest > cur:
            raise ReleaseRefused(f"pyproject says {fmt(cur)} but tag v{fmt(newest)} is newer - fix the repo first")
        return fmt(bump(cur, part))
    if newest is None:
        raise ReleaseRefused("version mode is 'tag' but the repo has no vX.Y.Z tag")
    return fmt(bump(newest, part))


# ---------------------------------------------------------------- docs

def upsert_block(text: str, name: str, body: str, after_heading: bool = True) -> str:
    """Replace the text between this tool's markers, or insert it once. Human text stays."""
    start, end = f"<!-- selfimprove:{name}:start -->", f"<!-- selfimprove:{name}:end -->"
    block = f"{start}\n{body.strip()}\n{end}"
    if start in text and end in text:
        return re.sub(re.escape(start) + r".*?" + re.escape(end), lambda _: block, text, count=1,
                      flags=re.DOTALL)
    if after_heading:
        m = re.search(r"(?m)^# .*\n", text)
        if m:
            return text[:m.end()] + "\n" + block + "\n" + text[m.end():]
    return (text.rstrip() + "\n\n" if text.strip() else "") + block + "\n"


def import_graph(repo: Path, package: str) -> list[tuple[str, str]]:
    """Edges between a package's own top-level modules, read from the code with ast."""
    root = next((p for p in (repo / "src" / package, repo / package) if p.is_dir()), None)
    if root is None:
        return []
    mods = {p.stem if p.name != "__init__.py" else "__init__": p for p in root.glob("*.py")}
    mods.update({d.name: d for d in root.iterdir() if d.is_dir() and (d / "__init__.py").exists()})
    edges = set()
    for name, path in mods.items():
        files = [path] if path.is_file() else list(path.rglob("*.py"))
        for f in files:
            try:
                tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                targets = []
                if isinstance(node, ast.ImportFrom):
                    if node.level and node.module:
                        targets.append(node.module.split(".")[0])
                    elif node.level:
                        targets += [a.name.split(".")[0] for a in node.names]
                    elif node.module and node.module.split(".")[0] == package:
                        parts = node.module.split(".")
                        targets.append(parts[1] if len(parts) > 1 else node.names[0].name)
                elif isinstance(node, ast.Import):
                    for a in node.names:
                        parts = a.name.split(".")
                        if parts[0] == package and len(parts) > 1:
                            targets.append(parts[1])
                for t in targets:
                    if t in mods and t != name and name != "__init__":
                        edges.add((name, t))
    return sorted(edges)


def mermaid(package: str, edges) -> str:
    lines = ["```mermaid", "flowchart LR"]
    if not edges:
        lines.append(f"  {package}[{package}]")
    for a, b in edges:
        lines.append(f"  {a} --> {b}")
    lines.append("```")
    return "\n".join(lines)


def readme_head(name: str, description: str, version: str, metric_line: str) -> str:
    return "\n".join([
        f"**What it is:** {description or name}", "",
        "**Run it:**", "",
        "```", "pip install -e .", "python -m pytest -q", "```", "",
        "**What you'll see:** every test passes and the summary line ends in `passed`.", "",
        f"**Latest release:** v{version}. {metric_line}",
    ])


def release_notes(name, version, run_state, commits, metric_kind, today) -> str:
    lines = [f"## {name} v{version} ({today})", "",
             f"**From the substrate loop**, mission `{run_state['mission']}`, run `{run_state.get('run_dir', '?')}`.", "",
             f"**Metric:** {metric_kind} {run_state.get('baseline')} -> {run_state.get('best')}.", "",
             "**Changes** (one commit each, every one passed every gate and moved the number):", ""]
    lines += [f"- `{sha[:10]}` {subject}" for sha, subject in commits] or ["- (none)"]
    lines += ["", "Each change can be reverted on its own. Nothing was force-pushed.", ""]
    return "\n".join(lines)


# ---------------------------------------------------------------- the step

def plan(target_name: str, target: dict, run_dir: Path) -> dict:
    """What a release would do for this run, or ReleaseRefused saying why not."""
    rel = target.get("release")
    if target_name == "synapse":
        raise ReleaseRefused("SYNAPSE releases through its own ritual when Joe lands a change at Gate C, never here")
    if not rel:
        raise ReleaseRefused(f"{target_name} is branch-only (no 'release' block in targets.json): no release")
    state_file = run_dir / "state.json"
    if not state_file.exists():
        raise ReleaseRefused(f"no state.json in {run_dir}")
    state = json.loads(state_file.read_text(encoding="utf-8"))
    if (state.get("status") or "") != "DONE":
        raise ReleaseRefused(f"run is {state.get('status')}, not DONE")
    if int(state.get("kept") or 0) < 1:
        raise ReleaseRefused("the run kept nothing: no release")
    state["run_dir"] = run_dir.name
    return {"target": target_name, "repo": target["repo"], "branch": rel.get("branch", "main"),
            "version_mode": rel.get("version", "pyproject"), "bump": rel.get("bump", "patch"),
            "package": rel.get("package", target.get("import_name", target_name)),
            "state": state}


def execute(p: dict, *, gates_ok, scorecard_ok: bool, scorecard_note: str, runs_dir: Path,
            run=default_run, today: str | None = None) -> dict:
    """Carry out a plan. gates_ok(worktree) -> (bool, detail)."""
    if not scorecard_ok:
        raise ReleaseRefused("no scorecard check: run harness/scorecard/run.py before and after and "
                             "pass --scorecard-ok with what it compared")
    repo, branch, st = p["repo"], p["branch"], p["state"]
    today = today or datetime.now(timezone.utc).strftime("%Y%m%d")
    run(["git", "-C", repo, "fetch", "origin", "--tags"])
    remote_tip = run(["git", "-C", repo, "rev-parse", f"origin/{branch}"])
    if st["base"] != remote_tip:
        raise ReleaseRefused(f"origin/{branch} is {remote_tip[:10]}, the run started from {st['base'][:10]}; "
                             "main moved or the run was not cut from it. No rebase, no merge, no force: re-run from main")
    head = run(["git", "-C", repo, "rev-parse", st["branch"]])
    commits = [ln.split(" ", 1) for ln in
               run(["git", "-C", repo, "log", "--reverse", "--format=%H %s", f"{st['base']}..{head}"]).splitlines()
               if ln.strip()]
    if not commits:
        raise ReleaseRefused("the run's branch has no commits past its base")

    wt = runs_dir / f"release_{p['target']}_{today}"
    if wt.exists():
        raise ReleaseRefused(f"{wt} exists - a release for this target is already in progress today")
    rel_branch = f"selfimprove-release/{p['target']}/{today}"
    run(["git", "-C", repo, "worktree", "add", "-b", rel_branch, str(wt), head])
    tags = run(["git", "-C", repo, "tag", "--list", "v*"]).split()
    pyp = wt / "pyproject.toml"
    pyp_text = pyp.read_text(encoding="utf-8") if pyp.exists() else None
    version = next_version(tags, pyp_text, p["version_mode"], p["bump"])
    if f"v{version}" in tags:
        raise ReleaseRefused(f"tag v{version} already exists")
    if p["version_mode"] == "pyproject":
        pyp.write_text(set_pyproject_version(pyp_text, version), encoding="utf-8")

    description = ""
    if pyp_text:
        m = re.search(r'(?m)^description\s*=\s*"([^"]+)"', pyp_text)
        description = m.group(1) if m else ""
    metric_line = (f"Substrate loop, {len(commits)} kept change(s): {p['state'].get('metric_kind', 'metric')} "
                   f"{st.get('baseline')} -> {st.get('best')}.")
    readme = wt / "README.md"
    text = readme.read_text(encoding="utf-8") if readme.exists() else f"# {p['target'].title()}\n"
    text = upsert_block(text, "head", readme_head(p["target"].title(), description, version, metric_line))
    text = upsert_block(text, "diagram", "**How the modules connect** (generated from the imports):\n\n"
                        + mermaid(p["package"], import_graph(wt, p["package"])), after_heading=False)
    readme.write_text(text, encoding="utf-8")
    notes = release_notes(p["target"].title(), version, st, commits, p["state"].get("metric_kind", "metric"), today)
    rn = wt / "RELEASE_NOTES.md"
    old = rn.read_text(encoding="utf-8") if rn.exists() else ""
    rn.write_text(notes + ("\n---\n\n" + old if old else ""), encoding="utf-8")
    run(["git", "-C", str(wt), "add", "-A"])
    run(["git", "-C", str(wt), "commit", "-q", "-m",
         f"release: v{version}\n\nREADME head block, module diagram and release notes for the substrate "
         f"loop run {st['run_dir']} ({len(commits)} kept change(s))."])

    ok, detail = gates_ok(str(wt))
    if not ok:
        raise ReleaseRefused(f"the repo's own gates fail on the release commit: {detail}")

    existing = run(["git", "-C", repo, "tag", "--list", f"pre-selfimprove-{today}-*"]).split()
    pre = f"pre-selfimprove-{today}-{len(existing) + 1}"
    run(["git", "-C", repo, "tag", pre, remote_tip])
    run(["git", "-C", repo, "push", "origin", f"refs/tags/{pre}"])
    release_head = run(["git", "-C", str(wt), "rev-parse", "HEAD"])
    run(["git", "-C", str(wt), "push", "origin", f"HEAD:refs/heads/{branch}"])  # fast-forward or refused
    run(["git", "-C", str(wt), "tag", "-a", f"v{version}", "-m", f"v{version}"])
    run(["git", "-C", str(wt), "push", "origin", f"refs/tags/v{version}"])
    notes_file = runs_dir / f"release_notes_{p['target']}_v{version}.md"
    notes_file.write_text(notes, encoding="utf-8")
    url = run(["gh", "release", "create", f"v{version}", "--title", f"v{version}", "--notes-file",
               str(notes_file), "--verify-tag"], cwd=str(wt))

    log = runs_dir / "review_log.tsv"
    if not log.exists():
        log.write_text("utc\trepo\tcommit\tmetric\tbefore\tafter\trelease\tpre_tag\tscorecard\n", encoding="utf-8")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    with log.open("a", encoding="utf-8") as f:
        for sha, _subject in commits:
            f.write("\t".join([stamp, p["target"], sha[:12], p["state"].get("metric_kind", "metric"),
                               str(st.get("baseline")), str(st.get("best")), f"v{version}", pre,
                               scorecard_note.replace("\t", " ")]) + "\n")
    return {"version": version, "tag": f"v{version}", "pre_tag": pre, "release_commit": release_head,
            "pushed": [c[0] for c in commits] + [release_head], "release_url": url, "worktree": str(wt)}
