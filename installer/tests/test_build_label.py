"""A label names test builds only: the published Setup keeps its one name."""
from pathlib import Path
import subprocess
import sys

import pytest

BUILDER = Path(__file__).resolve().parents[1] / "build_windows.py"


@pytest.mark.parametrize("extra", [["--label", "tree2"], ["--test-build", "--label", "Tree 2"], ["--test-build", "--label", "../x"],
                                   ["--test-build", "--label", ""]])
def test_a_label_is_refused_before_anything_is_built(tmp_path, extra):
    out = tmp_path / "out"
    done = subprocess.run([sys.executable, str(BUILDER), "--downloads", str(tmp_path), "--iscc", "none", "--output", str(out), *extra],
                          capture_output=True, text=True)
    assert done.returncode == 2 and "only with --test-build" in done.stderr and not out.exists()
