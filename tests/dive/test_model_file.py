"""The reader against the real ``onnx`` package and ONNX Runtime, and against files that are broken."""
import os
import random
import time

import numpy as np
import pytest

onnx = pytest.importorskip("onnx")
pytest.importorskip("onnxruntime")
import onnx_models as M  # noqa: E402
import onnxruntime  # noqa: E402
from synapse.dive import model_file as R  # noqa: E402

onnxruntime.set_default_logger_severity(4)
MODELS = M.many()


def write(tmp_path, model, name="model.onnx"):
    path = tmp_path / name
    path.write_bytes(model if isinstance(model, bytes) else model.SerializeToString())
    return str(path)


def _graphs(graph):
    yield graph
    for node in graph.node:
        for a in node.attribute:
            for inner in [*([a.g] if a.HasField("g") else ()), *a.graphs]:
                yield from _graphs(inner)


def _shape(tensor):
    if not tensor.HasField("shape"):
        return None
    out = []
    for d in tensor.shape.dim:
        which = d.WhichOneof("value")
        out.append((d.dim_param or None) if which == "dim_param" else d.dim_value if which and d.dim_value >= 0 else None)
    return tuple(out)


def truth(model):
    """The same facts, taken with the real package."""
    graph = model.graph
    weights = {t.name for t in graph.initializer} | {t.values.name for t in graph.sparse_initializer}
    kinds = {"tensor_type": "tensor", "sequence_type": "list", "map_type": "map", "optional_type": "optional", "sparse_tensor_type": "sparse tensor"}

    def side(values):
        out = []
        for v in values:
            kind = kinds.get(v.type.WhichOneof("value"), "unknown")
            t = v.type.tensor_type
            out.append((v.name, kind, *((R.TYPES.get(t.elem_type, "type %d" % t.elem_type if t.elem_type else ""), _shape(t)) if kind == "tensor" else ())))
        return out
    counts = {}
    nodes = [n for g in _graphs(graph) for n in g.node] + [n for f in model.functions for n in f.node]
    for n in nodes:
        name = "%s:%s" % (_spelled(n.domain), _spelled(n.op_type)) if n.domain not in ("", "ai.onnx") else _spelled(n.op_type)
        counts[name] = counts.get(name, 0) + 1
    stored = [t for g in _graphs(graph) for t in [*g.initializer, *(s.values for s in g.sparse_initializer)]]
    return {"ir": model.ir_version, "opsets": [(o.domain, o.version) for o in model.opset_import],
            "producer": " ".join(p for p in (model.producer_name, model.producer_version) if p), "graph": graph.name,
            "metadata": [(p.key, p.value) for p in model.metadata_props], "inputs": side(v for v in graph.input if v.name not in weights),
            "outputs": side(graph.output), "operators": counts, "parameters": sum(int(np.prod(t.dims, dtype=object)) for t in stored)}


def _spelled(thing):
    """Damaged names come as bytes from the real package."""
    if isinstance(thing, bytes):
        return thing.decode("utf-8", "replace")
    if isinstance(thing, dict):
        return {_spelled(k): _spelled(v) for k, v in thing.items()}
    return type(thing)(map(_spelled, thing)) if isinstance(thing, (list, tuple)) else thing


def said(got):
    side = lambda ts: [(t.name, t.kind, *((t.type, t.shape) if t.kind == "tensor" else ())) for t in ts]
    return {"ir": got.ir, "opsets": list(got.opsets), "producer": got.producer, "graph": got.graph, "metadata": list(got.metadata),
            "inputs": side(got.inputs), "outputs": side(got.outputs), "operators": dict(got.operators), "parameters": got.parameters}


@pytest.mark.parametrize("name", MODELS)
def test_it_says_what_the_real_package_says(tmp_path, name):
    got = R.read(write(tmp_path, MODELS[name]))
    assert got.ok, got
    assert said(got) == truth(MODELS[name])


