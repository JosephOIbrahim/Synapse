"""Shared test setup. The release tests push to a bare origin in tmp_path, so the
pinned GitHub origins in release.ORIGINS are swapped for one that matches that
folder. Tests of the pins themselves pass REAL_ORIGINS explicitly."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import release  # noqa: E402

REAL_ORIGINS = dict(release.ORIGINS)
TEST_ORIGINS = {"moneta": ("JosephOIbrahim/Moneta", r".*[\\/]origin\.git$")}
#: The tests' required headline set; the real one per target is an open decision.
TEST_REQUIRED = {"moneta": frozenset({"recall_first_try_rate", "false_recall"})}


@pytest.fixture(autouse=True)
def _tmp_origin(monkeypatch):
    monkeypatch.setattr(release, "ORIGINS", TEST_ORIGINS)
    monkeypatch.setattr(release, "REQUIRED_HEADLINES", TEST_REQUIRED)
