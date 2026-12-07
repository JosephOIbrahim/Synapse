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
  2. the release gate (check_evidence): machine evidence for THIS run - the
     stamp `loop.py evidence` writes after scoring the run's last kept commit,
     binding the run id, the target and that commit to its card and to the
     baseline card the loop scored and stored at run start. Each card must
     have imported this substrate (same git common dir) at its commit, from the
     same SYNAPSE tree, with no headline regressed. Free text, another run's
     or commit's evidence, an edited or swapped card and stale evidence are
     all refused. Only Moneta, Hanish and Octavius can ever pass.
  3. a release worktree at the run's last kept commit; bump the version by
     the repo's convention; README gets its ADHD-friendly head block and an
     import-graph mermaid diagram (created if missing, refreshed between
     markers, human text never rewritten); RELEASE_NOTES.md gets the run's
     changes with the metric before and after. One release commit.
  4. the target's own gates on the release worktree, then proof the gates
     ran on the exact commit that is pushed (clean tree, HEAD unchanged)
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
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path


class ReleaseRefused(RuntimeError):
    pass


# ---------------------------------------------------------------- the gate

#: The only repos a release can ever ship, whatever targets.json says. SALUS,
#: the SALUS-Moneta shim and SYNAPSE are refused here even if a "release"
#: block is added to them; SYNAPSE master stays behind Gate C.
RELEASABLE = frozenset({"moneta", "hanish", "octavius"})
EVIDENCE_SCHEMA = "substrate-release-evidence/v1"
CARD_SCHEMA = "synapse-scorecard/v1"
EVIDENCE_MAX_AGE = timedelta(hours=24)
#: Headline counts where a higher number is worse.
LOWER_IS_BETTER = frozenset({"roundtrip_false_recall", "false_recall", "empty_replies", "schema_tokens_8k",
                             "roundtrip_false_recall_moneta", "false_recall_moneta", "empty_replies_moneta"})
#: Wall-clock headlines are noisy run to run; more than this much slower is a regression.
LATENCY_TOLERANCE = 0.10
LATENCY_PREFIXES = ("rig_wired_s_", "rig_wall_s_")
SHA40 = re.compile(r"^[0-9a-f]{40}$")
#: Headlines that must be measured, as finite numbers, on the baseline card
#: before a target can release (decision D3, 2026-12-07). Every other numeric
#: headline the baseline measured must still not regress. A target missing
#: here cannot release at all: a thin baseline must never stand in for the scorecard.
REQUIRED_HEADLINES: dict[str, frozenset] = {
    name: frozenset({"recall_first_try_rate", "false_recall"}) for name in ("hanish", "octavius")}
#: Moneta's are the same two numbers with a scratch Moneta store behind recall
#: (harness/scorecard/probe_recall.py --backend moneta, decision 2026-12-07 16:37).
REQUIRED_HEADLINES["moneta"] = frozenset({"recall_first_try_rate_moneta", "false_recall_moneta"})
#: Which scorecard part proves a target's code ran during scoring, and which
#: headlines that part produces (decision 2026-12-07 16:37). A target releases
#: only if at least one of its required headlines comes from such a part, and
#: both cards' part recorded calls into the target module during recall. A
#: target with no entry here is never exercised by any probe, so it refuses
#: "not exercised": Hanish and Octavius, until a probe exists for each
#: (harness/substrate_loop/EXERCISE_PROBES.md).
EXERCISED_BY: dict[str, tuple[str, frozenset]] = {
    "moneta": ("recall_moneta", frozenset({"recall_first_try_rate_moneta", "false_recall_moneta"})),
}
#: Where the loop stores the baseline card it scored at run start (decision D4):
#: the caller never names a baseline.
BASELINE_CARD = "scorecard/baseline.json"
CANDIDATE_CARD = "scorecard/candidate.json"

# TODO(D2, accepted 2026-12-07 while the loop is attended): evidence is not
# signed. Anyone who can write the run folder can edit a card and recompute
# both hashes (state.json holds the baseline's). Before any unattended
# release, the gate must run the scorer itself instead of reading cards.


