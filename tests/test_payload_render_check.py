"""Setup carries the render check's own Python files and nothing they run on.

Owner answer 2026-12-22 (ADR-0002): five files of ``retina/`` join the payload.
The picture comparison of docs/SIGHT.md adds two. OpenCV,
NVIDIA files, models, test pictures and the worker's own Python do not. The names come
from the builder's own rule over the tracked files, as in ``test_shipped_import_map.py``.
"""
from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
_INSTALLER = str(ROOT / "installer")
sys.path.insert(0, _INSTALLER)
try:
    import build_payload  # noqa: E402 -- constants and functions only
finally:
    sys.path.remove(_INSTALLER)

RENDER_CHECK = {
    "retina/worker_entrypoint.py", "retina/firefly_scan.py", "retina/frame_reader.py",
    "retina/fireflies_cuda.py", "retina/backend_cuda.py",
    "retina/change_scan.py", "retina/change_cuda.py",
    "retina/picture_checks.py", "retina/picture_cuda.py", "retina/sequence.py",
}
# A path part that belongs to OpenCV, OpenImageIO, NVIDIA or a model runtime.
_PACKAGE = re.compile(
    r"^(lib)?(cv2|opencv|openimageio|oiio|nvidia|nvcuda|cudnn|cudart|cublas|cufft|npp[a-z]|nvjpeg|"
    r"nvcuvid|nvencode|torch|onnxruntime|tensorrt|cupy)", re.I)
_SUFFIX = {
    ".dll": "a library", ".whl": "a wheel", ".exe": "a program",
    ".onnx": "a model", ".pt": "a model", ".pth": "a model", ".safetensors": "a model",
    ".gguf": "a model", ".caffemodel": "a model", ".pb": "a model",
    ".exr": "a picture", ".tif": "a picture", ".tiff": "a picture", ".hdr": "a picture",
}


def _problem(name):
    path = Path(name)
    if any(_PACKAGE.match(part) for part in path.parts):
        return f"{name}: OpenCV, NVIDIA or model runtime"
    if path.suffix.lower() in _SUFFIX:
        return f"{name}: {_SUFFIX[path.suffix.lower()]}"
    if name.startswith("retina/") and path.suffix not in (".py", ".toml"):
        return f"{name}: not source"
    return None


def _shipped():
    out = subprocess.run(["git", "-c", "safe.directory=" + ROOT.as_posix(), "-C", str(ROOT),
                          "ls-files", "-z"], capture_output=True, check=True)
    return {n for n in out.stdout.decode("utf-8").split("\0") if n and build_payload.permitted(n)}


def test_setup_carries_every_file_the_worker_loads():
    shipped = _shipped()
    assert RENDER_CHECK <= shipped
    # Follow the worker's own imports: a module it needs and Setup lacks would only show
    # up on an installed seat.
    pending, seen = ["retina/worker_entrypoint.py"], set()
    while pending:
        rel = pending.pop()
        if rel in seen:
            continue
        seen.add(rel)
        for node in ast.walk(ast.parse((ROOT / rel).read_bytes(), filename=rel)):
            names = []
            if isinstance(node, ast.ImportFrom) and (node.level or (node.module or "").startswith("retina")):
                module = (node.module or "").removeprefix("retina").lstrip(".")
                names = [module] if module else [a.name for a in node.names]
            elif isinstance(node, ast.Import):
                names = [a.name.partition(".")[2] for a in node.names if a.name.startswith("retina.")]
            pending += [f"retina/{n}.py" for n in names if (ROOT / f"retina/{n}.py").is_file()]
    assert RENDER_CHECK <= seen, "the walk no longer reaches the render check"
    assert seen <= shipped, f"the worker loads files Setup lacks: {sorted(seen - shipped)}"


def test_setup_carries_no_opencv_nvidia_file_model_or_test_picture():
    names = _shipped() | set(build_payload.WHEELS)
    problems = [p for p in map(_problem, sorted(_shipped())) if p]
    problems += [w for w in build_payload.WHEELS if _PACKAGE.match(w)]
    assert names and not problems, "; ".join(problems)


@pytest.mark.parametrize("name", [
    "retina/setup_venv.ps1", "retina/setup_venv.py", "retina/requirements.txt",
    "retina/tests/fixtures/exr_synth.py", "retina/new_module.py",
])
def test_the_rest_of_retina_stays_out(name):
    assert not build_payload.permitted(name)


@pytest.mark.parametrize("name", [
    "python/synapse/_vendor/cv2/__init__.py", "python/synapse/_vendor/opencv_python-5.1.dist-info/METADATA",
    "python/synapse/panel/nppc64_12.dll", "python/synapse/_vendor/nvidia/__init__.py",
    "python/synapse/opencv_world510.dll", "shared/cudart64_13.dll", "shared/model.onnx",
    "houdini/test_frame.exr", "python/synapse/_vendor/OpenImageIO/__init__.py", "retina/marked.png",
])
def test_the_keep_out_rule_sees_each_kind(name):
    assert _problem(name)
