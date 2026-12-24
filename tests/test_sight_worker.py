"""Sight's two worker ops, ``change`` and ``hello``, on both sides of the process line.

The host side runs anywhere: stand-in commands take the worker's place. Tests that need
the real worker run it with this Python when it has cv2 and OpenImageIO, or with the one
``SYNAPSE_RETINA_WORKER_PYTHON`` names; elsewhere they skip.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT / "python"), str(ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import synapse.host.retina_worker as rw  # noqa: E402
from retina import worker_entrypoint as we  # noqa: E402
from synapse.sight import contract  # noqa: E402

ENV = rw.ENV_VAR


def off_main(fn, *args, **kwargs):
    box = {}

    def target():
        try:
            box["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - re-raised on the caller's thread
            box["error"] = exc

    t = threading.Thread(target=target)
    t.start()
    t.join(120)
    if "error" in box:
        raise box["error"]
    return box["value"]


def exe_for(python, tmp_path):
    if python.lower().endswith(".exe"):
        return python
    link = tmp_path / "bin" / "python.exe"
    link.parent.mkdir(exist_ok=True)
    if not link.exists():
        link.symlink_to(python)
    return str(link)


@pytest.fixture
def stand_in(monkeypatch, tmp_path):
    if os.path.basename(sys.executable).lower().startswith(("hython", "houdini", "hindie", "happrentice")):
        pytest.skip("Houdini's own Python cannot start the way the worker is started")
    monkeypatch.setenv(ENV, exe_for(sys.executable, tmp_path))


@pytest.fixture(autouse=True)
def no_saved_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("SYNAPSE_SIGHT_SETTINGS", str(tmp_path / "no-sight.json"))


# ------------------------------------------------------------------ which Python


def test_the_environment_variable_wins_over_the_saved_python(monkeypatch):
    from synapse.sight import settings

    monkeypatch.setattr(settings, "saved_python", lambda: "C:/saved/python.exe")
    monkeypatch.setenv(ENV, "C:/env/python.exe")
    assert rw.configured_python() == "C:/env/python.exe"
    monkeypatch.delenv(ENV)
    assert rw.configured_python() == "C:/saved/python.exe"


def test_no_settings_module_or_a_broken_one_means_not_set_up(monkeypatch):
    monkeypatch.delenv(ENV, raising=False)
    monkeypatch.setitem(sys.modules, "synapse.sight.settings", None)
    assert rw.configured_python() == ""
    broken = type(sys)("settings")
    broken.saved_python = lambda: 1 / 0
    monkeypatch.setitem(sys.modules, "synapse.sight.settings", broken)
    assert rw.configured_python() == ""


# ------------------------------------------------------------------ the answer, from stand-ins

_WORKER = r'''
import json, sys
path = sys.argv[1]
req = json.load(open(path, encoding="utf-8"))
check = {"name": "picture_change", "pass": True, "detail": "compared"}
base = {"protocol": req["protocol"], "request_id": req["request_id"], "op": req["op"], "status": "ok",
        "code": None, "pass": True, "reason": None, "check": check, "mask_path": None,
        "event": {"ch": "perception", "tier": 1, "checks": [check], "verdict": "pass"}}
region = {"box": [0.1, 0.2, 0.3, 0.4], "share": 0.01, "kind": "brighter", "stops": 0.5, "points": [[0.2, 0.3]]}
finding = {"status": "changed", "why": "", "share": 0.01, "regions": [region], "more_regions": 1,
           "whole_picture": False, "tiny": False, "picture": req.get("picture", ""), "ran_on": "cpu", "took_ms": 3.0}
base["finding"] = finding
#EDIT#
json.dump(base, open(path[:-5] + ".result.json", "w", encoding="utf-8"))
'''


@pytest.fixture
def answers(stand_in, monkeypatch, tmp_path):
    """Make the worker a script that answers well, then applies ``edit``."""
    def install(edit=""):
        script = tmp_path / "stand_in_worker.py"
        script.write_text(_WORKER.replace("#EDIT#", edit), encoding="utf-8")
        monkeypatch.setattr(rw, "_worker_argv", lambda python, request: [python, str(script), request])

    return install


def run(tmp_path, **kwargs):
    kwargs = {"roots": [str(tmp_path)], "mode": "render", **kwargs}
    return off_main(rw.run_change, [str(tmp_path / "a.exr")], [str(tmp_path / "b.exr")], **kwargs)


def test_a_good_answer_becomes_a_finding(answers, tmp_path):
    answers()
    got = run(tmp_path, picture=str(tmp_path / "c.png"))
    assert isinstance(got, contract.Finding)
    assert got.regions == (contract.Region((0.1, 0.2, 0.3, 0.4), 0.01, "brighter", 0.5, ((0.2, 0.3),)),)
    assert (got.status, got.more_regions, got.ran_on, got.picture) == (
        contract.CHANGED, 1, "cpu", str(tmp_path / "c.png"))
    assert got.took_ms > 3.0        # the whole run, not only the comparing


@pytest.mark.parametrize("edit", [
    "del base['finding']", "finding['status'] = 'fine'", "finding['why'] = 'because'",
    "finding['status'] = 'unclear'", "finding['regions'] = []", "finding['regions'] = [region] * 7",
    "region['kind'] = 'moved'", "region['box'] = [0.3, 0, 0.1, 1]", "region['box'] = [0, 0, 1, 2]",
    "region['points'] = [[0.1, 0.1]] * 4", "region['points'] = [[0.1, True]]", "region['stops'] = 'one'",
    "finding['more_regions'] = -1", "finding['share'] = 2", "finding['share'] = True",
    "finding['tiny'] = 1", "finding['ran_on'] = 'card'", "finding['picture'] = '/elsewhere/x.png'",
    "base['request_id'] = 'x'", "base['op'] = 'fireflies'", "raise SystemExit(4)", "base = [1]",
    "finding['share'] = float('nan')",
])
def test_a_bad_answer_is_unclear_and_never_unchanged(answers, tmp_path, edit):
    answers(edit)
    got = run(tmp_path)
    assert got.status == contract.UNCLEAR and got.why and not got.regions


@pytest.mark.parametrize("code, says", [
    ("unavailable", "OpenCV"), ("not_found", "no longer there"), ("too_large", "too large"), ("whatever", "problem")])
def test_a_worker_failure_reads_in_plain_words(answers, tmp_path, code, says):
    answers("check.update({'pass': None}); base.update({'status': 'error', 'code': %r, 'pass': None, "
            "'reason': 'ImportError: x'}); base['event']['verdict'] = 'inconclusive'" % code)
    got = run(tmp_path)
    assert got.status == contract.UNCLEAR and says in got.why
    assert "Error" not in got.why and "worker" not in got.why


def test_a_slow_worker_is_stopped(answers, tmp_path):
    answers("import time; time.sleep(60)")
    got = run(tmp_path, timeout=1.0)
    assert got.status == contract.UNCLEAR and "too long" in got.why


def test_not_set_up_is_unclear(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV, raising=False)
    assert "no Python with OpenCV" in run(tmp_path).why


@pytest.mark.parametrize("kwargs", [{"timeout": 0}, {"timeout": "x"}, {"timeout": True}, {"roots": None},
                                    {"roots": "C:/"}, {"picture": 7}, {"mode": object()}])
def test_bad_arguments_are_unclear_not_an_exception(answers, tmp_path, kwargs):
    answers()
    assert run(tmp_path, **kwargs).status == contract.UNCLEAR


def test_the_main_thread_is_refused(tmp_path):
    with pytest.raises(rw.MainThreadRefused):
        rw.run_change([], [], roots=[], mode="render")
    with pytest.raises(rw.MainThreadRefused):
        rw.run_hello("x")


def test_hello_refuses_what_is_not_a_python_exe(tmp_path):
    (tmp_path / "python.bat").write_text("")
    for path in ("", "python.exe", str(tmp_path / "gone.exe"), str(tmp_path / "python.bat"), None):
        got = off_main(rw.run_hello, path)
        assert got["ok"] is False and got["why"] and got["gpu"] is False


# ------------------------------------------------------------------ the worker's own rules


def request(tmp_path, **fields):
    body = {"protocol": we.PROTOCOL, "request_id": "r1", "op": "change", "roots": [str(tmp_path / "in")],
            "before": [str(tmp_path / "in" / "a.exr")], "after": [str(tmp_path / "in" / "b.exr")],
            "mode": "render", "picture": "", **fields}
    path = tmp_path / "request.json"
    path.write_text(json.dumps(body), encoding="utf-8")
    return we.handle(str(path))


@pytest.fixture
def folder(tmp_path):
    (tmp_path / "in").mkdir()
    (tmp_path / "out").mkdir()
    for name in ("in/a.exr", "in/b.exr", "out/a.exr"):
        (tmp_path / name).write_bytes(b"not a picture")
    return tmp_path


def test_the_worker_runs_these_ops_and_no_others():
    assert we.ALLOWED_OPS | we.SIGHT_OPS == {"fireflies", "change", "check", "sequence", "hello"}
    assert we.CHECK_NAMES == rw.CHECK_NAMES and set(we.CHECK_NAMES) == we.ALLOWED_OPS | we.SIGHT_OPS


@pytest.mark.parametrize("fields, code", [
    ({"protocol": "other"}, "bad_request"), ({"roots": []}, "bad_request"), ({"roots": ["rel"]}, "bad_request"),
    ({"before": []}, "bad_request"), ({"before": "x"}, "bad_request"), ({"after": ["b.exr"]}, "bad_request"),
    ({"after": [3]}, "bad_request"), ({"mode": "film"}, "bad_request"), ({"mode": []}, "bad_request"),
    ({"picture": 5}, "bad_request"), ({"picture": "c.png"}, "unsafe_picture_path"),
])
def test_bad_change_requests_are_refused(folder, fields, code):
    got = request(folder, **fields)
    assert (got["status"], got["code"], got["pass"]) == ("refused", code, None)
    assert "finding" not in got


def test_too_many_pictures_and_other_file_types_are_refused(folder):
    a = str(folder / "in" / "a.exr")
    assert request(folder, before=[a] * 5)["code"] == "bad_request"
    assert request(folder, before=[str(folder / "in" / "a.jpg")])["code"] == "bad_request"


def test_every_path_has_to_be_inside_a_root(folder):
    out = str(folder / "out" / "a.exr")
    dots = str(folder / "in" / ".." / "out" / "a.exr")
    for fields in ({"before": [out]}, {"after": [str(folder / "in" / "b.exr"), out]}, {"before": [dots]},
                   {"picture": str(folder / "out" / "c.png")}, {"picture": str(folder / "in" / ".." / "out" / "c.png")}):
        assert request(folder, **fields)["code"] == "outside_roots", fields


def test_a_link_out_of_the_root_is_not_followed(folder):
    link = folder / "in" / "link.exr"
    try:
        link.symlink_to(folder / "out" / "a.exr")
        (folder / "in" / "c.png").symlink_to(folder / "out" / "c.png")
        (folder / "in" / "sub").symlink_to(folder / "out", target_is_directory=True)
    except OSError:
        pytest.skip("this system does not allow symbolic links here")
    assert request(folder, before=[str(link)])["code"] == "outside_roots"
    assert request(folder, picture=str(folder / "in" / "c.png"))["code"] == "unsafe_picture_path"
    assert request(folder, picture=str(folder / "in" / "sub" / "c.png"))["code"] == "outside_roots"
    assert not (folder / "out" / "c.png").exists()


def test_the_picture_cannot_be_a_hard_link_a_folder_or_an_input(folder):
    os.link(folder / "out" / "a.exr", folder / "in" / "hard.png")
    (folder / "in" / "dir.png").mkdir()
    (folder / "in" / "x.png").write_bytes(b"x")
    for name in ("hard.png", "dir.png"):
        assert request(folder, picture=str(folder / "in" / name))["code"] == "unsafe_picture_path", name
    assert request(folder, before=[str(folder / "in" / "x.png")],
                   picture=str(folder / "in" / "x.png"))["code"] == "unsafe_picture_path"
    assert request(folder, picture=str(folder / "in" / "c.exr"))["code"] == "unsafe_picture_path"


def test_the_worker_loads_the_comparison_only_when_asked():
    tree = ast.parse((ROOT / "retina" / "worker_entrypoint.py").read_bytes())
    top = {n.module for n in tree.body if isinstance(n, ast.ImportFrom)}
    assert not {"retina.change_scan", "retina.change_cuda", "retina.picture_checks"} & top


@pytest.mark.parametrize("fields, code", [
    ({"look_at": "a.exr"}, "bad_request"), ({"look_at": None}, "bad_request"), ({"mode": "film"}, "bad_request"),
    ({"subject": [0, 0, 1]}, "bad_request"), ({"subject": [0, 0, 2, 1]}, "bad_request"),
    ({"subject": [.5, 0, .4, 1]}, "bad_request"), ({"subject": [True, 0, 1, 1]}, "bad_request"), ({"roots": []}, "bad_request"),
])
def test_bad_check_requests_are_refused(folder, fields, code):
    inside = {"op": "check", "look_at": str(folder / "in" / "a.exr"), "mode": "render", "subject": None}
    got = request(folder, **{**inside, **fields})
    assert (got["status"], got["code"], got["pass"]) == ("refused", code, None) and "look" not in got
    dots = str(folder / "in" / ".." / "out" / "a.exr")
    assert request(folder, **{**inside, "look_at": dots})["code"] == "outside_roots"


LOOK = {"why": "", "ran_on": "cpu", "checks": [{"name": "dark", "answer": "ok", "top": .5}]}


@pytest.mark.parametrize("look", [
    None, {**LOOK, "checks": []}, {**LOOK, "why": "x"}, {**LOOK, "ran_on": "tpu"},
    {**LOOK, "checks": [{"name": "taste", "answer": "ok"}]}, {**LOOK, "checks": [{"name": "dark", "answer": "fine"}]},
    {**LOOK, "checks": [{"name": "bright", "answer": "fault"}]},
    {**LOOK, "checks": [{"name": "dark", "answer": "ok", "top": "<b>"}]},
])
def test_a_damaged_look_is_not_used(look):
    assert rw._bad_look(LOOK) is None and rw._bad_look(look)


def test_a_check_without_a_worker_says_so(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV, raising=False)
    (check,) = off_main(rw.run_check, str(tmp_path / "a.exr"), roots=[str(tmp_path)], mode="render")
    assert (check.name, check.answer) == ("picture", contract.UNSURE) and "OpenCV" in check.facts["why"]
    with pytest.raises(rw.MainThreadRefused):
        rw.run_check("a.exr", roots=["."], mode="render")


# ------------------------------------------------------------------ the real worker

_HAS_CV2 = all(importlib.util.find_spec(m) for m in ("cv2", "OpenImageIO", "numpy"))
# The host starts only an .exe. Off Windows a link named python.exe beside the interpreter
# does; one placed anywhere else would lose its virtual environment.
_BESIDE = os.path.join(os.path.dirname(sys.executable), "python.exe")
_REAL = os.environ.get(ENV) or (_BESIDE if _HAS_CV2 else "")
real = pytest.mark.skipif(not (_REAL and os.path.isfile(_REAL)),
                          reason="needs a python.exe with cv2 and OpenImageIO")

# Run by the worker's Python, so the test itself needs no cv2.
_MAKE = r'''
import sys
import numpy as np, cv2, OpenImageIO as oiio
folder = sys.argv[1]
def png(name, img): assert cv2.imwrite(folder + "/" + name, img)
def exr(name, img, x=0, y=0, full=None):
    h, w, n = img.shape
    spec = oiio.ImageSpec(w, h, n, "half")
    spec.x, spec.y = x, y
    spec.full_width, spec.full_height = full or (w, h)
    out = oiio.ImageOutput.create(folder + "/" + name)
    assert out.open(folder + "/" + name, spec) and out.write_image(img); out.close()
a = np.full((270, 480, 3), 100, np.uint8); a[60:200, 40:140] = (60, 60, 160)
b = a.copy(); b[27:81, 336:432] = (30, 200, 30)
png("a.png", a); png("b.png", b)
png("b16.png", b.astype(np.uint16) * 257)
png("a_alpha.png", cv2.cvtColor(a, cv2.COLOR_BGR2BGRA)); png("grey.png", a[:, :, 0])
rng = np.random.default_rng(1)
lin = np.full((270, 480, 3), 0.2, np.float32)
n = lambda: (lin * rng.normal(1, 0.05, lin.shape)).astype(np.float32)
one, two = n(), n(); two[100:200, 100:300] *= 2
exr("a.exr", np.dstack([one, one[:, :, :1]])); exr("b.exr", np.dstack([two, two[:, :, :1]]))
exr("b_crop.exr", two[50:250, 50:400], 50, 50, (480, 270)); exr("a_crop.exr", one[50:250, 50:400], 50, 50, (480, 270))
'''


@pytest.fixture(scope="module")
def pictures(tmp_path_factory):
    folder = tmp_path_factory.mktemp("pictures")
    done = subprocess.run([_REAL, "-E", "-s", "-c", _MAKE, str(folder)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return folder


@pytest.fixture
def compare(pictures, monkeypatch):
    monkeypatch.setenv(ENV, _REAL)

    def go(before, after, mode="viewport", **kwargs):
        full = [[str(pictures / n) for n in names.split()] for names in (before, after)]
        return off_main(rw.run_change, *full, roots=[str(pictures)], mode=mode, timeout=60, **kwargs)

    return go


@real
def test_real_viewport_pictures(compare, pictures):
    picture = pictures / "comparison.png"
    got = compare("a.png a.png", "b.png b.png", picture=str(picture))
    assert got.status == contract.CHANGED, got
    (region,) = got.regions
    assert region.box == pytest.approx((0.7, 0.1, 0.9, 0.3), abs=0.01) and region.stops is None
    assert got.ran_on == "cpu" and got.picture == str(picture)
    head = picture.read_bytes()[:24]
    assert head[:8] == b"\x89PNG\r\n\x1a\n" and int.from_bytes(head[16:20], "big") <= 1600
    assert [p.name for p in pictures.glob("*.part")] == []
    # Written over by the next one, which is how the host uses it.
    assert compare("a.png", "a.png", picture=str(picture)).status == contract.UNCHANGED


@real
def test_real_16_bit_alpha_and_gray_pictures_read_the_same(compare):
    assert compare("b.png b.png", "b16.png b16.png").status == contract.UNCHANGED
    assert compare("a.png a.png", "a_alpha.png a_alpha.png").status == contract.UNCHANGED
    assert compare("grey.png grey.png", "grey.png grey.png").status == contract.UNCHANGED


@real
def test_real_renders_and_crops_of_the_same_frame(compare):
    # A crop keeps its place: positions are in the whole frame, not in the stored part.
    for names in (("a.exr", "b.exr"), ("a_crop.exr", "b_crop.exr")):
        got = compare(*names, mode="render")
        assert got.status == contract.CHANGED, got
        assert got.regions[0].box == pytest.approx((100 / 480, 100 / 270, 300 / 480, 200 / 270), abs=0.02)


@real
@pytest.mark.parametrize("name, data, says", [
    ("gone.png", None, "no longer there"), ("bad.png", b"not a png", "could not be read"),
    ("bad.exr", b"not an exr", "could not be read"),
    ("huge.png", b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR" + (60000).to_bytes(4, "big") * 2 + b"\x08\x02\0\0\0\0\0\0\0", "too large"),
])
def test_real_unreadable_pictures(compare, pictures, name, data, says):
    if data is not None:
        (pictures / name).write_bytes(data)
    got = compare("a.png", name)
    assert got.status == contract.UNCLEAR and says in got.why


@real
def test_real_different_sizes(compare, pictures):
    got = compare("a.png", "a.exr")
    assert got.status in (contract.CHANGED, contract.UNCLEAR)      # same size, different picture
    subprocess.run([_REAL, "-c", "import cv2,sys; cv2.imwrite(sys.argv[2], cv2.imread(sys.argv[1])[:100])",
                    str(pictures / "a.png"), str(pictures / "short.png")], check=True)
    got = compare("a.png", "short.png", picture=str(pictures / "none.png"))
    assert "not the same size" in got.why and got.picture == "" and not (pictures / "none.png").exists()


@real
def test_real_hello():
    got = off_main(rw.run_hello, _REAL, 60)
    assert got["ok"] is True and got["why"] == "" and got["opencv"][0].isdigit()
    assert isinstance(got["gpu"], bool) and (got["gpu"] or got["gpu_name"] == "")


def test_hello_from_a_python_without_opencv_says_what_is_missing(stand_in, tmp_path):
    if _HAS_CV2:
        pytest.skip("this Python has OpenCV")
    got = off_main(rw.run_hello, exe_for(sys.executable, tmp_path), 60)
    assert got["ok"] is False and "OpenCV" in got["why"]


@real
def test_the_real_worker_checks_one_picture(pictures, monkeypatch):
    monkeypatch.setenv(ENV, _REAL)
    look = lambda name, mode, **k: {c.name: c for c in off_main(  # noqa: E731
        rw.run_check, str(pictures / name), roots=[str(pictures)], mode=mode, timeout=60, **k)}
    got = look("b.png", "viewport", subject=(.7, .1, .9, .3))
    assert {n: c.answer for n, c in got.items()} == dict.fromkeys(("empty", "dark", "bright", "subject"), "ok")
    assert look("b.png", "viewport", subject=(.3, .7, .6, .95))["subject"].answer == "fault"
    assert "noise" in look("b_crop.exr", "render")
    (gone,) = look("none.png", "viewport").values()
    assert gone.name == "picture" and "no longer there" in gone.facts["why"]