def test_there_are_enough_of_them_and_the_runtime_names_the_same_inputs(tmp_path):
    assert len(MODELS) >= 45
    agreed = 0
    for name, model in MODELS.items():
        path = write(tmp_path, model)
        try:
            session = onnxruntime.InferenceSession(path, providers=["CPUExecutionProvider"])
        except Exception:  # noqa: BLE001 -- it can be described and still not run
            continue
        got = R.read(path)
        assert [t.name for t in got.inputs] == [i.name for i in session.get_inputs()], name
        assert [list(t.shape or ()) for t in got.inputs if t.kind == "tensor"] == [i.shape for i in session.get_inputs() if "tensor" in i.type[:6]], name
        agreed += 1
    assert agreed >= 40


def test_operators_from_elsewhere(tmp_path):
    assert R.read(write(tmp_path, MODELS["foreign"])).foreign == ("studio.ops:Grow",)
    assert R.read(write(tmp_path, MODELS["own"])).foreign == ()


# -- weights in another file ----------------------------------------------------------------

def test_weights_beside_the_model(tmp_path):
    model, data = M.away(3)
    path = write(tmp_path, model)
    assert [(e.location, e.exists) for e in R.read(path).external] == [("weights.bin", False)]
    (tmp_path / "weights.bin").write_bytes(data)
    there = R.read(path).external[0]
    assert there.exists and there.needs == len(data) == there.size and not there.cut_short
    (tmp_path / "weights.bin").write_bytes(data[:5])
    assert R.read(path).external[0].cut_short


@pytest.mark.parametrize("where", ["//server/share/w.bin", "\\\\server\\share\\w.bin", "C:\\w.bin", "/etc/passwd", "http://x/w.bin", "", "a\0b"])
def test_a_place_outside_is_never_looked_at(tmp_path, monkeypatch, where):
    path = write(tmp_path, M.away(3, where=where)[0])
    looked = []
    real = os.stat
    monkeypatch.setattr(os, "stat", lambda p, *a, **k: (looked.append(str(p)), real(p, *a, **k))[1])
    got = R.read(path)
    assert got.ok and got.external[0].exists is None and got.external[0].why
    assert looked == [path]


# -- what isn't a model -----------------------------------------------------------------------

@pytest.mark.parametrize("data, state, word", [
    (b"", R.NOT_ONNX, "empty"), (b"version https://git-lfs.github.com/spec/v1\noid sha256:0", R.NOT_ONNX, "Git LFS"),
    (b"\n<!DOCTYPE html><html>", R.NOT_ONNX, "web page"), (b"PK\x03\x04" + b"a" * 50, R.NOT_ONNX, "PyTorch"),
    (b"\x80\x02}q\x00", R.NOT_ONNX, "pickle"), (b"\x10\0\0\0ORTM" + b"\0" * 30, R.NOT_ONNX, ".ort"),
    (b"hello, this is a text file\n", R.NOT_ONNX, "not an ONNX"), (b"\x08\x09", R.NOT_ONNX, "no network"), (b"\0" * 4000, R.NOT_ONNX, "not an ONNX")])
def test_other_files_are_called_what_they_are(tmp_path, data, state, word):
    got = R.read(write(tmp_path, data))
    assert got.state == state and word in got.says


def test_what_cannot_be_opened(tmp_path):
    assert R.read(str(tmp_path / "no.onnx")).state == R.MISSING
    assert R.read(str(tmp_path)).state == R.UNREADABLE
    assert R.read("a\0b").state == R.UNREADABLE
    assert not R.read("").ok
    os.mkfifo(tmp_path / "pipe.onnx")
    assert R.read(str(tmp_path / "pipe.onnx")).state == R.UNREADABLE         # and it did not wait for one


def test_a_cut_file_is_never_taken_for_a_whole_one(tmp_path):
    for name in ("linear7_2", "conv2", "choice", "told"):
        data = MODELS[name].SerializeToString()
        graph_ends = data.rfind(MODELS[name].graph.SerializeToString()) + MODELS[name].graph.ByteSize()
        for cut in range(1, graph_ends):
            got = R.read(write(tmp_path, data[:cut]))
            assert not got.ok, (name, cut)
        assert got.state == R.CUT_SHORT


