"""A second reading of the closing-picture lines and of the card-memory rule.

A failing test here is a finding: a line a careful person would call false, or a promise the
code does not keep. Since these findings the panel no longer says either "nothing stands out"
sentence about a closing picture: where a test below once expected one, it now expects it
to be absent. Pictures are drawn here, written as the viewport flipbook writes them
(.exr, some .png) and checked by the real worker in its own process. There is no card: the
card tests use the fake ``cv2.cuda`` of the other test files.
"""
from __future__ import annotations

import io
import os
import subprocess
import sys
import tarfile
import threading
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "python"), str(ROOT), str(ROOT / "tests")]

np = pytest.importorskip("numpy")
cv2 = pytest.importorskip("cv2")
oiio = pytest.importorskip("OpenImageIO")
if not isinstance(getattr(cv2, "__version__", None), str) or not isinstance(getattr(np, "__version__", None), str):
    pytest.skip("cv2 or numpy is not the real package", allow_module_level=True)

from retina import backend_cuda, change_cuda, change_scan, fireflies_cuda, picture_checks, picture_cuda  # noqa: E402
from synapse.host import retina_worker as host  # noqa: E402
from synapse.sight import last, settings, turn, words  # noqa: E402
from synapse.sight.contract import CHANGED, UNCLEAR, Finding  # noqa: E402
from test_sight_change_cuda import FakeCuda, FakeMat  # noqa: E402
from test_sight_turn import Viewer, on  # noqa: E402,F401 - ``on`` sets sight up for a test

W, H, MB = 960, 540, 2**20
LEAD = "In the closing picture of the viewport, not a render: "
ALSO = "Also in the closing picture of the viewport, not a render: "
NOTHING = "nothing stands out from the background in the picture."
UNSURE_NOTHING = "could not tell if anything stands out from the background in the picture."
BLACK = "the picture is all black."
VERY_DARK = "no part of the picture is brighter than a very dark gray."
DARK = "no part of the picture is brighter than a dark gray. Could not tell if things can be made out."


# -- pictures, in the codes a screen shows (0 to 255) ------------------------------------

def flat(code, h=H, w=W):
    return np.full((h, w, 3), code, np.float32)


def grad(top, bottom, h=H, w=W):
    ramp = np.linspace(top, bottom, h, dtype=np.float32)[:, None, None]
    return np.repeat(np.repeat(ramp, w, 1), 3, 2)


def box(img, x, y, w, h, code):
    out = img.copy()
    out[y:y + h, x:x + w] = code
    return out


def stroke(img, code, draw):
    """``draw`` onto a mask, then lay ``code`` over the picture through it."""
    mask = np.zeros(img.shape[:2], np.uint8)
    draw(mask)
    a = (mask / 255.0)[:, :, None]
    return (img * (1 - a) + np.asarray(code, np.float32) * a).astype(np.float32)


