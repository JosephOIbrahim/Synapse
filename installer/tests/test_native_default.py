"""Choose Houdini default under MONETA_NATIVE: synthetic discovery, no Houdini, no registry.

Run: python -B -m unittest discover -s installer/tests -p test_native_default.py -v
"""
from __future__ import annotations

import configparser
import copy
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import setup_cli
from synapse_setup import discovery, native_policy


def build(version, python_full="3.13.10", tested=False):
    return {"hfs": "C:/fake/Houdini " + version, "version": version, "houdini": version,
            "python": ".".join(python_full.split(".")[:2]), "python_full": python_full,
            "platform": "win32", "bits": 64, "tested": tested, "preferences": []}


def ordered(entries):
    # discover()'s own order: tested builds first, then newest.
    return sorted(entries, key=lambda x: (x["tested"], tuple(map(int, x["version"].split(".")))), reverse=True)


# A machine with 21.0.773 (Python 3.11) and nine 22.0 builds; 22.0.508 runs Python 3.13.17.
SEAT = ordered([build("21.0.773", "3.11.7")] + [
    build("22.0." + n, "3.13.17" if n == "508" else "3.13.10", tested=("22.0." + n) in discovery.TESTED_BUILDS)
    for n in ("368", "397", "400", "417", "429", "466", "492", "504", "508")])
WITHOUT_508 = [entry for entry in SEAT if entry["version"] != "22.0.508"]


def policy_for(*hosts):
    p = copy.deepcopy(native_policy.policy())
    p["manifest"]["supported_hosts"] = [
        {"bits": 64, "houdini": v, "platform": "win32", "python_full": py} for v, py in hosts]
    return p


class DefaultInstallationTests(unittest.TestCase):
    def test_seat_defaults_to_pinned_artifact_build(self):
        index, warning = native_policy.default_installation(SEAT, native_policy.policy(), True)
        self.assertEqual(SEAT[index]["version"], "22.0.508")
        self.assertIsNone(warning)

    def test_seat_without_508_still_defaults_to_a_supported_build(self):
        # The bug reported for 5.105.6: .429 was preselected, which the artifact does not support.
        self.assertEqual(WITHOUT_508[0]["version"], "22.0.429")
        index, warning = native_policy.default_installation(WITHOUT_508, native_policy.policy(), True)
        self.assertEqual(WITHOUT_508[index]["version"], "22.0.400")
        self.assertIsNone(warning)

    def test_newest_supported_beats_newer_unsupported(self):
        entries = ordered([build("22.0.400"), build("22.0.417"), build("22.0.504")])
        index, warning = native_policy.default_installation(
            entries, policy_for(("22.0.400", "3.13.10"), ("22.0.417", "3.13.10")), True)
        self.assertEqual(entries[0]["version"], "22.0.504")
        self.assertEqual(entries[index]["version"], "22.0.417")
        self.assertIsNone(warning)

    def test_versions_compare_numerically(self):
        entries = [build("22.0.99"), build("22.0.400")]
        index, _ = native_policy.default_installation(
            entries, policy_for(("22.0.99", "3.13.10"), ("22.0.400", "3.13.10")), True)
        self.assertEqual(entries[index]["version"], "22.0.400")

    def test_matching_version_with_other_python_is_not_supported(self):
        entries = [build("22.0.429"), build("22.0.400", python_full="3.13.9")]
        index, warning = native_policy.default_installation(entries, native_policy.policy(), True)
        self.assertEqual(index, 0)
        self.assertIn("22.0.400", warning)

    def test_no_supported_build_keeps_default_and_warns(self):
        entries = ordered([build("22.0.429", tested=True), build("22.0.504"), build("21.0.773", "3.11.7")])
        index, warning = native_policy.default_installation(entries, native_policy.policy(), True)
        self.assertEqual(index, 0)
        self.assertIn("MONETA_NATIVE", warning)
        self.assertIn("Houdini 22.0.400 with Python 3.13.10", warning)

    def test_no_installations_with_flag_warns(self):
        index, warning = native_policy.default_installation([], native_policy.policy(), True)
        self.assertEqual(index, 0)
        self.assertIsNotNone(warning)

    def test_flag_off_keeps_discovery_order(self):
        index, warning = native_policy.default_installation(SEAT, native_policy.policy(), False)
        self.assertEqual((index, warning), (0, None))

    def test_native_requested_values(self):
        for value in ("1", "true", "ON", " yes ", "auto", "REQUIRE"):
            self.assertTrue(native_policy.native_requested(value), value)
        for value in (None, "", "0", "off", "no", "false", "maybe", 1):
            self.assertFalse(native_policy.native_requested(value), value)


class DiscoverIniTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="synapse-native-default-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.ini = self.root / "discovery.ini"

    def run_discover(self, environ, installations=SEAT):
        found = {"installations": copy.deepcopy(installations), "errors": []}
        with patch.object(discovery, "discover", return_value=found), \
                patch.dict(setup_cli.os.environ, environ, clear=False), redirect_stdout(io.StringIO()):
            if "MONETA_NATIVE" not in environ:
                setup_cli.os.environ.pop("MONETA_NATIVE", None)
            code = setup_cli.main(["discover", "--ini", str(self.ini)])
        self.assertEqual(code, 0)
        config = configparser.ConfigParser(interpolation=None)
        config.read(self.ini, encoding="utf-16")
        return config

    def test_flag_on_writes_supported_default(self):
        config = self.run_discover({"MONETA_NATIVE": "1"}, WITHOUT_508)
        index = config["discovery"]["default"]
        self.assertEqual(config[index]["version"], "22.0.400")
        self.assertNotIn("warning", config["discovery"])

    def test_flag_on_without_supported_build_writes_warning(self):
        config = self.run_discover({"MONETA_NATIVE": "1"}, ordered([build("22.0.429", tested=True), build("22.0.504")]))
        self.assertEqual(config["discovery"]["default"], "0")
        self.assertIn("22.0.400", config["discovery"]["warning"])

    def seat_with_registration(self, value):
        # The seat on 2026-12-09: no MONETA_NATIVE in the environment, "1" stored
        # in the existing houdini22.0 registration that resolve() reads first.
        pref = self.root / "houdini22.0"
        (pref / "packages").mkdir(parents=True)
        package = {"name": "synapse", "env": [{"var": "SYNAPSE_ROOT", "value": "C:/old"},
                                              {"var": "MONETA_NATIVE", "value": value, "method": "replace"}]}
        (pref / "packages/synapse.json").write_text(json.dumps(package), encoding="utf-8")
        entries = copy.deepcopy(WITHOUT_508)
        for entry in entries:
            if entry["version"].startswith("22.0."):
                entry["preferences"] = [{"path": str(pref), "source": "test"}]
        return entries

    def test_registration_choice_alone_selects_supported_build(self):
        config = self.run_discover({}, self.seat_with_registration("1"))
        index = config["discovery"]["default"]
        self.assertEqual(config[index]["version"], "22.0.400")

    def test_stored_off_overrides_inherited_flag(self):
        config = self.run_discover({"MONETA_NATIVE": "1"}, self.seat_with_registration("0"))
        self.assertEqual(set(config["discovery"]), {"count"})

    def test_flag_off_ini_is_unchanged(self):
        for environ in ({}, {"MONETA_NATIVE": "0"}):
            config = self.run_discover(environ)
            self.assertEqual(set(config["discovery"]), {"count"})
            self.assertEqual(config["0"]["version"], "22.0.508")


if __name__ == "__main__":
    unittest.main()
