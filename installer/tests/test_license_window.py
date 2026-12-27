"""What a person reads and accepts on Setup's license page."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "installer"))
from build_windows import license_window  # noqa: E402
from synapse_setup import moneta_grant, native_policy  # noqa: E402


class LicenseWindow(unittest.TestCase):
    def setUp(self):
        self.synapse = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.grant = moneta_grant.license_policy(ROOT / "installer")
        self.moneta = {"version": self.grant["version"], "license": self.grant["license"],
                       "grant_date": self.grant["grant_date"], "source_license": "Proprietary"}
        self.policy = native_policy.policy()
        self.native = native_policy.metadata(self.policy)

    def text(self, moneta=True, native=True):
        return license_window({"moneta": self.moneta if moneta else None,
                               "native": self.native if native else None}, self.synapse)

    def test_the_whole_synapse_license_comes_first(self):
        self.assertTrue(self.text().startswith(self.synapse.rstrip()))

    def test_it_names_what_is_inside_and_its_license(self):
        text = self.text()
        self.assertIn(f"Moneta {self.grant['version']}, the memory library", text)
        self.assertIn(f"Moneta native {self.native['version']}", text)
        self.assertEqual(text.count(self.grant["license_text"].strip()), 1)

    def test_no_build_record_or_open_note(self):
        added = self.text()[len(self.synapse.rstrip()):]
        for words in ("UNKNOWN", "pending", "SHA-256", "SBOM", "byte-for-byte", "Private ::", "Git HEAD"):
            self.assertNotIn(words, added)

    def test_every_folder_it_points_to_is_in_the_bundle(self):
        names = set(self.policy["manifest"]["files"])
        self.assertIn("owner-grant/moneta-MIT.txt", names)
        for folder in ("third_party/", "toolchain/"):
            self.assertTrue(any(name.startswith(folder) and "LICENSE" in name for name in names))
        for name in names:
            if name.startswith("third_party/"):
                self.assertIn(" ".join(name.split("/")[1].rsplit("-", 1)), self.text())

    def test_parts_that_are_not_inside_are_not_named(self):
        text = self.text(moneta=False, native=False)
        self.assertNotIn("Moneta", text)
        self.assertNotIn("native", self.text(native=False)[len(self.synapse.rstrip()):])


if __name__ == "__main__":
    unittest.main()
