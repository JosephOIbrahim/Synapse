"""Under pytest the usage ledger never resolves to the artist's real
~/.synapse/usage/turns.jsonl (2026-12-12: a test's fake turn landed in a live
measured run). Qt-free: the worker module needs PySide, so this reads the
override the worker honours instead of importing it."""
import os
from pathlib import Path

_WORKER = Path(__file__).resolve().parents[1] / "python" / "synapse" / "panel" / "claude_worker.py"


def test_the_worker_still_honours_the_override():
    assert 'os.environ.get("SYNAPSE_USAGE_LEDGER")' in _WORKER.read_text(encoding="utf-8")


def test_the_session_points_the_ledger_away_from_home():
    path = os.environ.get("SYNAPSE_USAGE_LEDGER")
    assert path, "conftest must set SYNAPSE_USAGE_LEDGER for the whole session"
    home = os.path.join(os.path.expanduser("~"), ".synapse", "usage", "turns.jsonl")
    assert os.path.normcase(os.path.abspath(path)) != os.path.normcase(os.path.abspath(home))
