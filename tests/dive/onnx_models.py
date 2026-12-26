"""Models for the tests of dive/model_file and dive/model, made with the real ``onnx`` package."""
import numpy as np
from onnx import TensorProto, helper as h, numpy_helper

DOMAIN = "studio.ops"
V = h.make_tensor_value_info
F, I64 = TensorProto.FLOAT, TensorProto.INT64


def pack(nodes, inputs, outputs, weights=(), opset=17, ir=9, domains=(), functions=(), **more):
    graph = h.make_graph(nodes, more.pop("name", "net"), inputs, outputs, list(weights))
    model = h.make_model(graph, opset_imports=[h.make_opsetid("", opset), *(h.make_opsetid(d, v) for d, v in domains)],
                         functions=list(functions), producer_name="maker", producer_version="1.2")
    model.ir_version = ir
    return model


def weight(name, *shape, kind=np.float32):
    return numpy_helper.from_array(np.ones(shape, kind), name)


def linear(want, gives, inputs=("N",), kind=np.float32, **more):
    """A layer from ``want`` numbers a row to ``gives``."""
    element = h.np_dtype_to_tensor_dtype(np.dtype(kind))
    return pack([h.make_node("MatMul", ["x", "w"], ["m"]), h.make_node("Add", ["m", "b"], ["y"])],
                [V("x", element, [*inputs, want])], [V("y", element, [*inputs, gives])],
                [weight("w", want, gives, kind=kind), weight("b", gives, kind=kind)], **more)


def same(shape, element=F, **more):
    """Gives what it takes."""
    return pack([h.make_node("Identity", ["x"], ["y"])], [V("x", element, shape)], [V("y", element, shape)], **more)


def two(a, b, first=F, second=F, names=("positions", "rest"), **more):
    """Two inputs that come out again."""
    return pack([h.make_node("Identity", [names[0]], ["y"]), h.make_node("Identity", [names[1]], ["z"])],
                [V(names[0], first, a), V(names[1], second, b)], [V("y", first, a), V("z", second, b)], **more)


def conv(shape, channels, gives=1, dims=2, **more):
    kernel = weight("k", gives, channels, *([3] * dims))
    out = [shape[0], gives, *shape[2:]]
    return pack([h.make_node("Conv", ["image", "k"], ["mask"], pads=[1] * (2 * dims))],
                [V("image", F, shape)], [V("mask", F, out)], [kernel], **more)


def away(want, where="weights.bin", length=None, offset=None, **more):
    """Keeps its weights in a file beside it."""
    model = linear(want, 2, **more)
    tensor = model.graph.initializer[0]
    data = tensor.raw_data
    tensor.ClearField("raw_data")
    tensor.data_location = TensorProto.EXTERNAL
    for key, value in (("location", where), ("offset", offset), ("length", length)):
        if value is not None:
            entry = tensor.external_data.add()
            entry.key, entry.value = key, str(value)
    return model, data


def choice():
    """An If with a graph on each side, one of them holding a weight."""
    yes = h.make_graph([h.make_node("Mul", ["x", "k"], ["a"])], "yes", [], [V("a", F, None)], [weight("k", 3)])
    no = h.make_graph([h.make_node("Neg", ["x"], ["b"])], "no", [], [V("b", F, None)])
    return pack([h.make_node("If", ["flag"], ["y"], then_branch=yes, else_branch=no)],
                [V("flag", TensorProto.BOOL, []), V("x", F, ["N", 3])], [V("y", F, None)])


def own_operator():
    body = h.make_function(DOMAIN, "Twice", ["a"], ["b"], [h.make_node("Add", ["a", "a"], ["b"])], [h.make_opsetid("", 17)])
    return pack([h.make_node("Twice", ["x"], ["y"], domain=DOMAIN)], [V("x", F, ["N", 3])], [V("y", F, ["N", 3])],
                domains=[(DOMAIN, 1)], functions=[body])


def foreign():
    return pack([h.make_node("Grow", ["x"], ["y"], domain=DOMAIN)], [V("x", F, ["N", 3])], [V("y", F, ["N", 3])], domains=[(DOMAIN, 1)])


def lists():
    kind = h.make_tensor_sequence_value_info
    return pack([h.make_node("Identity", ["s"], ["t"])], [kind("s", F, ["N", 3])], [kind("t", F, ["N", 3])])


def optional():
    kind = h.make_optional_type_proto(h.make_tensor_type_proto(F, ["N", 3]))
    return pack([h.make_node("OptionalGetElement", ["o"], ["y"])], [h.make_value_info("o", kind)], [V("y", F, ["N", 3])], opset=18)


def old_style():
    """IR 3: the weights are listed as inputs too."""
    model = linear(3, 2, opset=9, ir=3)
    model.graph.input.extend([V("w", F, [3, 2]), V("b", F, [2])])
    return model


def bare():
    """Nothing but what has to be there, and an input without a shape."""
    model = same(None)
    for part in ("producer_name", "producer_version"):
        model.ClearField(part)
    return model


def told():
    model = linear(4, 4)
    h.set_model_props(model, {"trained_on": "poses v3", "author": "nobody"})
    return model


def constants():
    c = h.make_node("Constant", [], ["c"], value=numpy_helper.from_array(np.ones(5, np.float32)))
    return pack([c, h.make_node("Mul", ["x", "c"], ["y"])], [V("x", F, ["batch", 5])], [V("y", F, ["batch", 5])])


def sparse():
    values = numpy_helper.from_array(np.ones(3, np.float32), "w")
    places = numpy_helper.from_array(np.arange(3, dtype=np.int64), "w_at")
    model = pack([h.make_node("Identity", ["x"], ["y"])], [V("x", F, ["N", 3])], [V("y", F, ["N", 3])])
    model.graph.sparse_initializer.extend([h.make_sparse_tensor(values, places, [100])])
    return model


def many():
    """More than 45 models of every kind that comes up, as (name, model)."""
    out = {"linear%d_%d" % pair: linear(*pair) for pair in ((1, 1), (3, 3), (4, 3), (7, 2), (128, 64))}
    kinds = ("FLOAT", "FLOAT16", "INT32", "INT8", "UINT8", "INT64", "DOUBLE", "BOOL", "UINT16", "INT16", "UINT32", "UINT64", "STRING")
    out.update({"type_" + k.lower(): same(["N", 3], getattr(TensorProto, k)) for k in kinds})
    shapes = {"fixed": [500, 3], "vector": [9], "single": [], "unnamed": [None, 3], "minus": [-1, 3], "zero": [0, 3], "deep": [1, 2, 3, 4, 5, 6, 7],
              "names": ["batch", "tokens", 16], "image": [1, 3, 64, 64], "volume": [None, 1, 16, 16, 16], "unshaped": None, "one": [1]}
    out.update({"shape_" + k: same(v) for k, v in shapes.items()})
    out.update({"opset%d" % v: same(["N", 3], opset=v, ir=i) for v, i in ((7, 3), (11, 6), (13, 7), (21, 10), (22, 10))})
    out.update(two=two(["N", 3], ["N", 3]), mixed=two(["N", 3], [None], second=I64), conv2=conv(["B", 3, 32, 32], 3), conv3=conv([1, 2, 8, 8, 8], 2, dims=3),
               choice=choice(), own=own_operator(), foreign=foreign(), lists=lists(), optional=optional(), old=old_style(), bare=bare(), told=told(),
               constants=constants(), sparse=sparse(), doubles=linear(5, 5, kind=np.float64), accents=two(["N", 3], ["N", 2], names=("położenie", "速度")))
    return out
