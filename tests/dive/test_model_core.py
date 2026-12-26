"""The comparison itself, with ONNX Runtime as the judge.

Whatever ``compare`` says is wrong has to be what ONNX Runtime refuses, and what it says fits has to
run. Settings are made at random around real models, so both happen a lot."""
import random

import numpy as np
import pytest

pytest.importorskip("onnx")
ort = pytest.importorskip("onnxruntime")
from onnx import TensorProto as T  # noqa: E402

import onnx_models as m  # noqa: E402
from synapse.dive import model as M, model_file  # noqa: E402
from synapse.dive.facts import FOUND, NOT_CHECKED, RULED_OUT  # noqa: E402

ort.set_default_logger_severity(4)
KINDS = {"float32": np.float32, "float16": np.float16, "int32": np.int32, "int8": np.int8, "uint8": np.uint8,
         "int64": np.int64, "float64": np.float64, "bool": np.bool_}
FED = ("count", "kind", "type", "shape", "amount")          # what ONNX Runtime can judge


def load(tmp_path, proto, name="net.onnx"):
    path = tmp_path / name
    path.write_bytes(proto.SerializeToString())
    return model_file.read(str(path))


def points(rows, *sizes):
    parts = tuple(("a%d" % i, n) for i, n in enumerate(sizes))
    per = sum(sizes)
    return M.Feed(rows * per, rows, "point", parts, "%d points" % rows, path="/obj/geo1/OUT")


