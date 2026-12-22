"""Run what GitHub's checks will run, on this commit, before it is pushed.

    python harness/release-5.105.9/ci_run.py LOG_FOLDER PYTHON_3.11 PYTHON_3.14

The commands are read from .github/workflows/ci.yml, so they are GitHub's own and
not a copy that can drift. For each Python this makes a fresh clone in which this
commit is already `master` (as it will be after the push), a fresh environment
with the newest packages the workflow allows, and an empty profile folder. Then it
runs every install and pytest step in order, in one process each and without
parallel workers: a test that spoils a later one shows up only that way.

It fails if the Pythons given are not exactly the workflow's. It covers one
operating system; GitHub runs three. The steps that need the private Moneta key
are left out and named. Exit 0 only when every step passed.
"""
import os
import re
import shlex
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WORKFLOW = ".github/workflows/ci.yml"
KEYED = "MONETA_DEPLOY_KEY"


def plan(text):
    """(Python versions, [(argv, env)] to run, names of steps left out)."""
    import yaml
    job = yaml.safe_load(text)["jobs"]["test"]
    steps, left_out = [], []
    for step in job["steps"]:
        command = step.get("run", "")
        if not re.search(r"\bpip install\b|-m pytest\b", command):
            continue
        if KEYED in str(step.get("if", "")):
            left_out.append(step.get("name", command))
            continue
        if len(command.strip().splitlines()) != 1:
            raise ValueError("cannot run this step here: " + command)
        steps.append((shlex.split(command), {k: str(v) for k, v in step.get("env", {}).items()}))
    if not any("pytest" in argv for argv, _ in steps):
        raise ValueError("the workflow runs no tests")
    return [str(v) for v in job["strategy"]["matrix"]["python-version"]], steps, left_out


def clean_environment(home):
    """GitHub's machines have no Houdini, SYNAPSE or profile settings."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(
        ("SYNAPSE", "MONETA", "HOUDINI", "HFS", "PYTHON", "PYTEST", "VIRTUAL_ENV", "ANTHROPIC"))}
    env.update({k: str(home) for k in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA")}, CI="true")
    return env


def run_steps(python, steps, log):
    """Faults of one Python's run; everything printed goes to *log*."""
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, log.open("w", encoding="utf-8") as out:
        tree, home, venv = (Path(folder) / n for n in ("tree", "home", "venv"))
        home.mkdir()
        env = clean_environment(home)
        inside = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        setup = [["git", "clone", "-q", "--no-checkout", str(REPO), str(tree)],
                 ["git", "-C", str(tree), "checkout", "-q", "-B", "master", _head()],
                 [python, "-m", "venv", str(venv)]]
        for argv in setup:
            if subprocess.run(argv, env=env, stdout=out, stderr=out).returncode:
                return ["could not prepare: " + " ".join(argv)]
        faults = []
        for argv, extra in steps:
            real = [str(inside), "-m", *argv] if argv[0] == "pip" else [str(inside), *argv[1:]]
            out.write("\n$ " + shlex.join(argv) + "\n")
            out.flush()
            code = subprocess.run(real, cwd=tree, env={**env, **extra}, stdout=out, stderr=out).returncode
            if code:
                faults.append("exit %d: %s" % (code, shlex.join(argv)))
                if argv[0] == "pip":
                    break
    return faults


def _git(*args):
    return subprocess.run(["git", *args], cwd=REPO, capture_output=True, text=True, check=True).stdout.strip()


def _head():
    return _git("rev-parse", "HEAD")


def _version(python):
    return subprocess.run([python, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                          capture_output=True, text=True, check=True).stdout.strip()


def main(argv):
    if len(argv) < 2:
        print(__doc__)
        return 2
    folder, pythons = Path(argv[0]), argv[1:]
    wanted, steps, left_out = plan((REPO / WORKFLOW).read_text(encoding="utf-8"))
    given = [_version(p) for p in pythons]
    if sorted(given) != sorted(wanted):
        print("the workflow uses Python %s, not %s" % (", ".join(wanted), ", ".join(given)))
        return 1
    if _git("rev-parse", "--is-shallow-repository") != "false":
        print("this copy has only part of the history; run git fetch --unshallow first")
        return 1
    folder.mkdir(parents=True, exist_ok=True)
    logs = [folder / ("ci-%s-%s.txt" % (_head()[:12], v)) for v in given]
    with ThreadPoolExecutor(len(pythons)) as pool:
        results = list(pool.map(run_steps, pythons, [steps] * len(pythons), logs))
    for name in left_out:
        print("not run here (needs the private key): " + name)
    for version, log, faults in zip(given, logs, results):
        print("Python %s: %s (%s)" % (version, "; ".join(faults) or "passed", log))
    return 1 if any(results) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