#: The one origin each releasable repo may push to, fetch URL and every push URL
#: alike (git applies insteadOf/pushInsteadOf before printing get-url). A remote
#: rewritten to point anywhere else refuses. The slug is what gh gets as --repo,
#: so GH_REPO or the folder's own gh default can never pick the target.
#: All three confirmed on GitHub 2026-12-07 (coordinator; Hanish is public, HEAD 26d83c49).
ORIGINS = {
    "moneta": ("JosephOIbrahim/Moneta", r"^(https://github\.com/|git@github\.com:)JosephOIbrahim/Moneta(\.git)?/?$"),
    "hanish": ("JosephOIbrahim/Hanish", r"^(https://github\.com/|git@github\.com:)JosephOIbrahim/Hanish(\.git)?/?$"),
    "octavius": ("JosephOIbrahim/Octavius",
                 r"^(https://github\.com/|git@github\.com:)JosephOIbrahim/Octavius(\.git)?/?$"),
}
#: Environment variables that would redirect git or gh away from the folder named.
_REDIRECTING_ENV = ("GH_REPO", "GH_HOST")


def clean_env() -> dict:
    """os.environ without GIT_* (GIT_DIR and GIT_WORK_TREE override -C) and without GH_REPO/GH_HOST."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_") and k.upper() not in _REDIRECTING_ENV}


def _same_path(a, b) -> bool:
    return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))


def verify_repo(name: str, repo: str, run, origins: dict | None = None) -> str:
    """The folder must be the top of its own git repo (not a Moneta folder inside SALUS
    or SYNAPSE, not a junction into one), named for the target, with origin pointing at
    the target's GitHub repo for fetch and for every push URL. Returns the gh --repo slug."""
    refuse_unreleasable(name, repo)
    origins = ORIGINS if origins is None else origins
    top = run(["git", "-C", str(repo), "rev-parse", "--show-toplevel"])
    if not _same_path(top, repo):
        raise ReleaseRefused(f"{repo} is inside the git repo at {top}, not a repo of its own: never released")
    if Path(os.path.realpath(top)).name.lower() not in RELEASABLE:
        raise ReleaseRefused(f"{repo} resolves to {top}: not Moneta, Hanish or Octavius")
    if name.lower() not in origins:
        raise ReleaseRefused(f"no pinned origin for {name}: never released")
    slug, pattern = origins[name.lower()]
    urls = (run(["git", "-C", str(repo), "remote", "get-url", "--all", "origin"]).splitlines()
            + run(["git", "-C", str(repo), "remote", "get-url", "--push", "--all", "origin"]).splitlines())
    bad = [u for u in urls if not re.match(pattern, u.strip())]
    if not urls or bad:
        raise ReleaseRefused(f"origin of {repo} is not {slug}: {bad or 'no URL'}")
    return slug


def refuse_unreleasable(name: str, repo: str) -> None:
    """Raise unless both the target name and the repo folder are Moneta, Hanish or Octavius."""
    if name == "synapse":
        raise ReleaseRefused("SYNAPSE releases through its own ritual when Joe lands a change at Gate C, never here")
    folder = Path(str(repo)).name.lower()
    if name.lower() not in RELEASABLE or folder not in RELEASABLE:
        raise ReleaseRefused(f"{name} ({repo}) is not Moneta, Hanish or Octavius: never released from here")


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _is_number(v) -> bool:
    """A finite int or float. NaN and infinity compare False with everything,
    so they would pass every rule below: they are not numbers here."""
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def headline_regressions(baseline: dict, candidate: dict) -> list[str]:
    """Every numeric headline in the baseline, judged on the candidate. Fail closed:
    a metric the candidate did not measure, or one with no rule, is a regression."""
    numeric = {k: v for k, v in (baseline or {}).items() if _is_number(v)}
    bad = [f"{k}: baseline value {v!r} is not a finite number" for k, v in sorted((baseline or {}).items())
           if isinstance(v, float) and not math.isfinite(v)]
    if not numeric:
        return bad + ["the baseline card has no numeric headline to compare"]
    for k, bv in sorted(numeric.items()):
        cv = (candidate or {}).get(k)
        rule = k.removesuffix("_moneta")  # the same number, scored with a Moneta store behind it
        if not _is_number(cv):
            bad.append(f"{k}: unmeasured on the candidate (baseline {bv})")
        elif rule.endswith("_rate"):
            if not (0 <= bv <= 1 and 0 <= cv <= 1):
                bad.append(f"{k}: a rate outside 0..1 ({bv} -> {cv})")
            elif cv < bv:
                bad.append(f"{k}: {bv} -> {cv}")
        elif k in LOWER_IS_BETTER or rule in LOWER_IS_BETTER:
            if cv > bv:
                bad.append(f"{k}: {bv} -> {cv}")
        elif rule.startswith(LATENCY_PREFIXES):
            if cv > bv * (1 + LATENCY_TOLERANCE):
                bad.append(f"{k}: {bv}s -> {cv}s (over {int(LATENCY_TOLERANCE * 100)}% slower)")
        else:
            bad.append(f"{k}: no comparison rule for this headline")
    return bad


