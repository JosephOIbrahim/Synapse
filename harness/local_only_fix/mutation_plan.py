"""Mutation check for the Local only key fix: each fix test must fail when its fix is reverted.

Run from anywhere (no shell, no network, no model server):

    C:/Python314/python.exe -B harness/local_only_fix/mutation_plan.py [--ref HEAD] [--keep]
    C:/Python314/python.exe -B harness/local_only_fix/mutation_plan.py --check-anchors

For each entry below, in a scratch copy made with ``git archive <ref>`` (python/,
tests/, pyproject.toml only, about 43 MB):

1. the anchor occurs exactly once in the file;
2. the test passes on the unmutated copy (the control);
3. the revert is applied and the file still compiles;
4. the test runs again and must FAIL (a junit failure; an error or "no tests
   ran" is not a kill);
5. the file is restored and its sha256 checked against the original.

``--check-anchors`` only does step 1 against this checkout's working files;
it imports no project code and runs no test.

Every child process gets HOME, USERPROFILE, SYNAPSE_DATA_DIR and
SYNAPSE_USAGE_LEDGER inside the scratch copy, no other SYNAPSE_* variable, and
PYTHONPATH at the scratch copy's python/. The script checks that ``synapse``
imports from the scratch copy before any test runs (an editable .pth can
shadow it).

GUARD tests (already-safe paths, no revert kills them) are listed in GUARDS and
are only run as controls.

Exit code 0 only when every control passed, every mutation was killed and
every restore matched.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import os
import py_compile
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
KEYS = "tests/test_local_only_keys.py"
PANEL = "tests/test_local_only_panel_keys.py"
CANARY = "tests/test_local_only_key_canary.py"
DIALOG = "tests/test_local_only_dialog_keys.py"
WORDING = "tests/test_local_only_wording.py"
RULES_SRC = "python/synapse/panel/project_rules.py"
DIALOG_SRC = "python/synapse/panel/connection_dialog.py"
METADATA = "python/synapse/panel/providers/metadata_probes.py"
OLLAMA = "python/synapse/panel/providers/ollama_provider.py"
WORKER = "python/synapse/panel/claude_worker.py"
CONN = "python/synapse/panel/connections.py"
ACCESS = "python/synapse/model_access.py"
PROBE = "python/synapse/panel/providers/probe.py"
GEMINI = "python/synapse/panel/providers/gemini_provider.py"
JEV = "python/synapse/jev/adapter.py"
SUGGEST = "python/synapse/jev/selection_suggestions.py"
PANEL_SRC = "python/synapse/panel/synapse_panel.py"
HEADLESS = "tests/test_local_only_headless_atlas.py"
USE = "tests/test_local_only_use_flow.py"
ATLAS_SRC = "python/synapse/worldlabs/client.py"

KEY_FOR_PRECHECK = (
    "    if _key_withheld(provider_spec(provider).endpoint):\n        return None\n",
    "    if False:\n        return None\n")

MUTATIONS = [
    # (test node, file, anchor, revert)
    # support review F4 (2026-12-13): Local only saved from Connect models clears the pasted key
    (DIALOG + "::test_project_rules_saving_local_only_clears_the_pasted_key", DIALOG_SRC,
     "        if local_only_active():\n            self.key.clear()\n",
     "        if False:\n            self.key.clear()\n"),
    # support review N6 (2026-12-13): the configured-key line says only what is true
    (WORDING + "::test_notice_says_only_what_happened", ACCESS,
     '        lines.append("Keys set outside SYNAPSE, such as in your environment, are kept, "\n'
     '                     "and SYNAPSE does not send them to services off this computer while Local only is on.")\n',
     '        lines.append("Keys set outside SYNAPSE, such as in your environment, are kept "\n'
     '                     "and are not used while Local only is on.")\n'),
    # support review F1 (2026-12-13): an environment key chosen with Use is not kept as typed
    (USE + "::test_an_environment_key_chosen_with_use_is_not_counted_as_typed", CONN,
     '    if getattr(provider, "_panel_key_configured", False) is True:\n        return None\n',
     "    if False:\n        return None\n"),
    (USE + "::test_choosing_the_environment_key_forgets_an_earlier_typed_one", CONN,
     "    else:\n        session_keys.pop(name, None)\n",
     "    else:\n        session_keys[name] = key\n"),
    (USE + "::test_the_dialog_use_hands_over_key_to_keep", DIALOG_SRC,
     "        self.selection = (bound.spec, bound.facts, cn.key_to_keep(bound.provider),\n",
     "        self.selection = (bound.spec, bound.facts, bound.provider.resolve_key(),\n"),
    (USE + "::test_the_panel_stores_the_use_key_through_store_session_key", PANEL_SRC,
     "        cn.store_session_key(self._session_keys, (spec.provider, spec.endpoint), key)\n",
     "        self._session_keys[(spec.provider, spec.endpoint)] = key\n"),
    (KEYS + "::test_bind_reads_no_key_for_a_cloud_service_under_local_only", CONN, *KEY_FOR_PRECHECK),
    (KEYS + "::test_key_for_reads_neither_typed_nor_configured_key_under_local_only", CONN, *KEY_FOR_PRECHECK),
    (KEYS + "::test_bind_drops_a_typed_key_for_a_cloud_service_under_local_only", CONN,
     "        secret = None  # Local only: a service off this machine holds no key\n",
     "        pass\n"),
    (KEYS + "::test_gemini_window_read_reads_no_key_under_local_only", GEMINI,
     "        from synapse.model_access import local_only_refusal\n"
     "        if local_only_refusal(_API_HOST):\n"
     "            return self._ctx_facts      # Local only: the documented table, no key read, no request\n"
     "        api_key = self.resolve_key()\n"
     "        if not api_key:\n"
     "            return self._ctx_facts\n",
     # the pre-fix order: the key was read first
     "        api_key = self.resolve_key()\n"
     "        if not api_key:\n"
     "            return self._ctx_facts\n"
     "        from synapse.model_access import local_only_refusal\n"
     "        if local_only_refusal(_API_HOST):\n"
     "            return self._ctx_facts      # Local only: the documented table, no request\n"),
    (KEYS + "::test_probe_anthropic_reads_no_key_under_local_only", PROBE,
     '    stopped = _local_only_rows("claude", declared, "https://" + _ANTHROPIC_HOST, probed_at=probed_at)\n',
     "    stopped = None\n"),
    (KEYS + "::test_probe_gemini_stops_before_its_key_under_local_only", PROBE,
     '    stopped = _local_only_rows("gemini", declared, "https://" + _GEMINI_HOST, probed_at=probed_at)\n',
     "    stopped = None\n"),
    (KEYS + "::test_probe_nvidia_stops_before_its_key_under_local_only", PROBE,
     '    stopped = _local_only_rows("nemotron", declared, "%s://%s" % (scheme, host), probed_at=probed_at)\n',
     "    stopped = None\n"),
    (KEYS + "::test_probe_custom_stops_before_its_key_under_local_only", PROBE,
     '    stopped = _local_only_rows("custom", declared or (cfg.get("model") or "",),\n'
     '                               "%s://%s" % (scheme, host), probed_at=probed_at)\n',
     "    stopped = None\n"),
    (KEYS + "::test_probe_transport_refuses_a_remote_host_under_local_only", PROBE,
     '    if local_only_refusal(endpoint):\n        raise MetadataError(local_only_refusal(endpoint), "local_only")\n',
     '    if False:\n        raise MetadataError(local_only_refusal(endpoint), "local_only")\n'),
    (KEYS + "::test_jev_judge_reads_no_key_under_local_only", JEV,
     "        if local_only_refusal(ENDPOINT):\n",
     "        if False:\n"),
    (KEYS + "::test_jev_suggestion_permission_reads_no_key_under_local_only", SUGGEST,
     "        if access.local_only_refusal(adapter.ENDPOINT):\n",
     "        if False:\n"),
    (KEYS + "::test_switching_local_only_on_drops_a_bound_providers_cloud_key", CONN,
     "            holder._panel_session_key = None\n",
     "            pass\n"),
    (KEYS + "::test_switching_local_only_on_drops_typed_session_keys", CONN,
     "                    holder.pop(name, None)\n",
     "                    pass\n"),
    (KEYS + "::test_switching_local_only_on_drops_the_jev_session_key", CONN,
     "            jev_credentials.clear_session_key()  # TypeSafe is never on this machine\n",
     "            pass\n"),
    (KEYS + "::test_project_rules_saved_as_local_only_drop_keys_too", ACCESS,
     '        if mode == "local_only":\n            dropped = _drop_remote_keys()\n',
     "        if False:\n            dropped = _drop_remote_keys()\n"),
    (PANEL + "::test_prepare_connection_reads_no_key_under_local_only", PANEL_SRC,
     "        # Local only and a service off this machine: no key is read (key_for).\n"
     '        secret = cn.key_for(provider, getattr(self, "_session_keys", {}))\n'
     "        spec = cn.provider_spec(provider)\n",
     # the pre-fix lines
     "        configured_key = provider.resolve_key()\n"
     "        spec = cn.provider_spec(provider)\n"
     '        secret = getattr(self, "_session_keys", {}).get((spec.provider, spec.endpoint), configured_key)\n'),
    (PANEL + "::test_send_under_local_only_names_local_only_not_connect_a_model", PANEL_SRC,
     '        if not connection.provider.resolve_key() and not getattr(connection, "key_withheld", None):\n',
     "        if not connection.provider.resolve_key():\n"),
    (KEYS + "::test_drop_never_fails_the_save", ACCESS,
     "    try:\n"
     "        from synapse.panel.connections import drop_remote_keys\n"
     "        return drop_remote_keys() or 0\n"
     "    except Exception:  # noqa: BLE001 -- the rules are saved; every send still refuses\n"
     '        logger.debug("remote model keys could not be dropped", exc_info=True)\n'
     "        return 0\n",
     "    from synapse.panel.connections import drop_remote_keys\n"
     "    return drop_remote_keys() or 0\n"),
    (KEYS + "::test_bind_reads_no_key_for_a_cloud_service_under_local_only", CONN,
     "    if withheld:\n        provider.key_error_message = lambda: withheld\n",
     "    if False:\n        provider.key_error_message = lambda: withheld\n"),
    (PANEL + "::test_panel_typed_keys_are_dropped_when_local_only_turns_on", PANEL_SRC,
     "        self._session_keys = SessionKeys()\n",
     "        self._session_keys = dict()\n"),
    (DIALOG + "::test_check_reads_no_configured_key_and_names_local_only", DIALOG_SRC,
     "        key = entered or self._keys.get((pid, spec.endpoint)) or cn.key_for(provider)\n",
     "        key = entered or self._keys.get((pid, spec.endpoint)) or provider.resolve_key()\n"),
    (DIALOG + "::test_check_with_a_pasted_key_names_local_only_not_paste_a_key", DIALOG_SRC,
     '        if getattr(bound, "key_withheld", None):\n',
     "        if False:\n"),
    (DIALOG + "::test_save_session_key_keeps_no_typesafe_key_under_local_only", DIALOG_SRC,
     "        if refusal:  # Local only: TypeSafe is never on this machine; the key is not kept\n",
     "        if False:\n"),
    (DIALOG + "::test_jev_status_reads_no_key_under_local_only", DIALOG_SRC,
     "        if refusal:  # Local only: the key is not read\n",
     "        if False:\n"),
    (DIALOG + "::test_dialog_key_copy_is_dropped_when_local_only_turns_on", DIALOG_SRC,
     "        self._keys = cn.SessionKeys(session_keys or {})\n",
     "        self._keys = dict(session_keys or {})\n"),
    (KEYS + "::test_an_address_set_only_in_dotenv_counts_before_the_check", CONN,
     "        import synapse.host.auth  # noqa: F401\n",
     "        pass\n"),
    (KEYS + "::test_metadata_request_to_a_remote_host_is_refused", METADATA,
     "    if refusal:  # Local only: no request (and no key) for a service off this machine\n",
     "    if False:\n"),
    (KEYS + "::test_ollama_model_list_on_a_remote_host_is_not_asked", OLLAMA,
     '        if local_only_refusal("%s://%s" % (scheme, host)):\n'
     "            return None  # Local only: an Ollama host off this machine is not asked\n",
     "        if False:\n"
     "            return None  # Local only: an Ollama host off this machine is not asked\n"),
    (KEYS + "::test_jev_judge_reads_no_key_under_local_only", JEV,
     "            base.update(requested_model=connection_spec(model if model is not None else DEFAULT_MODEL).model,\n"
     "                        endpoint=ENDPOINT)\n",
     ""),
    # WORDING group
    (WORDING + "::test_save_policy_counts_typed_keys", ACCESS,
     "                saved = replace(saved, keys_forgotten=dropped)\n",
     "                pass\n"),
    (WORDING + "::test_save_policy_counts_an_environment_key_as_configured", CONN,
     "        provider._panel_key_configured = from_config and configured is not None\n",
     "        provider._panel_key_configured = False\n"),
    (WORDING + "::test_save_policy_counts_a_bound_typed_key_as_typed", CONN,
     "        provider._panel_key_configured = from_config and configured is not None\n",
     "        provider._panel_key_configured = True\n"),
    (WORDING + "::test_save_policy_counts_a_pasted_key_held_only_by_a_bound_engine_as_typed", CONN,
     '            if getattr(holder, "_panel_key_configured", False) is True:\n',
     "            if True:\n"),
    (WORDING + "::test_save_policy_counts_the_typesafe_key", CONN,
     "            typesafe += 1\n",
     "            typed += 1\n"),
    (WORDING + "::test_notice_says_only_what_happened", ACCESS,
     "    if typed and typesafe:\n",
     "    if typed:\n"),
    (WORDING + "::test_notice_says_only_what_happened", ACCESS,
     "    if configured:\n",
     "    if False:\n"),
    (WORDING + "::test_panel_switch_names_the_forgotten_keys", PANEL_SRC,
     "            if notice:\n                self._chat.append_system_message(notice)\n",
     ""),
    (WORDING + "::test_panel_switch_says_nothing_when_no_key_was_held", PANEL_SRC,
     "            if notice:\n                self._chat.append_system_message(notice)\n",
     "            if True:\n                self._chat.append_system_message(notice)\n"),
    (WORDING + "::test_project_rules_save_names_the_forgotten_keys", RULES_SRC,
     "        if notice:\n            QtWidgets.QMessageBox.information(self, \"Project rules\", notice)\n",
     ""),
    (WORDING + "::test_engine_chip_names_local_only_not_no_key", PANEL_SRC,
     "            state, reason = \"off\", getattr(self, \"_engine_withheld\", None) or \"No key for %s\" % pid\n",
     "            state, reason = \"off\", \"No key for %s\" % pid\n"),
    # Not a revert: a planted leak. The usage ledger row (turns.jsonl) gets the
    # key; the canary disk scan must catch it.
    (CANARY + "::test_canary_never_reaches_disk[off-claude]", WORKER,
     '                row["ts"] = time.time()\n',
     '                row["ts"] = time.time()\n'
     '                row["key"] = api_key  # planted leak: the canary test must fail\n'),
    # b50d9597 (for ruling): the headless turn and AtlasClient.
    (HEADLESS + "::test_headless_turn_reads_no_key_under_local_only", WORKER,
     "    if refused:  # Local only: no key is read for a service off this machine\n",
     "    if False:\n"),
    (HEADLESS + "::test_atlas_client_reads_no_key_under_local_only", ATLAS_SRC,
     '("", "none") if local_only_refusal(API_ORIGIN) else resolve_key(api_key, saved=saved_key)',
     "resolve_key(api_key, saved=saved_key)"),
    # dc38b9b9 (for ruling): an unreadable address logs and fails closed.
    (HEADLESS + "::test_headless_check_that_cannot_read_the_address_logs_and_refuses", WORKER,
     "    refused = local_only_refusal(endpoint)\n",
     "    refused = local_only_refusal(endpoint) if endpoint else None\n"),
    (HEADLESS + "::test_headless_check_that_cannot_read_the_address_logs_and_refuses", WORKER,
     '        logger.warning("headless turn: the engine\'s service address could not be read; "\n'
     '                       "it is treated as off this machine", exc_info=True)\n',
     ""),
]

GUARDS = [
    KEYS + "::test_bind_keeps_a_loopback_key_under_local_only",
    KEYS + "::test_bind_with_local_only_off_reads_and_holds_as_before",
    KEYS + "::test_probe_runs_as_before_with_local_only_off",
    KEYS + "::test_stream_with_a_held_key_builds_no_request_and_leaves_no_trace",
    KEYS + "::test_turning_local_only_off_drops_nothing",
    PANEL + "::test_prepare_connection_with_local_only_off_uses_the_typed_key",
    HEADLESS + "::test_headless_turn_with_local_only_off_reads_the_key_as_before",
    HEADLESS + "::test_atlas_client_with_local_only_off_reads_the_key_as_before",
    HEADLESS + "::test_headless_check_that_cannot_read_the_address_changes_nothing_with_local_only_off",
    WORDING + "::test_an_environment_key_is_kept_and_used_again_once_local_only_is_off",
    USE + "::test_a_pasted_key_chosen_with_use_is_still_typed",
    DIALOG + "::test_project_rules_leaving_local_only_off_keeps_the_pasted_key",
]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def check_anchors(root):
    bad = 0
    for node, rel, old, _new in MUTATIONS:
        text = (root / rel).read_bytes().decode("utf-8")
        count = text.count(old)
        state = "ok" if count == 1 else "ANCHOR x%d" % count
        bad += count != 1
        print("%-9s %s  [%s]" % (state, node.split("::")[1], rel))
    return bad


def scratch_copy(ref):
    dest = Path(tempfile.mkdtemp(prefix="lo-mut-"))
    raw = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", ref,
                          "--", "python", "tests", "pyproject.toml"],
                         check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw)) as tar:
        tar.extractall(dest, filter="data")
    return dest


def child_env(root):
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("SYNAPSE_", "PYTHON", "GIT_"))}
    box = root / "_sandbox"
    for sub in ("home", "data", "usage"):
        (box / sub).mkdir(parents=True, exist_ok=True)
    env.update(HOME=str(box / "home"), USERPROFILE=str(box / "home"),
               SYNAPSE_DATA_DIR=str(box / "data"),
               SYNAPSE_USAGE_LEDGER=str(box / "usage" / "turns.jsonl"),
               PYTHONPATH=str(root / "python"), PYTHONDONTWRITEBYTECODE="1")
    return env


def run_node(root, env, node, tag):
    report = root / "_sandbox" / ("junit-%s.xml" % tag)
    report.unlink(missing_ok=True)
    proc = subprocess.run([sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q",
                           "--junitxml", str(report), node],
                          cwd=root, env=env, capture_output=True, text=True, timeout=900)
    counts = {"tests": 0, "failures": 0, "errors": 0, "skipped": 0}
    if report.exists():
        suite = ET.parse(report).getroot()
        suite = suite if suite.tag == "testsuite" else suite.find("testsuite")
        for key in counts:
            counts[key] = int(suite.get(key, 0))
    return counts, proc


def passed(counts):
    return counts["tests"] > 0 and counts["failures"] == 0 and counts["errors"] == 0 and counts["skipped"] == 0


def killed(counts):
    return counts["tests"] > 0 and counts["failures"] > 0 and counts["errors"] == 0


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--ref", default="HEAD", help="commit to copy (default HEAD)")
    parser.add_argument("--keep", action="store_true", help="keep the scratch copy")
    parser.add_argument("--check-anchors", action="store_true", help="only check anchors in this checkout")
    args = parser.parse_args()
    if args.check_anchors:
        return 1 if check_anchors(REPO) else 0

    root = scratch_copy(args.ref)
    print("scratch copy of %s: %s" % (args.ref, root))
    failures = 0
    try:
        env = child_env(root)
        where = subprocess.run([sys.executable, "-B", "-c", "import synapse; print(synapse.__file__)"],
                               cwd=root, env=env, capture_output=True, text=True).stdout.strip()
        if not Path(where).resolve().is_relative_to(root.resolve()):
            print("ABORT: synapse imports from %s, not the scratch copy" % where)
            return 2
        if check_anchors(root):
            print("ABORT: an anchor does not occur exactly once")
            return 2
        for index, node in enumerate(GUARDS):
            counts, proc = run_node(root, env, node, "guard%d" % index)
            ok = passed(counts)
            failures += not ok
            print("%-8s GUARD   %s %s" % ("PASS" if ok else "FAIL", node, counts))
            if not ok:
                print(proc.stdout[-3000:])
        for index, (node, rel, old, new) in enumerate(MUTATIONS):
            target = root / rel
            original = target.read_bytes()
            digest = sha(target)
            counts, proc = run_node(root, env, node, "control%d" % index)
            if not passed(counts):
                failures += 1
                print("FAIL     control %s %s" % (node, counts))
                print(proc.stdout[-3000:])
                continue
            try:
                text = original.decode("utf-8")
                assert text.count(old) == 1, "anchor moved"
                target.write_bytes(text.replace(old, new).encode("utf-8"))
                py_compile.compile(str(target), doraise=True, cfile=str(root / "_sandbox" / "mut.pyc"))
                counts, proc = run_node(root, env, node, "mutant%d" % index)
                ok = killed(counts)
            except (AssertionError, py_compile.PyCompileError) as exc:
                ok, counts = False, {"broken": str(exc)}
            finally:
                target.write_bytes(original)
            restored = sha(target) == digest
            failures += (not ok) + (not restored)
            print("%-8s mutant  %s %s%s" % ("KILLED" if ok else "SURVIVED", node, counts,
                                           "" if restored else "  RESTORE MISMATCH"))
            if not ok:
                print(proc.stdout[-3000:] if "proc" in locals() else "")
    finally:
        if args.keep:
            print("kept: %s" % root)
        else:
            shutil.rmtree(root, ignore_errors=True)
    print("result: %s (%d problem(s))" % ("ALL KILLED" if not failures else "NOT CLEAN", failures))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
