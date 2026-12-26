"""The nearly-full-card check says FAILED when it should. Its card run needs an NVIDIA card."""
import importlib.util
from pathlib import Path

import pytest

pytest.importorskip("numpy")
_SPEC = importlib.util.spec_from_file_location(
    "card_full_probe", Path(__file__).parents[1] / "harness" / "probes" / "card_full_probe.py")
probe = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(probe)

WHY = "the card has 1400 MB free; this needs 994 MB and leaves 1024 MB for other programs"
ROWS = [{"frame": 1, "status": "fireflies", "count": 4}, {"frame": 2, "status": "clean", "count": 0}]


def run(on, why="", rows=ROWS):
    return {"frames": rows, "ran_on": on, "why_cpu": why}


def judged(card=run("gpu"), full=run("both", WHY), start=3000, least=(1900, 1100), cpu=run("cpu"), after=0):
    return " ".join(probe.judge(cpu, card, full, start, least, after))


def test_a_good_run_has_nothing_wrong():
    assert judged() == ""


@pytest.mark.parametrize("over, says", [
    ({"card": run("cpu", WHY)}, "there was room"),
    ({"full": run("gpu")}, "the frames ran on: gpu"),
    ({"full": run("both", "")}, "gives no reason"),
    ({"full": run("both", WHY, ROWS[:1])}, "answers are not the same"),
    ({"card": run("gpu", "", [dict(ROWS[0], count=5), ROWS[1]])}, "answers are not the same"),
    ({"least": (1900, 400)}, "only 400 MB"),
    ({"full": dict(run("both", WHY), lost=600)}, "600 MB of another program's memory left the card"),
    ({"after": 3400}, "400 MB of another program's memory left the card"),
    ({"start": 1500, "full": run("cpu", WHY)}, "no room, and the card was used"),
    ({"cpu": run("cpu", "", [dict(ROWS[0], status="unread")])}, "could not read"),
])
def test_what_is_wrong_is_said(over, says):
    assert says in judged(**over)


def test_a_card_that_was_full_from_the_start_passes_on_the_processor():
    assert judged(card=run("cpu", WHY), full=run("cpu", WHY), start=1500) == ""


def test_the_room_a_4k_frame_needs():
    assert 1950 < probe.NEED < 2150 and probe.KEEP < probe.LEFT and probe.LEFT + 2 * probe.STEP < probe.NEED      # so filling up does move the work


class Card:
    """A 24 GB card as Windows runs it: who asks for more than is free gets it, and another
    program's memory is moved off the card to make the room."""

    def __init__(self, model, moves_at=0):
        self.model, self.ours, self.moves_at = model, 0, moves_at

    def room(self):
        return 24000 - self.model - self.ours

    def take(self, mb):
        self.ours += mb or 340                  # OpenCV's own start
        if self.room() < self.moves_at:         # Windows starts moving before the card is full
            self.model -= min(self.model, 1000)
        return object()


@pytest.mark.parametrize("model", [0, 10000, 19349, 21500, 23000])
def test_the_other_program_never_takes_more_than_was_free(model):
    card = Card(model)
    start = card.room()
    held, took, lost = probe.fill_up(start, card.take, card.room)
    assert card.model == model and lost == 0 and took == card.ours <= max(min(start - probe.KEEP, probe.CEILING), 0)
    assert not held or card.room() >= probe.LEFT


@pytest.mark.parametrize("model", [0, 10000, 19349, 21500, 23000])
def test_with_the_ceiling_raised_it_still_stops_at_the_other_limits(model):
    card = Card(model)
    start = card.room()
    held, took, lost = probe.fill_up(start, card.take, card.room, ceiling=100000)
    assert card.model == model and lost == 0 and took == card.ours <= max(start - probe.KEEP, 0)
    assert not held or probe.LEFT <= card.room() < probe.LEFT + probe.STEP


def test_an_idle_card_is_asked_for_2_gib_and_no_more():
    card = Card(0)
    _, took, _ = probe.fill_up(card.room(), card.take, card.room)
    assert probe.CEILING == 2048 and probe.CEILING - probe.STEP < took <= probe.CEILING
    small = Card(0)
    _, more, _ = probe.fill_up(small.room(), small.take, small.room, ceiling=512)
    assert 512 - probe.STEP < more <= 512