def _load_card(path: Path) -> dict:
    try:
        card = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ReleaseRefused(f"scorecard card {path} is unreadable: {exc}")
    if not isinstance(card, dict) or card.get("schema") != CARD_SCHEMA or not isinstance(card.get("headline"), dict):
        raise ReleaseRefused(f"{path} is not a {CARD_SCHEMA} card with a headline")
    scorer = card.get("scorer")
    missing = [k for k in ("split", "model", "repo", "at", "gpu_gate") if not card.get(k)]
    if not SHA40.match(str(card.get("head") or "")):
        missing.append("head")
    if not isinstance(scorer, dict) or not scorer.get("sha256") or "fixtures" not in scorer:
        missing.append("scorer.sha256/fixtures")
    if not isinstance(card.get("parts"), dict) or not card["parts"]:
        missing.append("parts")
    if missing:
        raise ReleaseRefused(f"{path} is missing {', '.join(missing)}: not comparable, never releases")
    return card


def _model_runs(card: dict) -> int:
    """How many model-layer recall repeats the card took (recall_first_try_rate is the worst of N)."""
    return len((((card.get("parts") or {}).get("recall") or {}).get("model") or {}).get("per_run") or [])


def check_exercised(target: str, base: dict, cand: dict) -> str:
    """Both cards ran a probe that recorded calls into this target's module, the
    module the card's target block says was imported, during recall. Returns the
    part name; raises "not exercised" otherwise."""
    entry = EXERCISED_BY.get(target)
    if not entry:
        raise ReleaseRefused(f"not exercised: no scorecard probe calls into {target} yet, so no card can "
                             f"show this change moved anything (see harness/substrate_loop/EXERCISE_PROBES.md)")
    part, produces = entry
    if not (produces & REQUIRED_HEADLINES.get(target, frozenset())):
        raise ReleaseRefused(f"not exercised: none of {target}'s required headlines comes from {part}")
    for role, c in (("baseline", base), ("candidate", cand)):
        ex = ((c.get("parts") or {}).get(part) or {}).get("exercised")
        if not isinstance(ex, dict):
            raise ReleaseRefused(f"not exercised: the {role} card has no {part} record of calls into {target}")
        calls, recall = ex.get("calls"), (ex.get("calls_by_phase") or {}).get("recall")
        if not (_is_number(calls) and calls > 0 and _is_number(recall) and recall > 0):
            raise ReleaseRefused(f"not exercised: the {role} card's {part} recorded {calls!r} call(s) into "
                                 f"{target}, {recall!r} during recall")
        want = str((c.get("target") or {}).get("module_file") or "")
        if not want or not _same_path(str(ex.get("module_file") or ""), want):
            raise ReleaseRefused(f"not exercised: the {role} card's {part} called {ex.get('module_file')!r}, "
                                 f"not the scored {want!r}")
    return part


def git_common_dir(repo) -> str:
    """The repo's shared .git folder: the same for the repo and every worktree of it."""
    return default_run(["git", "-C", str(repo), "rev-parse", "--path-format=absolute", "--git-common-dir"])


def _bind_cards(base: dict, cand: dict, *, name: str, repo, commit: str, base_commit: str) -> None:
    """Each card must have imported the substrate being released (its "target" block,
    written by harness/scorecard/run.py) at the commit it stands for: the baseline at
    the run's base, the candidate at the run's last kept commit. Same repo means the
    same git common dir, since the loop scores inside its own worktree. Both cards must
    come from the same SYNAPSE tree, or a SYNAPSE change would be credited to the substrate."""
    common = git_common_dir(repo)
    for role, c, want in (("candidate", cand, commit), ("baseline", base, base_commit)):
        t = c.get("target")
        if not isinstance(t, dict):
            raise ReleaseRefused(f"the {role} card names no target: it never measured this repo's code")
        if t.get("name") != name:
            raise ReleaseRefused(f"the {role} card scored target {t.get('name')!r}, not {name!r}")
        if t.get("head") != want:
            raise ReleaseRefused(f"the {role} card scored {str(t.get('head'))[:12]}, not the {role} commit "
                                 f"{want[:12]}: it never measured this repo's code")
        if not _same_path(t.get("git_common_dir") or "", common):
            raise ReleaseRefused(f"the {role} card scored the repo at {t.get('repo')}, not {repo}")
        if not str(t.get("module_file") or "") or not Path(t["module_file"]).resolve().is_relative_to(
                Path(str(t.get("repo"))).resolve()):
            raise ReleaseRefused(f"the {role} card imported {t.get('module_file')!r}, not the scored checkout")
    if base.get("head") != cand.get("head"):
        raise ReleaseRefused(f"the cards were scored by different SYNAPSE trees ({str(base.get('head'))[:10]} vs "
                             f"{str(cand.get('head'))[:10]}): a SYNAPSE change is not the substrate's")