def grid(img, code):
    def draw(m):
        for i in range(-10, 11):
            cv2.line(m, (W // 2 + i * 12, H // 2), (W // 2 + i * 96, H - 1), 255, 1, cv2.LINE_AA)
        for k in range(1, 7):
            y = int(H / 2 + H / 2 * (k / 6) ** 2) - 1
            cv2.line(m, (0, y), (W - 1, y), 255, 1, cv2.LINE_AA)
    return stroke(img, code, draw)


def wire(img, radius, code, n=8):
    def draw(m):
        for i in range(n):
            cv2.ellipse(m, (480, 270), (max(1, int(radius * abs(np.cos(i * np.pi / n)))), radius), 0, 0, 360, 255, 1,
                        cv2.LINE_AA)
            y = int(270 - radius + 2 * radius * (i + .5) / n)
            half = int(np.sqrt(max(radius * radius - (y - 270) ** 2, 0)))
            cv2.line(m, (480 - half, y), (480 + half, y), 255, 1, cv2.LINE_AA)
    return stroke(img, code, draw)


def hud(img, code):
    return stroke(img, code, lambda m: cv2.putText(m, "Persp  cam1  1,024 prims", (10, 24),
                                                   cv2.FONT_HERSHEY_SIMPLEX, .5, 255, 1, cv2.LINE_AA))


def outline(img, a, b, width):
    return stroke(img, (255, 220, 0), lambda m: cv2.rectangle(m, a, b, 255, width))


def soft_blob(amplitude):
    y, x = np.mgrid[0:H, 0:W]
    return flat(150) + amplitude * np.exp(-(((x - 480) / 110.) ** 4 + ((y - 280) / 90.) ** 4)).astype(np.float32)[..., None]


def noisy(code, sd):
    return np.clip(flat(code) + np.random.default_rng(1).normal(0, sd, (H, W, 3)), 0, 255).astype(np.float32)


MID, LOW = grad(70, 120), grad(20, 45)
HALF_EMPTY = box(grad(70, 120), 0, H // 2, W, H // 2, 0)
HALF_OBJECT = box(box(MID, 400, 300, 160, 140, 200), 0, H // 2, W, H // 2, 0)
DOTS = MID
for _x, _y in np.random.default_rng(3).integers((50, 300), (900, 500), (10, 2)):
    DOTS = box(DOTS, int(_x), int(_y), 4, 4, 200)


def lines_of(*said):
    return tuple((LEAD if i == 0 else ALSO) + s for i, s in enumerate(said))


# name, picture, the lines a careful person can accept (each entry is one whole block)
FINE = [
    ("black empty", flat(0), [(BLACK,)]),
    ("dark gradient empty", LOW, [(NOTHING, DARK)]),
    ("dark gradient, grid", grid(LOW, 80), [()]),
    ("mid gradient empty", MID, [(NOTHING,)]),
    ("mid gradient, grid", grid(MID, 150), [()]),
    ("mid gradient, faint grid", grid(MID, 108), [()]),
    ("far 8 px cube", box(MID, 600, 250, 8, 8, 235), [(UNSURE_NOTHING,)]),
    ("far 12 px cube", box(MID, 600, 250, 12, 12, 200), [()]),
    ("far 24 px cube", box(MID, 600, 250, 24, 24, 200), [()]),
    ("faint far crate", box(MID, 460, 290, 40, 30, 108), [()]),
    ("dim wireframe", wire(MID, 110, 112), [()]),
    ("clear wireframe", wire(MID, 110, 190), [()]),
    ("tiny wireframe", wire(MID, 6, 190, 4), [()]),
    ("night, one lamp", box(flat(8), 694, 144, 12, 12, 230), [(), (UNSURE_NOTHING,)]),
    ("night, lit floor", box(box(flat(6), 696, 146, 8, 8, 235), 200, 380, 400, 100, 30), [()]),
    ("black on black", box(flat(0), 350, 180, 260, 180, 3), [(VERY_DARK,)]),
    ("black chair on dark", box(flat(30), 350, 180, 260, 180, 0), [(VERY_DARK,)]),
    ("black chair on mid", box(MID, 350, 180, 260, 180, 0), [()]),
    ("fog, crate 8 codes off", box(flat(150), 380, 200, 200, 150, 158), [()]),
    ("white cyclorama, gray chair", box(flat(255), 380, 200, 200, 200, 120),
     [("could not tell if the picture is blown out: 92% of it is pure white or close to it.",)]),
    ("white cyclorama, white crate", box(flat(255), 380, 200, 200, 200, 252),
     [(NOTHING, "100% of the picture is pure white or close to it.")]),
    ("light cyclorama, faint crate", box(flat(246), 380, 200, 200, 200, 236), [(NOTHING,)]),
    ("black, HUD text", hud(flat(0), 255), [()]),
    ("empty dark, HUD text", hud(LOW, 200), [()]),
    ("black, bright border", box(box(box(box(flat(0), 0, 0, W, 1, 255), 0, H - 1, W, 1, 255), 0, 0, 1, H, 255),
                                 W - 1, 0, 1, H, 255), [()]),
    ("black, one hot pixel", box(flat(0), 500, 300, 1, 1, 255), [(), (UNSURE_NOTHING,)]),
    ("letterbox, empty", box(box(MID, 0, 0, W, 60, 0), 0, H - 60, W, 60, 0), [(NOTHING,)]),
    ("letterbox, dim object", box(box(box(flat(18), 0, 0, W, 60, 0), 0, H - 60, W, 60, 0), 400, 200, 160, 120, 36),
     [(VERY_DARK,)]),
    ("yellow selection outline", outline(flat(0), (400, 200), (560, 360), 2), [()]),
    ("small selection outline", outline(MID, (400, 200), (405, 205), 1), [(), (UNSURE_NOTHING,)]),
    ("noise on mid", noisy(110, 6), [(NOTHING,)]),
    ("noise on black", noisy(6, 3), [(VERY_DARK,)]),
    ("dim readable room", box(box(flat(14), 0, 300, W, 240, 30), 380, 200, 200, 160, 56), [(DARK,)]),
    ("dim low-contrast crate", box(flat(48), 380, 200, 200, 160, 60), [(DARK,)]),
    ("small picture, object", box(flat(90, 36, 64), 20, 10, 20, 15, 220), [()]),
    ("dim thin wireframe", wire(flat(40), 200, 62, 6), [(DARK,)]),
    ("far dots", DOTS, [()]),
    ("smooth ball", flat(100) + 80 * np.sqrt(np.clip(1 - ((np.mgrid[0:H, 0:W][1] - 480) ** 2 +
                                                          (np.mgrid[0:H, 0:W][0] - 270) ** 2) / 150. ** 2, 0, 1)
                                                     ).astype(np.float32)[..., None], [()]),
]

# name, picture, the sentence that is false about it
FALSE = [
    # a plain white column 200 px wide: edges that span the picture are thrown away
    ("full-height pillar", box(MID, 380, 0, 200, H, 220), NOTHING),
    # "add a ground plane" seen level: its one edge is a straight line across, so it is thrown away
    ("ground plane", box(MID, 0, 320, W, 220, 200), NOTHING),
    ("ground plane on flat gray", box(flat(60), 0, 300, W, 240, 180), NOTHING),
    # a long beam, both edges straight and full width
    ("wide beam", box(flat(90), 0, 240, W, 60, 230), NOTHING),
    ("two pillars", box(box(MID, 200, 0, 80, H, 230), 600, 0, 80, H, 20), NOTHING),
    # the lower half is not drawn yet: a black half stands against the gray
    ("half drawn, empty top", HALF_EMPTY, NOTHING),
    ("half drawn, object not drawn yet", HALF_OBJECT, NOTHING),
    # rows past the last whole block of 16 are never looked at (540 leaves 12)
    ("object along the bottom edge", box(MID, 300, H - 11, 300, 11, 220), NOTHING),
    # the same at the side: a 975 px wide viewport leaves 15 columns unread
    ("object along the right edge", box(flat(90, 551, 975), 960, 200, 15, 200, 235), NOTHING),
    # a soft shape 28 to 30 codes off the fog is in plain sight; no edge is not no object
    ("soft crate in fog", soft_blob(28), NOTHING),
    ("blurred crate in fog", cv2.GaussianBlur(box(flat(140), 380, 200, 200, 150, 170), (0, 0), 18), NOTHING),
]


def linear(codes):
    x = codes.astype(np.float64) / 255
    return np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4).astype(np.float32)


def write(path, codes=None, values=None, alpha=False):
    if str(path).endswith(".png"):
        cv2.imwrite(str(path), np.rint(codes).clip(0, 255).astype(np.uint8)[:, :, ::-1])
        return str(path)
    data = linear(codes) if values is None else values
    if alpha:
        data = np.dstack([data, np.ones(data.shape[:2], np.float32)])
    out = oiio.ImageOutput.create(str(path))
    assert out.open(str(path), oiio.ImageSpec(data.shape[1], data.shape[0], data.shape[2], "float"))
    assert out.write_image(data)
    out.close()
    return str(path)


def off_main(work):
    got = {}

    def run():
        try:
            got["out"] = work()
        except BaseException as exc:  # noqa: BLE001
            got["error"] = exc
    thread = threading.Thread(target=run)
    thread.start()
    thread.join(60)
    if "error" in got:
        raise got["error"]
    return got["out"]


@pytest.fixture
def worker(monkeypatch, tmp_path):
    """The real worker entry in its own process. The host wants a *.exe to exist; this Python runs."""
    stand_in = tmp_path / "python.exe"
    stand_in.write_bytes(b"")
    real = host._worker_argv
    monkeypatch.setattr(host, "_worker_argv", lambda _p, request: real(sys.executable, request))
    monkeypatch.setenv(host.ENV_VAR, str(stand_in))


def checked(tmp_path, picture=None, **how):
    name = how.pop("name", "a.exr")
    path = write(tmp_path / name, picture, **how)
    return off_main(lambda: host.run_check(path, roots=[str(tmp_path)], mode="viewport"))


@pytest.mark.parametrize("name, picture, accept", FINE, ids=[f[0] for f in FINE])
def test_a_line_that_holds(worker, tmp_path, name, picture, accept):
    index = [f[0] for f in FINE].index(name)
    got = words.closing_lines(checked(tmp_path, picture, name="a.png" if index % 5 == 0 else "a.exr",
                                      alpha=index % 3 == 0))
    # the two "nothing stands out" sentences were removed: each must be absent, the rest exact
    assert not [line for line in got if line.endswith((NOTHING, UNSURE_NOTHING))]
    assert got in [lines_of(*(s for s in said if s not in (NOTHING, UNSURE_NOTHING))) for said in accept]


@pytest.mark.parametrize("name, picture, false", FALSE, ids=[f[0] for f in FALSE])
def test_nothing_false_is_said(worker, tmp_path, name, picture, false):
    got = words.closing_lines(checked(tmp_path, picture))
    assert not [line for line in got if line.endswith(false)], got


@pytest.mark.parametrize("case", ["tiny", "all nan", "nan block on black", "all negative"])
def test_pictures_with_no_usable_pixels(worker, tmp_path, case):
    values = np.zeros((H, W, 3), np.float32)
    if case == "tiny":
        values = values[:20, :20]
    elif case == "all nan":
        values[:] = np.nan
    elif case == "nan block on black":
        values[100:120, 100:200] = np.nan
    else:
        values[:] = -1
    got = words.closing_lines(checked(tmp_path, values=values))
    want = {"tiny": ("The closing picture was not checked: the picture is too small to check.",),
            "all nan": ("The closing picture was not checked: too many pixels in the picture are not valid numbers.",)}
    assert got == want.get(case, lines_of(BLACK))


# -- the view changed: one picture, through a whole turn ----------------------------------

class Flipbook(Viewer):
    """The viewer moved during the turn; each look writes the next of ``after``."""

    def __init__(self, after, **over):
        super().__init__(differs="the view moved", **over)
        self.after = list(after)

    def take(self, folder, tag, like=None):
        shot = super().take(folder, tag, like)
        picture = self.after.pop(0) if tag.startswith("after") else MID
        return type(shot)(write(Path(folder) / (tag + ".exr"), picture), shot.view, shot.took_ms)


def a_turn(viewer, between=lambda: None, compare=None):
    def work():
        sight = turn.TurnSight(viewer, compare, lambda _s: None)
        sight.before()
        between()
        return sight.closing(changed=("/stage/crate",))
    return off_main(work)


def test_a_viewport_still_drawing_is_not_said_to_hold_nothing(worker, on):  # noqa: F811
    # the two after pictures differ, so it is still drawing; only the later one is read
    less = box(MID, 0, H // 4, W, 3 * H // 4, 0)
    note = a_turn(Flipbook([less, HALF_OBJECT]))
    assert not [line for line in note.lines if line.endswith(NOTHING)], note.lines


def test_a_moved_view_of_an_empty_stage_says_nothing_about_the_picture(worker, on):  # noqa: F811
    # was: ..._says_so. The "nothing stands out" line was removed
    note = a_turn(Flipbook([MID, MID]))
    assert note.lines == ("The view changed, so the pictures were not compared: the view moved.",)


def test_sight_switched_off_during_the_turn_looks_no_further(worker, on, monkeypatch):  # noqa: F811
    # closing() never asks again whether sight is on: it takes two more pictures and reports
    viewer = Flipbook([MID, MID])
    note = a_turn(viewer, between=lambda: monkeypatch.setenv(settings.ON_ENV, "0"))
    assert note is None, (note.lines, [c[1] for c in viewer.log if c[0] == "take"])


# -- a worker that fails, and hosts and workers of different ages --------------------------

BROKEN = {
    "crash": "import os; os._exit(9)",
    "timeout": "import time; time.sleep(30)",
    "garbage on stdout, no result": "print('not json')",
    "a flood on stdout": "import sys; sys.stdout.write('x' * 200000); sys.stdout.flush()",
    "garbage result": "import sys; open(sys.argv[1][:-5] + '.result.json', 'w').write('{{{')",
}


@pytest.mark.parametrize("case", BROKEN)
def test_a_broken_worker_ends_in_could_not(monkeypatch, tmp_path, worker, case):
    monkeypatch.setattr(host, "_worker_argv", lambda _p, request: [sys.executable, "-c", BROKEN[case], request])
    path = write(tmp_path / "a.exr", MID)
    got = off_main(lambda: host.run_check(path, roots=[str(tmp_path)], mode="viewport", timeout=2))
    (line,) = words.closing_lines(got)
    assert line.startswith("The closing picture was not checked: ")
    finding = off_main(lambda: host.run_change([path], [path], roots=[str(tmp_path)], mode="viewport",
                                               look=True, timeout=2))
    assert finding.status == UNCLEAR and finding.checks == ()


def test_an_old_worker_gives_a_new_host_no_line(monkeypatch, tmp_path, worker):
    old = tmp_path / "old"
    tar = subprocess.run(["git", "archive", "819ed17", "retina"], cwd=ROOT, capture_output=True)
    if tar.returncode:
        pytest.skip("the older commit is not here")
    with tarfile.open(fileobj=io.BytesIO(tar.stdout)) as archive:
        archive.extractall(old, filter="data")
    monkeypatch.setattr(host, "_REPO_ROOT", str(old))
    path = write(tmp_path / "a.exr", flat(0))
    finding = off_main(lambda: host.run_change([path], [path], roots=[str(tmp_path)], mode="viewport", look=True))
    assert finding.status == "unchanged" and finding.checks == ()


@pytest.mark.parametrize("look", [None, [], {}, {"why": "", "checks": [], "ran_on": "cpu"},
                                  {"why": "", "checks": [{"name": "dark", "answer": "fault", "why": "x"}], "ran_on": "cpu"},
                                  {"why": "", "checks": [{"name": "new one", "answer": "fault"}], "ran_on": "cpu"}])
def test_a_missing_or_damaged_look_adds_nothing(look):
    assert host._checks(look) == ()


# -- the card -------------------------------------------------------------------------------

class Card:
    """What is allocated on a fake card, and when the free memory was read."""

    def __init__(self, monkeypatch, takes_at_upload=0):
        self.events, self.free = [], 64 * 1024 * MB
        card = self

        class Mat(FakeMat):
            def __init__(self, height, width, kind):
                super().__init__(height, width, kind)
                card.events.append(("alloc", self.a.nbytes))

            def upload(self, a):
                card.free -= takes_at_upload            # another program, just before the images go up
                super().upload(a)

        class Cuda(FakeCuda):
            GpuMat = Mat

            def addWeighted(self, a, alpha, b, beta, gamma, dst):
                dst.a[...] = a.a * np.float32(alpha) + b.a * np.float32(beta) + np.float32(gamma)

            def threshold(self, a, limit, top, _how, dst):
                dst.a[...] = np.where(a.a > np.float32(limit), top, 0)

            def multiply(self, a, b, dst):
                dst.a[...] = a.a * b.a

            def createSeparableLinearFilter(self, _s, _d, row, col, rowBorderMode, columnBorderMode, anchor=(-1, -1)):
                return super().createSeparableLinearFilter(_s, _d, row, col, anchor, rowBorderMode, columnBorderMode)

        def read():
            card.events.append(("read", card.free))
            return card.free

        monkeypatch.setattr(cv2, "cuda", Cuda(), raising=False)
        monkeypatch.setattr(backend_cuda, "free_memory", read)
        monkeypatch.setattr(picture_cuda, "MIN_PIXELS", 1)
        monkeypatch.setattr(change_cuda, "MIN_PIXELS", 1)

    def after_last_read(self):
        last_read = max(i for i, e in enumerate(self.events) if e[0] == "read")
        return sum(size for what, size in self.events[last_read:] if what == "alloc")


PICTURE = np.random.default_rng(0).random((256, 320, 3)).astype(np.float32)


def run_picture():
    return picture_checks.look(PICTURE, mode="render")


def run_change_step():
    return change_scan.compare([PICTURE], [PICTURE * .5], mode="render")


@pytest.mark.parametrize("run", [run_picture, run_change_step], ids=["picture checks", "comparison"])
def test_the_card_is_looked_at_again_once_the_images_are_on_it(monkeypatch, run):
    # still_room() runs before the 3-channel images are allocated or uploaded, not after
    card = Card(monkeypatch)
    assert run()["ran_on"] == "gpu"
    assert card.after_last_read() == 0, "%d bytes a pixel went on after the last reading" % (
        card.after_last_read() // PICTURE[..., 0].size)


@pytest.mark.parametrize("run", [run_picture, run_change_step], ids=["picture checks", "comparison"])
def test_memory_taken_before_the_upload_sends_the_picture_to_the_cpu(monkeypatch, run):
    # another program takes all but 100 MB as the upload starts; nobody reads the card again
    card = Card(monkeypatch, takes_at_upload=64 * 1024 * MB - 100 * MB)
    got = run()
    assert got["ran_on"] == "cpu" and got["why_cpu"], (got["ran_on"], card.free // MB)


@pytest.mark.parametrize("run", [run_picture, run_change_step], ids=["picture checks", "comparison"])
def test_a_reading_that_stops_working_means_the_cpu_and_says_so(monkeypatch, run):
    Card(monkeypatch)
    reads = []

    def free():
        reads.append(1)
        if len(reads) > 1:
            raise OSError("gone")
        return 64 * 1024 * MB
    monkeypatch.setattr(backend_cuda, "free_memory", free)
    got = run()
    assert got["ran_on"] == "cpu" and "gone" in got["why_cpu"]


def test_a_reading_that_is_too_high_cannot_be_caught(monkeypatch):
    # not a fault of this code, but the limit of it: the card is used and the answer says "gpu"
    Card(monkeypatch)
    assert run_picture()["ran_on"] == "gpu"


@pytest.mark.parametrize("height, fireflies_mb", [(2160, 2113), (2880, 2305)])
def test_the_firefly_room_is_the_arithmetic(height, fireflies_mb):
    pixels = 3840 * height
    assert fireflies_cuda._BYTES_PER_PIXEL == 4 * (13 + 3) + 9
    need = pixels * fireflies_cuda._BYTES_PER_PIXEL + fireflies_cuda._MEMORY_MARGIN + backend_cuda.LEAVE_FREE
    assert need // MB == fireflies_mb
    # the single-picture checks and the comparison never reach the card at these sizes
    assert pixels < change_cuda.MIN_PIXELS < picture_cuda.MIN_PIXELS


def test_a_pillar_just_added_is_not_reported_as_new_and_as_nothing(worker, tmp_path):
    # same view: one block says the picture changed, then that nothing stands out in it
    before = write(tmp_path / "before.exr", MID)
    after = write(tmp_path / "after.exr", box(MID, 380, 0, 200, H, 220))
    finding = off_main(lambda: host.run_change([before], [after], roots=[str(tmp_path)], mode="viewport", look=True))
    block = words.viewport_lines(finding) + words.closing_lines(finding.checks)
    assert finding.status == CHANGED
    assert not [line for line in block if line.endswith(NOTHING)], block
