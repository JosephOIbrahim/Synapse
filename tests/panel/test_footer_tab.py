"""Runs footer_tab_alone.py in a process of its own.

It puts another style on the whole application. In a process that ran other panel tests
Qt then repolishes every widget they left behind, and that crashed one full run in Qt.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("PySide6.QtWidgets")
ALONE = Path(__file__).with_name("footer_tab_alone.py")


def test_the_footer_takes_the_keyboard_under_a_style_like_houdinis():
    ran = subprocess.run([sys.executable, "-m", "pytest", str(ALONE), "-q", "-o", "addopts=", "-p", "no:cacheprovider"],
                         cwd=ALONE.parents[2], env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=240)
    assert ran.returncode == 0, ran.stdout[-4000:] + ran.stderr[-2000:]
    wanted = len(re.findall(r"^def test_", ALONE.read_text(encoding="utf-8"), re.M))
    assert "%d passed" % wanted in ran.stdout