def _parse_at(value) -> datetime:
    try:
        return datetime.strptime(str(value), "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        raise ReleaseRefused(f"timestamp {value!r} is not YYYY-MM-DDTHH:MM:SSZ")


def stored_baseline(run_dir: Path, state: dict) -> Path:
    """The baseline card the loop scored at run start, unchanged since (D4)."""
    base = run_dir / BASELINE_CARD
    want = state.get("baseline_card_sha256")
    if not want or not base.is_file():
        raise ReleaseRefused("the run has no baseline card from its start: only a run that scored its base "
                             "(a target with a 'release' block) can release")
    if sha256_file(base) != want:
        raise ReleaseRefused(f"{BASELINE_CARD} changed after the loop stored it (sha256 mismatch)")
    return base


def write_evidence(run_dir: Path, commit: str, candidate_card: Path,
                   now: datetime | None = None, *, repo) -> Path:
    """Stamp this run's evidence: the candidate card (copied into the run folder) and
    the baseline the loop stored at run start, bound to the run id, target and the
    run's last kept commit. The caller never chooses the baseline."""
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    if not SHA40.match(commit or ""):
        raise ReleaseRefused(f"candidate commit {commit!r} is not a full SHA")
    if state.get("last_kept") != commit:
        raise ReleaseRefused(f"the run branch tip {commit[:12]} is not the run's last kept commit "
                             f"{str(state.get('last_kept'))[:12]}: something was committed after the run")
    base = stored_baseline(run_dir, state)
    if Path(candidate_card).resolve() == base.resolve():
        raise ReleaseRefused("the same card cannot be both the baseline and the candidate")
    cand_card, base_card = _load_card(candidate_card), _load_card(base)
    _bind_cards(base_card, cand_card, name=state["target"], repo=repo, commit=commit,
                base_commit=state.get("base") or "")
    cand = run_dir / CANDIDATE_CARD
    cand.parent.mkdir(exist_ok=True)
    if Path(candidate_card).resolve() != cand.resolve():
        shutil.copyfile(candidate_card, cand)
    at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")
    evidence = {"schema": EVIDENCE_SCHEMA, "run": run_dir.name, "target": state["target"], "commit": commit,
                "candidate_card": {"path": CANDIDATE_CARD, "sha256": sha256_file(cand)},
                "baseline_card": {"path": BASELINE_CARD, "sha256": sha256_file(base)},
                "at": at}
    out = run_dir / "release_evidence.json"
    out.write_text(json.dumps(evidence, indent=1), encoding="utf-8")
    return out


def check_evidence(path, *, run_dir: Path, target: str, commit: str, repo, base_commit: str,
                   now: datetime | None = None) -> str:
    """The release gate. Returns a one-line note of what was compared; raises otherwise."""
    if not path:
        raise ReleaseRefused("no release evidence: run `loop.py evidence` after scoring the candidate")
    try:
        ev = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ReleaseRefused(f"{path} is not machine evidence (not JSON); free text never releases")
    if not isinstance(ev, dict) or ev.get("schema") != EVIDENCE_SCHEMA:
        raise ReleaseRefused(f"{path} is not {EVIDENCE_SCHEMA} evidence")
    if ev.get("run") != run_dir.name:
        raise ReleaseRefused(f"evidence is for run {ev.get('run')!r}, not {run_dir.name!r}")
    if ev.get("target") != target:
        raise ReleaseRefused(f"evidence is for target {ev.get('target')!r}, not {target!r}")
    if not SHA40.match(str(ev.get("commit") or "")) or ev["commit"] != commit:
        raise ReleaseRefused(f"evidence scored commit {str(ev.get('commit'))[:12]!r}, "
                             f"but the candidate is {commit[:12]}")
    now = now or datetime.now(timezone.utc)
    age = now - _parse_at(ev.get("at"))
    if age > EVIDENCE_MAX_AGE or age < timedelta(minutes=-5):
        raise ReleaseRefused(f"evidence is stale or from the future ({age}); score the candidate again")
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    cards = {}
    for role, fixed in (("baseline_card", BASELINE_CARD), ("candidate_card", CANDIDATE_CARD)):
        ref = ev.get(role) or {}
        if ref.get("path") != fixed:
            raise ReleaseRefused(f"{role} must be the run's own {fixed}, not {ref.get('path')!r}")
        card_path = run_dir / fixed
        if not card_path.is_file():
            raise ReleaseRefused(f"{role} is missing from the run folder: {fixed}")
        if sha256_file(card_path) != ref.get("sha256"):
            raise ReleaseRefused(f"{role} changed after it was stamped (sha256 mismatch)")
        cards[role] = _load_card(card_path)
    stored_baseline(run_dir, state)  # and it is still the one the loop stored at run start
    base, cand = cards["baseline_card"], cards["candidate_card"]
    _bind_cards(base, cand, name=target, repo=repo, commit=commit, base_commit=base_commit)
    for key in ("split", "model", "build_provider", "endpoint"):
        if base.get(key) != cand.get(key):
            raise ReleaseRefused(f"the cards differ in {key}: {base.get(key)!r} vs {cand.get(key)!r}")
    if base["scorer"]["sha256"] != cand["scorer"]["sha256"]:
        raise ReleaseRefused("the cards came from different scorer files: not comparable")
    if base["scorer"]["fixtures"] != cand["scorer"]["fixtures"]:
        raise ReleaseRefused("the cards scored different fixture sets: not comparable")
    if sorted(base["parts"]) != sorted(cand["parts"]) or _model_runs(base) != _model_runs(cand):
        raise ReleaseRefused("the cards ran different parts or repeat counts: not comparable")
    if base.get("gpu_gate") != "clear" or cand.get("gpu_gate") != "clear":
        raise ReleaseRefused("a card was scored with the GPU parts held back (Houdini open): score it again")
    cand_age = now - _parse_at(cand.get("at"))
    if cand_age > EVIDENCE_MAX_AGE or cand_age < timedelta(minutes=-5):
        raise ReleaseRefused(f"the candidate card was scored {cand_age} ago: stale, score it again")
    if _parse_at(cand.get("at")) <= _parse_at(base.get("at")):
        raise ReleaseRefused("the candidate card is not newer than the baseline card")
    required = REQUIRED_HEADLINES.get(target)
    if not required:
        raise ReleaseRefused(f"no required headline set for {target} yet: it cannot release until one is chosen")
    thin = sorted(k for k in required if not _is_number(base["headline"].get(k)))
    if thin:
        raise ReleaseRefused(f"the baseline card is missing required headline(s) {', '.join(thin)}")
    check_exercised(target, base, cand)
    bad = headline_regressions(base["headline"], cand["headline"])
    if bad:
        raise ReleaseRefused("scorecard regressed against the stored baseline: " + "; ".join(bad))
    shown = [f"{k} {base['headline'][k]}->{cand['headline'][k]}" for k in sorted(base["headline"])
             if _is_number(base["headline"][k])]
    return f"evidence {Path(path).name} @ {commit[:10]}: " + ", ".join(shown)


def default_run(cmd, cwd=None, check=True) -> str:
    p = subprocess.run(cmd, cwd=cwd, env=clean_env(), capture_output=True, text=True, check=False)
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
    if rel and not isinstance(rel, dict):
        raise ReleaseRefused(f"{target_name}: the 'release' block in targets.json is not an object")
    if rel:
        refuse_unreleasable(target_name, target.get("repo", ""))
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


STAGES = ("prepared", "pre_tag", "push", "tag", "release", "log")


def _save(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    tmp.replace(path)


def _remote_ref(run, repo: str, ref: str) -> str:
    """The SHA origin has for ref (peeled for an annotated tag), or '' when origin has no
    such ref. ls-remote exits 0 on no match (no --exit-code), so a failure is a real one."""
    out = run(["git", "-C", repo, "ls-remote", "origin", ref, ref + "^{}"])
    rows = dict(reversed(ln.split("\t", 1)) for ln in out.splitlines() if "\t" in ln)
    return rows.get(ref + "^{}") or rows.get(ref) or ""


def _local_tag(run, repo: str, tag: str) -> str:
    return run(["git", "-C", repo, "rev-parse", "-q", "--verify", f"refs/tags/{tag}^{{commit}}"], check=False)


def _commit(run, repo: str, rev: str) -> str:
    """The commit rev names in repo, or '' if there is none."""
    return run(["git", "-C", repo, "rev-parse", "-q", "--verify", f"{rev}^{{commit}}"], check=False)


def _reachable(run, repo: str, commit: str, tip: str) -> bool:
    """commit is tip or an ancestor of it. Both must exist first, so a failed git
    command can never read as 'reachable'."""
    c, t = _commit(run, repo, commit) if commit else "", _commit(run, repo, tip) if tip else ""
    if not (c and t):
        return False
    return run(["git", "-C", repo, "merge-base", c, t], check=False) == c


def _load_state(state_path: Path) -> dict:
    if not state_path.exists():
        return {"stages": {}}
    try:
        rs = json.loads(state_path.read_text(encoding="utf-8"))
        if not isinstance(rs, dict) or not isinstance(rs.get("stages"), dict):
            raise ValueError("no stages object")
    except (OSError, ValueError) as exc:
        raise ReleaseRefused(f"{state_path} is unreadable ({exc}): look at it and fix or remove it by hand")
    return rs


def pid_alive(pid: int) -> bool:
    """Is a process with this pid running? (The same check loop.py uses.)"""
    if pid <= 0:
        return False
    if os.name == "nt":
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True, check=False).stdout
        return f'"{pid}"' in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def take_lock(lock: Path, *, break_lock: bool = False, alive=pid_alive) -> None:
    """One release attempt per run. The lock records who holds it and since when.
    --break-lock removes it only when that process is gone; an unreadable lock, or
    one whose process still runs, is never broken here."""
    record = json.dumps({"pid": os.getpid(), "started": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
    for attempt in (1, 2):
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:
                held = json.loads(lock.read_text(encoding="utf-8"))
                pid, started = int(held["pid"]), str(held.get("started", "?"))
            except (OSError, ValueError, KeyError, TypeError):
                raise ReleaseRefused(f"{lock} is unreadable: look at it and delete it by hand")
            if not break_lock or attempt == 2:
                raise ReleaseRefused(f"another release attempt (pid {pid}, since {started}) holds {lock}; "
                                     "if it crashed, retry with --break-lock")
            if alive(pid):
                raise ReleaseRefused(f"pid {pid} (since {started}) is still running: the lock stays")
            lock.unlink()
            continue
        os.write(fd, record.encode())
        os.close(fd)
        return


def execute(p: dict, *, gates_ok, evidence_path, runs_dir: Path,
            run=default_run, today: str | None = None, now: datetime | None = None,
            origins: dict | None = None, break_lock: bool = False, alive=pid_alive) -> dict:
    """Carry out a plan. gates_ok(worktree) -> (bool, detail).

    Resumable: every stage (prepared, pre_tag, push, tag, release, log) is
    written to <run>/release_state.json the moment it is done, and a retry
    skips what is done. The state file is a cursor, never proof: the push
    (the stage after which the gate is no longer asked) counts as done only
    when origin itself holds the release commit on the branch, sitting on
    the scored candidate. An existing tag or GitHub release is detected and
    checked, never recreated. Nothing is ever re-tagged or forced. One
    attempt at a time per run (release.lock).
    """
    slug = verify_repo(p["target"], p["repo"], run, origins)
    run_dir = runs_dir / p["state"]["run_dir"]
    lock = run_dir / "release.lock"
    take_lock(lock, break_lock=break_lock, alive=alive)
    try:
        return _execute(p, slug=slug, run_dir=run_dir, gates_ok=gates_ok, evidence_path=evidence_path,
                        runs_dir=runs_dir, run=run, today=today, now=now)
    finally:
        lock.unlink(missing_ok=True)


def _execute(p, *, slug, run_dir, gates_ok, evidence_path, runs_dir, run, today, now) -> dict:
    repo, branch, st = p["repo"], p["branch"], p["state"]
    state_path = run_dir / "release_state.json"
    rs = _load_state(state_path)
    done = rs["stages"]
    today = rs.get("today") or today or datetime.now(timezone.utc).strftime("%Y%m%d")
    if not re.fullmatch(r"\d{8}", str(today)):
        raise ReleaseRefused(f"release date {today!r} is not YYYYMMDD")

    try:
        run(["git", "-C", repo, "fetch", "origin", "--tags"])
    except ReleaseRefused as exc:
        raise ReleaseRefused(f"{exc} - a local tag that differs from origin's stops the fetch; compare them "
                             "by hand, nothing is re-tagged here")
    remote_tip = run(["git", "-C", repo, "rev-parse", f"origin/{branch}"])
    head = run(["git", "-C", repo, "rev-parse", st["branch"]])
    if st.get("last_kept") != head:
        raise ReleaseRefused(f"the run branch tip {head[:12]} is not the run's last kept commit "
                             f"{str(st.get('last_kept'))[:12]}: something was committed after the run")
    prepared = bool(done.get("prepared"))
    if prepared and rs.get("candidate") != head:
        raise ReleaseRefused(f"the run branch moved since this release was prepared "
                             f"({str(rs.get('candidate'))[:10]} -> {head[:10]}): not resuming")
    # Origin holds our release on the branch: the commit is there (later commits on top
    # are fine) and it sits directly on the scored candidate. Only then is the push done.
    release_commit = str(rs.get("release_commit") or "")
    on_origin = (prepared and _reachable(run, repo, release_commit, remote_tip)
                 and _commit(run, repo, release_commit + "^") == head)
    if remote_tip != st["base"] and not on_origin:
        raise ReleaseRefused(f"origin/{branch} is {remote_tip[:10]}, the run started from {st['base'][:10]}; "
                             "main moved or the run was not cut from it. No rebase, no merge, no force: re-run from main")
    if done.get("push") and not on_origin:
        raise ReleaseRefused(f"the release state says pushed, but origin/{branch} does not hold release commit "
                             f"{release_commit[:10]} on the candidate: not trusting the state file")
    if on_origin and not done.get("push"):
        done["push"] = True  # pushed, then a crash kept the save from happening
        _save(state_path, rs)
    commits = [ln.split(" ", 1) for ln in
               run(["git", "-C", repo, "log", "--reverse", "--format=%H %s", f"{st['base']}..{head}"]).splitlines()
               if ln.strip()]
    if not commits:
        raise ReleaseRefused("the run's branch has no commits past its base")
    if not done.get("push"):
        # Until the branch is pushed, every attempt needs evidence that is valid now.
        rs["scorecard_note"] = check_evidence(evidence_path, run_dir=run_dir, target=p["target"],
                                              commit=head, repo=repo, base_commit=st["base"], now=now)

    wt = runs_dir / f"release_{st['run_dir']}"
    rel_branch = f"selfimprove-release/{st['run_dir']}"
    if not prepared:
        if wt.exists() or _commit(run, repo, f"refs/heads/{rel_branch}"):
            if rs.get("worktree") != str(wt) or rs.get("rel_branch") != rel_branch:
                raise ReleaseRefused(f"{wt} exists with no release state for this run - not resuming a stranger's work")
            # Our own unfinished prepare, nothing pushed yet: drop it and prepare again.
            if wt.exists():
                run(["git", "-C", repo, "worktree", "remove", "--force", str(wt)])
            if _commit(run, repo, f"refs/heads/{rel_branch}"):
                run(["git", "-C", repo, "branch", "-D", rel_branch])
        rs.update({"today": today, "candidate": head, "base": st["base"], "worktree": str(wt),
                   "rel_branch": rel_branch})
        _save(state_path, rs)  # before the worktree exists, so a crash below is ours to clean up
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
        notes = release_notes(p["target"].title(), version, st, commits, p["state"].get("metric_kind", "metric"),
                              today)
        rn = wt / "RELEASE_NOTES.md"
        old = rn.read_text(encoding="utf-8") if rn.exists() else ""
        rn.write_text(notes + ("\n---\n\n" + old if old else ""), encoding="utf-8")
        run(["git", "-C", str(wt), "add", "-A"])
        run(["git", "-C", str(wt), "commit", "-q", "-m",
             f"release: v{version}\n\nREADME head block, module diagram and release notes for the substrate "
             f"loop run {st['run_dir']} ({len(commits)} kept change(s))."])
        notes_file = runs_dir / f"release_notes_{p['target']}_v{version}.md"
        notes_file.write_text(notes, encoding="utf-8")
        taken = [int(m.group(1)) for t in run(["git", "-C", repo, "tag", "--list", f"pre-selfimprove-{today}-*"]).split()
                 if (m := re.fullmatch(rf"pre-selfimprove-{today}-(\d+)", t))]
        rs.update({"version": version, "notes_file": str(notes_file),
                   "pre_tag": f"pre-selfimprove-{today}-{max(taken, default=0) + 1}",
                   "release_commit": run(["git", "-C", str(wt), "rev-parse", "HEAD"])})
    elif not done.get("push") and (not wt.is_dir()
                                   or run(["git", "-C", str(wt), "rev-parse", "HEAD"]) != rs["release_commit"]):
        raise ReleaseRefused(f"{wt} no longer holds release commit {rs['release_commit'][:10]}: not resuming")
    version, release_head, pre = rs["version"], rs["release_commit"], rs["pre_tag"]

    if not done.get("push"):
        ok, detail = gates_ok(str(wt))
        if not ok:
            raise ReleaseRefused(f"the repo's own gates fail on the release commit: {detail}")
        # The gates must have judged exactly what is pushed: same HEAD, nothing left changed.
        if run(["git", "-C", str(wt), "rev-parse", "HEAD"]) != release_head:
            raise ReleaseRefused("HEAD moved while the gates ran: refusing to push an unjudged commit")
        if run(["git", "-C", str(wt), "status", "--porcelain", "--untracked-files=no"]):
            raise ReleaseRefused("the gates left tracked files changed: refusing to push an unjudged tree")
        if run(["git", "-C", str(wt), "rev-parse", "HEAD^"]) != head:
            raise ReleaseRefused("the release commit does not sit on the scored candidate commit")
    if not done.get("prepared"):
        done["prepared"] = True
        _save(state_path, rs)

    if not done.get("pre_tag"):
        local = _local_tag(run, repo, pre)
        if local and local != rs["base"]:
            raise ReleaseRefused(f"tag {pre} exists on {local[:10]}, not the old main {rs['base'][:10]}: never re-tagged")
        if not local:
            run(["git", "-C", repo, "tag", pre, rs["base"]])
        remote = _remote_ref(run, repo, f"refs/tags/{pre}")
        if remote and remote != rs["base"]:
            raise ReleaseRefused(f"origin has {pre} on {remote[:10]}: never re-tagged")
        if not remote:
            run(["git", "-C", repo, "push", "origin", f"refs/tags/{pre}"])
        done["pre_tag"] = True
        _save(state_path, rs)

    if not done.get("push"):
        tip = _remote_ref(run, repo, f"refs/heads/{branch}")
        if tip == rs["base"]:
            # The exact release commit, by SHA, fast-forward only (no +, no --force).
            run(["git", "-C", repo, "push", "origin", f"{release_head}:refs/heads/{branch}"])
        elif tip != release_head:
            raise ReleaseRefused(f"origin/{branch} is {tip[:10]}, neither the base nor the release commit: stopping")
        done["push"] = True
        _save(state_path, rs)

    tag = f"v{version}"
    if not done.get("tag"):
        local = _local_tag(run, repo, tag)
        if local and local != release_head:
            raise ReleaseRefused(f"tag {tag} exists on {local[:10]}, not the release commit: never re-tagged")
        if not local:
            run(["git", "-C", repo, "tag", "-a", tag, release_head, "-m", tag])
        remote = _remote_ref(run, repo, f"refs/tags/{tag}")
        if remote and remote != release_head:
            raise ReleaseRefused(f"origin has {tag} on {remote[:10]}: never re-tagged")
        if not remote:
            run(["git", "-C", repo, "push", "origin", f"refs/tags/{tag}"])
        done["tag"] = True
        _save(state_path, rs)

    if not done.get("release"):
        view = ["gh", "release", "view", tag, "--json", "url", "--jq", ".url", "--repo", slug]
        url = run(view, cwd=repo, check=False)
        if not url:
            try:
                url = run(["gh", "release", "create", tag, "--title", tag, "--notes-file",
                           rs["notes_file"], "--verify-tag", "--repo", slug], cwd=repo)
            except ReleaseRefused as exc:
                if "already exists" not in str(exc):
                    raise
                url = run(view, cwd=repo)  # made meanwhile, by a retry or by hand: never a second one
        rs["release_url"] = url
        done["release"] = True
        _save(state_path, rs)

    if not done.get("log"):
        log = runs_dir / "review_log.tsv"
        if not log.exists():
            log.write_text("utc\trepo\tcommit\tmetric\tbefore\tafter\trelease\tpre_tag\tscorecard\n",
                           encoding="utf-8")
        rows = [r.split("\t") for r in log.read_text(encoding="utf-8").splitlines()[1:]]
        logged = {(r[1], r[2], r[6]) for r in rows if len(r) > 6}
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        with log.open("a", encoding="utf-8") as f:
            for sha, _subject in commits:
                if (p["target"], sha[:12], tag) in logged:
                    continue  # a retry after a crash mid-log: one row per change, ever
                f.write("\t".join([stamp, p["target"], sha[:12], p["state"].get("metric_kind", "metric"),
                                   str(st.get("baseline")), str(st.get("best")), tag, pre,
                                   rs.get("scorecard_note", "").replace("\t", " ")]) + "\n")
        done["log"] = True
        _save(state_path, rs)

    return {"version": version, "tag": tag, "pre_tag": pre, "release_commit": release_head,
            "pushed": [c[0] for c in commits] + [release_head], "release_url": rs.get("release_url"),
            "worktree": str(wt), "stages": dict(done)}