def fed(slot):
    """The tensor Houdini would hand over, or None when the settings can't make one."""
    shape, total = slot.shape, slot.feed.total
    fixed = M._product(shape)
    if shape.count(-1) > 1:
        return None
    if -1 in shape:
        if not fixed or total % fixed:
            return "no"
        shape = tuple(total // fixed if s == -1 else s for s in shape)
    elif fixed != total:
        return "no"
    return np.ones(total, KINDS[slot.type]).reshape(shape)


def runs(path, slots):
    """True, False, or None when only Houdini could say."""
    session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    names = [i.name for i in session.get_inputs()]
    if len(slots) != len(names):
        return False
    data = [fed(s) for s in slots]
    if any(isinstance(d, str) for d in data):
        return False
    if any(d is None for d in data):
        return None
    try:
        session.run(None, dict(zip(names, data)))
        return True
    except Exception:  # noqa: BLE001 -- ONNX Runtime raises several kinds
        return False


def said(model, slots, outputs=None, **more):
    outputs = outputs if outputs is not None else [M.Slot(i + 1, t.name, t.type, None) for i, t in enumerate(model.outputs)]
    return M.compare(model, slots, outputs, "onnx1", "/obj/geo1/onnx1", **more)


def typed(checks, model, slots):
    """The slots after the settings a finding names have been typed in."""
    out = list(slots)
    for c in checks:
        if c.state != FOUND:
            continue
        for i, s in enumerate(out):
            head = "Set Input Tensor Shape %d on onnx1 to " % s.index
            if head in c.fix:
                shape = tuple(int(n) for n in c.fix.split(head)[1].rstrip(".").split(","))
                s = M.replace(s, shape=shape)
            head = "Set Input Tensor Element Data Type %d on onnx1 to " % s.index
            if head in c.fix:
                s = M.replace(s, type=c.fix.split(head)[1].rstrip(".").lower())
            out[i] = s
    return out


# ------------------------------------------------------------------ sentences


def first(checks):
    return next(c for c in checks if c.state == FOUND)


@pytest.mark.parametrize("want, shape, feed, says, fix", [
    (["N", 3], (-1, 4), points(2500, 3, 1), "The model wants 3 numbers per point. The node sends 4.",
     "Take a1 out of Data 1 on onnx1. Set Input Tensor Shape 1 on onnx1 to -1, 3."),
    (["N", 6], (-1, 3), points(101, 3), "The model wants 6 numbers per point. The node sends 3.",
     "Add 3 numbers per point to Data 1 on onnx1, in the order the model was trained with. Set Input Tensor Shape 1 on onnx1 to -1, 6."),
    (["N", 3], (-1, 4), points(100, 3), "The model wants rows of 3. Input Tensor Shape 1 on the node says 4.",
     "Set Input Tensor Shape 1 on onnx1 to -1, 3."),
    (["N", 3], (1,), points(100, 3), "Input Tensor Shape 1 on onnx1 holds 1 number. 300 arrive.",
     "Set Input Tensor Shape 1 on onnx1 to -1, 3."),
    ([500, 3], (-1, 3), points(480, 3), "The model wants exactly 500 points. 480 arrive.",
     "Give OUT 500 points before onnx1, or export the model with an open first size."),
    ([1, 1500], (1, 1500), points(480, 3), "The model wants 1 × 1,500, which is 1,500 numbers. 1,440 arrive.",
     "Change Data 1 on onnx1, or the points that arrive, so the amount matches."),
    ([1, "N", 3], (-1, 3), points(480, 3), "The model wants 1 × any × 3. The node is set to any × 3.",
     "Set Input Tensor Shape 1 on onnx1 to 1, -1, 3."),
    ([1, 1500], (-1, 3), points(500, 3), "The model wants 1 × 1,500. The node is set to any × 3.",
     "Set Input Tensor Shape 1 on onnx1 to 1, 1500."),
])
def test_what_it_says_about_a_shape(tmp_path, want, shape, feed, says, fix):
    model = load(tmp_path, m.same(want))
    slots = [M.Slot(1, "x", "float32", shape, feed)]
    checks, pairs = said(model, slots)
    assert (first(checks).says, first(checks).fix) == (says, fix)
    assert runs(model.path, slots) is False
    assert pairs[0].wrong


def test_the_type(tmp_path):
    model = load(tmp_path, m.same(["N", 3], T.INT64))
    slots = [M.Slot(1, "x", "float32", (-1, 3), points(5, 3))]
    checks, _ = said(model, slots)
    assert first(checks).says == "The model wants int64. The node sends float32."
    assert first(checks).fix == "Set Input Tensor Element Data Type 1 on onnx1 to Int64."
    assert runs(model.path, slots) is False and runs(model.path, typed(checks, model, slots)) is True


def test_a_type_the_node_cannot_send(tmp_path):
    model = load(tmp_path, m.same(["N", 3], T.UINT16))
    checks, _ = said(model, [M.Slot(1, "x", "float32", (-1, 3), points(5, 3))])
    assert first(checks).fix == "The node can't send uint16. Export the model again with float32 inputs."


def test_the_wrong_count(tmp_path):
    model = load(tmp_path, m.two(["N", 3], ["N", 1]))
    slots = [M.Slot(1, "positions", "float32", (-1, 3), points(5, 3))]
    checks, pairs = said(model, slots)
    assert first(checks).says == "The model takes 2 inputs. The node has 1."
    assert "Set Up Shapes from Model" in first(checks).fix and "Number of Inputs to 2" in first(checks).fix
    assert pairs[1].node == "" and pairs[1].wrong == ("node",)
    assert runs(model.path, slots) is False


def test_swapped_inputs_that_are_refused(tmp_path):
    model = load(tmp_path, m.two(["N", 3], ["N", 1]))
    slots = [M.Slot(1, "rest", "float32", (-1, 1), points(5, 1)), M.Slot(2, "positions", "float32", (-1, 3), points(5, 3))]
    checks, _ = said(model, slots)
    assert "Input 1 on the node is called rest, but the model's input 1 is positions." in [c.says for c in checks if c.state == FOUND]
    assert runs(model.path, slots) is False


def test_swapped_inputs_that_run_are_a_doubt_and_not_a_finding(tmp_path):
    model = load(tmp_path, m.two(["N", 3], ["N", 3]))
    slots = [M.Slot(1, "rest", "float32", (-1, 3), points(5, 3)), M.Slot(2, "positions", "float32", (-1, 3), points(5, 3))]
    checks, _ = said(model, slots)
    order = next(c for c in checks if c.name == "order")
    assert order.state == NOT_CHECKED and "never by name" in order.proof
    assert not [c for c in checks if c.state == FOUND] and runs(model.path, slots) is True


def test_other_names_are_not_a_fault(tmp_path):
    model = load(tmp_path, m.same(["N", 3]))
    checks, _ = said(model, [M.Slot(1, "my_points", "float32", (-1, 3), points(5, 3))])
    assert not [c for c in checks if c.state == FOUND or c.name == "order"]


def test_rows_that_fit_by_accident_are_a_doubt(tmp_path):
    model = load(tmp_path, m.same(["N", 3]))
    slots = [M.Slot(1, "x", "float32", (-1, 3), points(9, 4))]
    checks, _ = said(model, slots)
    assert not [c for c in checks if c.state == FOUND] and runs(model.path, slots) is True
    assert next(c for c in checks if c.name == "rows").says == \
        "Input 1 (x) sends 4 numbers per point and the model takes them 3 at a time, so 9 points become 12 rows that don't line up with the points"


def test_a_batch_limit_frees_the_first_size(tmp_path):
    model = load(tmp_path, m.same([100, 3]))
    checks, _ = said(model, [M.Slot(1, "x", "float32", (100, 3), points(500, 3))], batched=True)
    assert not [c for c in checks if c.state == FOUND]
    assert any(c.name == "batch" and c.state == NOT_CHECKED for c in checks)


def test_outputs(tmp_path):
    model = load(tmp_path, m.linear(3, 5))
    ins = [M.Slot(1, "x", "float32", (-1, 3), points(5, 3))]
    ask = lambda *slot: said(model, ins, [M.Slot(1, "y", *slot)])[0]
    assert first(ask("int32", (-1, 5))).says == "The model gives float32. The node expects int32."
    assert first(ask("float32", (7,))).fix == "Set Output Tensor Shape 1 on onnx1 to -1, 5."
    assert not [c for c in ask("float32", (-1, 3)) if c.state == FOUND]        # 5 rows of 3 is 15 numbers, and so is 3 of 5
    assert any(c.name == "rows" and c.state == NOT_CHECKED for c in ask("float32", (-1, 3)))
    assert not [c for c in ask("float32", (-1, 5)) if c.state != RULED_OUT]


# ------------------------------------------------------------------ the judge


SHAPES = [["N", 3], ["N", 6], [None, 4], [500, 3], [480, 3], [1, "N", 3], ["N", 3, 2], [1, 1500], [1, 3, 8, 8], ["N", 3, 8, 8], [64], ["N"],
          ["A", "B"], ["A", "B", 3], [12, 1], [1], None, [], ["N", 0]]
SETS = [(-1, 3), (-1, 4), (-1, 6), (500, 3), (480, 3), (1, -1, 3), (-1, 3, 2), (1, 1500), (1, 3, 8, 8), (-1, 3, 8, 8), (-1,), (64,), (1,), (12, 1), (-1, -1, 3), ()]
FEEDS = [points(n, *s) for n in (1, 3, 9, 12, 64, 480, 500) for s in ((3,), (3, 1), (3, 3), (1,))] + [
    M.Feed(192, says="8 × 8 × 3", size=(8, 8)), M.Feed(1, parts=(("scale", 1),)), points(0, 3), M.Feed(why="it has not cooked")]


def test_onnx_runtime_agrees_with_every_verdict(tmp_path):
    rng, seen = random.Random(5113), {"refused": 0, "ran": 0, "open": 0, "mended": 0}
    models = [load(tmp_path, m.same(s, e), "one%d_%d.onnx" % (i, e)) for i, s in enumerate(SHAPES) for e in (T.FLOAT, T.INT64)]
    models += [load(tmp_path, m.two(a, b, second=e), "two%d.onnx" % i)
               for i, (a, b, e) in enumerate([(rng.choice(SHAPES), rng.choice(SHAPES), rng.choice([T.FLOAT, T.INT32])) for _ in range(12)])]
    for _ in range(4000):
        model = rng.choice(models)
        count = len(model.inputs) if rng.random() < .93 else rng.choice([1, 2, 3])
        slots = []
        for i in range(count):
            want = model.inputs[i % len(model.inputs)]
            shape = rng.choice(SETS)
            if rng.random() < .5 and want.shape:
                shape = tuple(s if isinstance(s, int) else -1 for s in want.shape)
            kind = want.type if rng.random() < .85 else rng.choice(list(KINDS))
            slots.append(M.Slot(i + 1, want.name, kind, shape, rng.choice(FEEDS)))
        if any(s.shape is not None and 0 in s.shape for s in slots):
            continue                                    # the node can't hold a 0: it ends the shape
        checks, _ = said(model, slots)
        bad = [c for c in checks if c.state == FOUND and c.name in FED]
        unsure = [c for c in checks if c.state == NOT_CHECKED and c.name in ("shape", "data", "type") and "Output" not in c.says]
        told = runs(model.path, slots) if all(s.feed.total is not None for s in slots) else None
        where = (model.inputs, [(s.type, s.shape, s.feed.total) for s in slots], [(c.name, c.says) for c in checks if c.state != RULED_OUT], told)
        if bad and told is not None:
            assert told is False, where
            seen["refused"] += 1
        elif not bad and not unsure and told is not None:
            assert told is True, where
            seen["ran"] += 1
        else:
            seen["open"] += 1
        # When only settings are to blame, typing in what it names has to make the model run.
        if bad and told is False and all(c.fix.startswith("Set Input") and "Data " not in c.fix.replace("Data Type", "") for c in bad):
            again = typed(checks, model, slots)
            assert runs(model.path, again) in (True, None), (where, [c.fix for c in bad])
            seen["mended"] += 1
    print(seen)
    assert seen["refused"] > 1500 and seen["ran"] > 300 and seen["mended"] > 300, seen


def test_an_output_is_called_wrong_only_when_no_size_can_make_it_fit():
    rng, never = random.Random(3), 0
    for _ in range(3000):
        a = tuple(rng.choice([None, "N", 0, 1, 2, 3, 4, 6]) for _ in range(rng.randint(0, 3)))
        b = tuple(rng.choice([-1, 1, 2, 3, 4, 6]) for _ in range(rng.randint(0, 3)))
        if not M._never(a, b):
            continue
        never += 1
        fits = lambda total, shape: M.filled(shape, total)[1]
        for size in range(0, 13):
            given = M._product([s if isinstance(s, int) else size for s in a])
            assert not fits(given, b) or (not given and None in a), (a, b, size)
    assert never > 500