def test_a_huge_model_is_read_in_a_moment(tmp_path):
    """A gigabyte of weights and more, on a disk that stores no zeros."""
    import onnx_models
    model = onnx_models.linear(4, 3)
    data = model.SerializeToString()
    weights = model.graph.initializer[0].SerializeToString()
    big = 1_500_000_000
    length = lambda n: R_varint(n)
    raw = b"\x4a" + length(big)
    head = weights[:weights.rfind(b"\x4a")] + raw
    graph = model.graph.SerializeToString()
    at = graph.find(weights)
    before, after = graph[:at - 2], graph[at + len(weights):]
    tensor = b"\x2a" + length(len(head) + big) + head
    top = data[:data.find(graph)]
    top = top[:top.rfind(b"\x3a")]
    path = tmp_path / "big.onnx"
    with open(path, "wb") as f:
        f.write(top + b"\x3a" + length(len(before) + len(tensor) + big + len(after)) + before + tensor)
        f.seek(big, 1)
        f.write(after + data[data.find(graph) + len(graph):])
    start = time.perf_counter()
    got = R.read(str(path))
    assert time.perf_counter() - start < 1 and got.ok and got.size > big
    assert got.inputs == R.read(write(tmp_path, model)).inputs


def R_varint(n):
    out = bytearray()
    while True:
        out.append(n & 127 | (128 if n > 127 else 0))
        n >>= 7
        if not n:
            return bytes(out)


# -- hostile ----------------------------------------------------------------------------------

def _field(number, data):
    return R_varint(number << 3 | 2) + R_varint(len(data)) + data


def test_nesting_and_lengths_that_lie(tmp_path):
    graph = b""
    for _ in range(3000):                                   # an If in an If in an If ...
        graph = _field(1, _field(5, _field(6, graph)))
    got = R.read(write(tmp_path, b"\x08\x09" + _field(7, graph)))
    assert got.state == R.DAMAGED
    assert not R.read(write(tmp_path, b"\x08\x09" + b"\x3a" + R_varint(1 << 62) + b"x")).ok
    assert not R.read(write(tmp_path, b"\x08\x09" + _field(7, b"\x0b" * 5000))).ok             # groups in groups


def test_a_file_made_to_take_for_ever_is_given_up(tmp_path):
    path = write(tmp_path, b"\x08\x09" + _field(7, _field(12, b"") * 3 + _field(1, b"") * 3_000_000))
    start = time.perf_counter()
    got = R.read(path, seconds=0.3)
    assert time.perf_counter() - start < 2 and (got.unread or not got.ok)


def test_random_damage(tmp_path):
    """Never raises, never hangs. Where it calls a damaged file readable and the real package can
    read it too, both say the same; and it never calls a file broken that the runtime loads."""
    dice, names = random.Random(5113), sorted(MODELS)
    both = refused = only_ours = 0
    for turn in range(4000):
        data = bytearray(MODELS[dice.choice(names)].SerializeToString())
        for _ in range(dice.choice((1, 1, 2, 4))):
            at = dice.randrange(len(data))
            how = dice.random()
            if how < 0.6:
                data[at] = dice.randrange(256)
            elif how < 0.8:
                del data[at:at + dice.randrange(1, 9)]
            else:
                data[at:at] = bytes(dice.randrange(256) for _ in range(dice.randrange(1, 9)))
            data = data or bytearray(b"\0")
        path = write(tmp_path, bytes(data))
        start = time.perf_counter()
        got = R.read(path)
        assert time.perf_counter() - start < 2
        model = onnx.ModelProto()
        try:
            model.ParseFromString(bytes(data))
            truth(model)                                    # reading text that isn't UTF-8 can fail late
        except Exception:  # noqa: BLE001 -- the real package refuses it
            only_ours += got.ok
            continue
        if got.ok:
            both += 1
            assert said(got) == _spelled(truth(model)), turn
        else:
            refused += 1
            with pytest.raises(Exception):
                onnxruntime.InferenceSession(bytes(data), providers=["CPUExecutionProvider"])
    print("same facts %d, refused by both %d, read by us only %d" % (both, refused, only_ours))
    assert both > 500


def test_plain_noise(tmp_path):
    dice = random.Random(7)
    for size in [1, 2, 3, 8, 100, 5000] * 60:
        assert not R.read(write(tmp_path, dice.randbytes(size))).ok