def test_the_other_program_stops_when_windows_moves_the_model_off_the_card():
    card = Card(19349, moves_at=2500)           # the readings of December 24: 4,651 MB free
    held, took, lost = probe.fill_up(card.room(), card.take, card.room, ceiling=100000)
    assert held == [] and took == 0 and lost >= probe.FELL
    assert card.model >= 18349                  # one move, not all the way down


def test_free_reading_high_later_does_not_raise_what_it_may_take():
    card = Card(19349)
    start = card.room()
    card.model = 4000                           # moved off by somebody else before this program began
    _, took, _ = probe.fill_up(start, card.take, card.room, ceiling=100000)
    assert took <= start - probe.KEEP


def test_a_card_the_ceiling_cannot_fill_is_not_filled_and_not_judged_for_it():
    assert not probe.can_fill(20000, probe.CEILING) and probe.can_fill(20000, 20000 - probe.NEED + 2 * probe.STEP)
    assert probe.can_fill(3000, probe.CEILING) and probe.can_fill(1500, probe.CEILING)
    assert probe.judge(run("cpu"), run("gpu"), None, 20000, (15000,), 20000) == []
    assert probe.judge(run("cpu"), run("cpu", WHY), None, 20000, (15000,), 20000) != []


def test_the_help_names_the_ceiling(monkeypatch, capsys):
    monkeypatch.setattr(probe.sys, "argv", ["card_full_probe.py", "--help"])
    with pytest.raises(SystemExit):
        probe.main()
    said = " ".join(capsys.readouterr().out.split())
    assert "--take-up-to MB" in said and "2048" in said and "2 GiB" in said


@pytest.mark.parametrize("apps, used, says", [
    ("C:\\srv\\llama-server.exe", "5000", "model server"),
    ("houdini.exe", "14000", "14000 MB of the card are in use"),
    ("houdini.exe", "2000", ""),
    (None, "2000", "could not say"),
])
def test_it_does_not_start_beside_a_model(monkeypatch, apps, used, says):
    def smi(args, **_):
        if apps is None:
            raise OSError("no nvidia-smi")
        return probe.subprocess.CompletedProcess(args, 0, apps if "apps" in args[1] else used)
    monkeypatch.setattr(probe.subprocess, "run", smi)
    got = probe.in_the_way()
    assert says in got and bool(got) == bool(says)


#: Loaded by every process the probe starts: no card, no OpenCV, no frames on disk to decode.
STAND_IN = """
import sys, types
sys.path.insert(0, %r)
import numpy as np
from retina import backend_cuda, worker_entrypoint
held = []

class GpuMat:
    def __init__(self, rows, cols, kind):
        held.append(rows * cols)
    def setTo(self, value):
        pass

sys.modules["cv2"] = types.SimpleNamespace(CV_8U=0, cuda=types.SimpleNamespace(GpuMat=GpuMat))
backend_cuda.free_memory = lambda: 3000 * 2**20 - sum(held)
worker_entrypoint._read_exr = lambda np, path: np.full((16, 16, 3), .2, np.float32)
"""


@pytest.mark.parametrize("start, ceiling, held", [(3000, 128, 65), (3000, 256, 193), (1500, 2048, 193)])
def test_the_probe_starts_its_other_processes_by_its_own_command_line(tmp_path, monkeypatch, start, ceiling, held):
    (tmp_path / "sitecustomize.py").write_text(STAND_IN % str(Path(__file__).parents[1]), encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(tmp_path))
    monkeypatch.setattr(probe, "free", lambda: 3000)
    for frame in range(1, 5):
        (tmp_path / f"crate.{frame:04d}.exr").touch()
    got, _seconds, least = probe.whole_run(str(tmp_path / "crate.$F4.exr"), 4, "cpu", 3, start, ceiling)
    assert [row["frame"] for row in got["frames"]] == [1, 2, 3, 4] and least == 3000
    assert (got["held"], got["left"], got["lost"]) == (held, 3000 - held, 0)     # both limits reached the other program
