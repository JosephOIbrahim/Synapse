"""The model as an ONNX file, written by hand: Houdini does not ship the ``onnx`` package.

The sum is done in 64-bit, as the wrangle does it. Input ``controls`` (the sliders, in their own units), output ``offset`` (points x 3, added to
the rest shape). Only ONNX's default operators, opset 17.
"""
from __future__ import annotations

import os

import numpy as np

OPSET = 17
_TYPES = {"float64": 11, "int64": 7}


def _varint(n: int) -> bytes:
    n &= (1 << 64) - 1
    out = bytearray()
    while True:
        low, n = n & 127, n >> 7
        out.append(low | (128 if n else 0))
        if not n:
            return bytes(out)


def _field(number: int, value) -> bytes:
    if isinstance(value, int):
        return _varint(number << 3) + _varint(value)
    if isinstance(value, str):
        value = value.encode("utf-8")
    return _varint(number << 3 | 2) + _varint(len(value)) + value


def _tensor(name: str, array: np.ndarray) -> bytes:
    array = np.ascontiguousarray(array)
    dims = b"".join(_field(1, int(s)) for s in array.shape)
    return dims + _field(2, _TYPES[array.dtype.name]) + _field(8, name) + _field(9, array.tobytes())


def _node(op: str, inputs, output: str, **ints) -> bytes:
    body = b"".join(_field(1, i) for i in inputs) + _field(2, output) + _field(4, op)
    for name, value in ints.items():
        body += _field(5, _field(1, name) + _field(3, int(value)) + _field(20, 2))
    return body


def _product(name: str, output: str) -> bytes:
    """ReduceProd along the sliders; up to opset 17 its axis is an attribute."""
    axes = _field(1, "axes") + _field(8, 1) + _field(20, 7)
    keep = _field(1, "keepdims") + _field(3, 0) + _field(20, 2)
    return (_field(1, name) + _field(2, output) + _field(4, "ReduceProd")
            + _field(5, axes) + _field(5, keep))


def _value_info(name: str, shape) -> bytes:
    dims = b"".join(_field(1, _field(1, int(s))) for s in shape)
    return _field(1, name) + _field(2, _field(1, _field(1, 1) + _field(2, dims)))


def export(model, path: str) -> None:
    f64 = lambda a: np.asarray(a, np.float64)
    axis = lambda a: np.array([a], np.int64)
    d, points = len(model.names), model.points
    constants = {
        "lo": f64(model.lo), "span": f64(model.hi - model.lo), "two": f64(2), "one": f64(1),
        "powers": f64(model.powers), "poly": f64(model.poly), "mean": f64(model.mean)[None],
        "basis": f64(model.basis), "shape": np.array([points, 3], np.int64), "ax0": axis(0),
        "ax1": axis(1),
    }
    nodes = [
        _node("Cast", ["controls"], "x", to=11), _node("Sub", ["x", "lo"], "a"),
        _node("Mul", ["a", "two"], "b"),
        _node("Div", ["b", "span"], "c"), _node("Sub", ["c", "one"], "z"),      # (sliders,)
        _node("Unsqueeze", ["z", "ax0"], "zr"),
        _node("Pow", ["zr", "powers"], "zp"),                                    # (terms, sliders)
        _product("zp", "terms"),
        _node("Unsqueeze", ["terms", "ax0"], "tr"), _node("MatMul", ["tr", "poly"], "wp"),
    ]
    last = "wp"
    if model.kind != "poly":
        constants["centres"] = f64(model.centres)
        constants["weights"] = f64(model.weights)
        constants["gamma"] = f64(model.gamma)
        constants["half"] = f64(0.5)
        constants["tiny"] = f64(1e-30)
        nodes += [_node("Sub", ["zr", "centres"], "gap"), _node("Mul", ["gap", "gap"], "gap2"),
                  _node("ReduceSum", ["gap2", "ax1"], "r2", keepdims=0)]
        if model.kind == "gauss":
            nodes += [_node("Mul", ["r2", "gamma"], "g"), _node("Neg", ["g"], "ng"),
                      _node("Exp", ["ng"], "phi")]
        elif model.kind == "inverse":
            nodes += [_node("Mul", ["r2", "gamma"], "g"), _node("Add", ["g", "one"], "g1"),
                      _node("Sqrt", ["g1"], "rt"), _node("Div", ["one", "rt"], "phi")]
        elif model.kind == "cubic":
            nodes += [_node("Sqrt", ["r2"], "r"), _node("Mul", ["r2", "r"], "phi")]
        else:                                           # r^2 log r; zero where r is zero
            nodes += [_node("Max", ["r2", "tiny"], "safe"), _node("Log", ["safe"], "lg"),
                      _node("Mul", ["r2", "lg"], "rl"), _node("Mul", ["rl", "half"], "phi")]
        nodes += [_node("Unsqueeze", ["phi", "ax0"], "pr"),
                  _node("MatMul", ["pr", "weights"], "wk"), _node("Add", ["wp", "wk"], "w")]
        last = "w"
    nodes += [_node("MatMul", [last, "basis"], "m"), _node("Add", ["m", "mean"], "flat"),
              _node("Reshape", ["flat", "shape"], "out"),
              _node("Cast", ["out"], "offset", to=1)]
    graph = b"".join(_field(1, n) for n in nodes) + _field(2, "synapse_learn")
    graph += b"".join(_field(5, _tensor(k, v)) for k, v in constants.items())
    graph += _field(11, _value_info("controls", [d])) + _field(12, _value_info("offset", [points, 3]))
    blob = _field(1, 8) + _field(8, _field(1, "") + _field(2, OPSET)) + _field(7, graph)
    with open(path + ".part", "wb") as f:
        f.write(blob)
    os.replace(path + ".part", path)
