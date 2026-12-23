"""BP12 item 17: the README receipt runs in the normal suite, and it fails when it should.

harness/notes/readme_check.py resolves the README's diagram styling against the orange and gray
palette, checks the current-release pointers against VERSION, and checks the tool count. It sat
stale for several releases because nothing ran it. Each mutation below is applied to the README
text in memory (nothing is written), and each must trip the receipt on its own channel.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_NAME = "_readme_check_under_test"


def _load():
    if _NAME in sys.modules:
        return sys.modules[_NAME]
    spec = importlib.util.spec_from_file_location(_NAME, ROOT / "harness" / "notes" / "readme_check.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_NAME] = mod
    spec.loader.exec_module(mod)
    return mod


rc = _load()
README = (ROOT / "README.md").read_text(encoding="utf-8")
VERSION = (ROOT / "VERSION").read_text(encoding="utf-8-sig").strip()


def _failures(readme: str, version: str = VERSION) -> list[str]:
    return rc.run_checks(readme, version).failures


def _mutated(old: str, new: str, count: int = 1) -> str:
    assert old in README, old
    return README.replace(old, new, count)


def test_the_receipt_passes_on_this_tree():
    assert _failures(README) == []


def test_a_grey_stroke_is_caught():
    fails = _failures(_mutated("stroke:#0A0A0A", "stroke:#333333"))
    assert any("resolves via class" in f and "stroke" in f for f in fails)


def test_an_off_palette_fill_is_caught():
    fails = _failures(_mutated("fill:#CFCFCF", "fill:#333333"))
    assert any("resolves via class" in f for f in fails)


def test_the_retired_blue_stroke_is_caught():
    fails = _failures(_mutated("stroke:#0A0A0A", "stroke:#2F5878"))
    assert any("resolves via class" in f and "stroke" in f for f in fails)


def test_dropping_classdef_default_leaves_nodes_unstyled():
    bare = re.sub(r"^\s*classDef default .*\n", "", README, flags=re.M)
    assert bare != README
    assert any("carry no class" in f for f in _failures(bare))


def test_dropping_linkstyle_is_caught():
    bare = re.sub(r"^\s*linkStyle default .*\n", "", README, flags=re.M)
    assert bare != README
    assert any("linkStyle" in f for f in _failures(bare))


def test_a_release_pointer_at_a_missing_page_is_caught():
    old = f"[What's new](docs/releases/v{VERSION}.md)"
    fails = _failures(_mutated(old, "[What's new](docs/releases/v5.85.9.md)"))
    assert any("do not exist" in f for f in fails)
    assert any("What's new" in f and "points at v5.85.9" in f for f in fails)


def test_a_version_the_page_never_names_is_caught():
    assert any("never names v9.99.0" in f for f in _failures(README, "9.99.0"))


def test_older_release_tags_are_history_not_failures():
    # An older tag the page names, such as an earlier Setup's release, is history. The line is
    # added here so the test does not depend on which older tags the page happens to carry.
    older = README + "\nThe earlier Setup was [v5.75.2](docs/releases/v5.75.2.md).\n"
    assert "v5.75.2" in older
    assert not any("5.75.2" in f for f in _failures(older))


def test_the_negative_controls_are_live(monkeypatch):
    monkeypatch.setattr(rc, "check_block", lambda rd, index, block: 0)
    fails = _failures(README)
    assert sum("NEGATIVE CONTROL FAILED" in f for f in fails) == len(rc.BAD_CONTROLS)


def _setup_link(version: str) -> str:
    return f"releases/download/v{version}/SYNAPSE-{version}-Setup.exe"


def test_a_stale_download_button_is_caught():
    fails = _failures(_mutated(_setup_link(VERSION), _setup_link("5.0.0")))
    assert any("download link names v5.0.0" in f for f in fails)


def test_a_setup_file_from_another_version_is_caught():
    fails = _failures(_mutated(_setup_link(VERSION),
                               f"releases/download/v{VERSION}/SYNAPSE-5.0.0-Setup.exe"))
    assert any("names a different version in the file" in f for f in fails)


def test_a_readme_without_a_setup_download_is_caught():
    fails = _failures(README.replace("-Setup.exe", "-Setup.zip"))
    assert any("no direct Setup download link" in f for f in fails)


def test_a_stale_checksum_link_is_caught():
    fails = _failures(_mutated(f"releases/download/v{VERSION}/SHA256SUMS.txt",
                               "releases/download/v5.0.0/SHA256SUMS.txt"))
    assert any("download link names v5.0.0/SHA256SUMS.txt" in f for f in fails)


@pytest.mark.parametrize("page", ["docs/workflows.md", "docs/getting-started/installation.md"])
def test_diagrams_moved_off_the_readme_keep_the_palette(page):
    """FAILS IF: a diagram on a page the README hands off to leaves the orange and gray palette."""
    blocks = re.findall(r"```mermaid\n(.*?)```", (ROOT / page).read_text(encoding="utf-8"), re.S)
    assert blocks, f"{page} carries no diagrams"
    verdict = rc.Verdict()
    for index, block in enumerate(blocks, 1):
        rc.check_block(verdict, index, block)
    assert verdict.failures == []
