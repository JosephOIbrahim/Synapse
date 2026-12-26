"""What a .onnx file says about itself, read without the ``onnx`` package and without its weights.

An .onnx file is a protobuf message: fields with a number, a kind and a length. This reads only the
fields that describe the model and jumps over the rest, so a file of many gigabytes costs a few
kilobytes of reading. The file may come from anywhere. Every length is checked against the end of
what holds it, nesting and time are limited, and only an ordinary file is ever opened.

    model = read("/proj/ml/model.onnx")
    model.state             OK, or what kept it from being read (``says`` has it in words)
    model.inputs            the tensors that have to be fed, in the file's order: (Tensor, ...)
    model.outputs           the tensors it gives
    model.opsets            (("", 17), ...), the operator set per domain; "" is ONNX's own

A Tensor's ``shape`` holds a number for a fixed size, a name for one the file leaves open and names
("batch"), and None for one it leaves open without a name. ``shape`` itself is None when the file
says nothing about it, which isn't the same as () for a single value.

OK means that the description could be read. It doesn't promise that the model runs.
"""
from __future__ import annotations

import os
import re
import stat
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, Union

# -- ModelFile.state ------------------------------------------------------------------------------
OK = "ok"
MISSING = "missing"             # nothing at that path
UNREADABLE = "unreadable"       # there, but it can't be opened, or is a folder or a device
NOT_ONNX = "not_onnx"           # some other kind of file
CUT_SHORT = "cut_short"         # the start of an .onnx file whose end is missing
DAMAGED = "damaged"

TYPES = {1: "float32", 2: "uint8", 3: "int8", 4: "uint16", 5: "int16", 6: "int32", 7: "int64", 8: "string",
         9: "bool", 10: "float16", 11: "float64", 12: "uint32", 13: "uint64", 14: "complex64", 15: "complex128",
         16: "bfloat16", 17: "float8e4m3fn", 18: "float8e4m3fnuz", 19: "float8e5m2", 20: "float8e5m2fnuz",
         21: "uint4", 22: "int4", 23: "float4e2m1"}
_BITS = {"float32": 32, "uint8": 8, "int8": 8, "uint16": 16, "int16": 16, "int32": 32, "int64": 64, "bool": 8,
         "float16": 16, "float64": 64, "uint32": 32, "uint64": 64, "complex64": 64, "complex128": 128,
         "bfloat16": 16, "float8e4m3fn": 8, "float8e4m3fnuz": 8, "float8e5m2": 8, "float8e5m2fnuz": 8,
         "uint4": 4, "int4": 4, "float4e2m1": 4}

Dim = Union[int, str, None]

_SECONDS = 3.0
_MOST = 4096                    # tensors, pairs of metadata, kinds of operator: more is no real model
_TEXT = 4096                    # letters kept of one text
_DEEPEST = 24                   # graphs inside graphs


@dataclass(frozen=True)
class Tensor:
    name: str
    type: str = ""                              # "float32"; "" when the file doesn't say
    shape: Optional[Tuple[Dim, ...]] = None
    kind: str = "tensor"                        # or "list", "map", "optional", "sparse tensor", "unknown"


@dataclass(frozen=True)
class External:
    """A file beside the model that holds weights."""
    location: str                               # as the model names it
    exists: Optional[bool]                      # None: not looked at, ``why`` says why
    size: int = 0
    needs: int = 0                              # bytes the model reads up to, 0 when it can't be told
    why: str = ""

    @property
    def cut_short(self) -> bool:
        return bool(self.exists and self.needs > self.size)


@dataclass(frozen=True)
class ModelFile:
    path: str
    state: str
    says: str = ""                              # what is wrong, in words. "" when OK
    size: int = 0
    modified: float = 0.0
    ir: int = 0
    opsets: Tuple[Tuple[str, int], ...] = ()
    producer: str = ""
    graph: str = ""                             # the graph's own name
    metadata: Tuple[Tuple[str, str], ...] = ()
    inputs: Tuple[Tensor, ...] = ()
    outputs: Tuple[Tensor, ...] = ()
    operators: Tuple[Tuple[str, int], ...] = ()     # most used first; "domain:Name" outside ONNX's own
    foreign: Tuple[str, ...] = ()               # operators of other domains that the file doesn't define
    parameters: int = 0                         # numbers stored as weights
    external: Tuple[External, ...] = ()
    unread: Tuple[str, ...] = ()                # parts left out because a limit was reached

    @property
    def ok(self) -> bool:
        return self.state == OK

    @property
    def opset(self) -> int:
        """The version of ONNX's own operators, 0 when the file names none."""
        return max((v for d, v in self.opsets if d in ("", "ai.onnx")), default=0)


# ------------------------------------------------------------------ the bytes


class _Bad(Exception):
    """The bytes are not a valid message."""


class _Short(_Bad):
    """Something says it is longer than what holds it."""


class _Late(Exception):
    """The time for one file is used up."""


class _Bytes:
    """A file read in small pieces, forward and in jumps."""

    def __init__(self, handle: Any, size: int, late: Callable[[], bool]):
        self._file, self.size, self._late = handle, size, late
        self._at, self._held, self._grab, self._count = 0, b"", 1024, 0

    def _need(self, at: int, count: int) -> int:
        """Make ``count`` bytes from ``at`` available as far as the file has them; where they start."""
        start = at - self._at
        if 0 <= start and start + count <= len(self._held):
            return start
        follows = self._at <= at <= self._at + len(self._held)
        self._grab = min(self._grab * 2, 1 << 18) if follows else 1024
        self._file.seek(at)
        self._at, self._held = at, self._file.read(max(self._grab, count))
        return 0

    def tick(self) -> None:
        self._count += 1
        if self._count & 511 == 0 and self._late():
            raise _Late

    def varint(self, at: int, end: int) -> Tuple[int, int]:
        """(the number at ``at``, where it ends)."""
        i = self._need(at, 10)
        held, value, shift = self._held, 0, 0
        for step in range(10):
            if at + step >= end or i + step >= len(held):
                raise _Short
            byte = held[i + step]
            value |= (byte & 127) << shift
            if byte < 128:
                return value & 0xFFFFFFFFFFFFFFFF, at + step + 1
            shift += 7
        raise _Bad

    def raw(self, span: Tuple[int, int], most: int) -> bytes:
        count = min(span[1] - span[0], most)
        i = self._need(span[0], count)
        found = self._held[i:i + count]
        if len(found) < count:
            raise _Short
        return found

    def text(self, value: Any) -> str:
        return self.raw(value, _TEXT).decode("utf-8", "replace")

    def fields(self, span: Tuple[int, int], depth: int = 0) -> Iterator[Tuple[int, int, Any]]:
        """(number, kind, value) for each field: a number, or where its bytes start and end."""
        at, end = span
        while at < end:
            self.tick()
            tag, at = self.varint(at, end)
            number, kind = tag >> 3, tag & 7
            if not number or tag > 0xFFFFFFFF:
                raise _Bad
            if kind == 0:
                value, at = self.varint(at, end)
            elif kind in (1, 5):
                value, at = (at, at + (8 if kind == 1 else 4)), at + (8 if kind == 1 else 4)
            elif kind == 2:
                length, at = self.varint(at, end)
                value, at = (at, at + length), at + length
            elif kind == 3:                     # an old way to nest, never used by ONNX. Skipped whole
                at = self._group(at, end, number, depth)
                continue
            else:
                raise _Bad
            if at > end:
                raise _Short
            yield number, kind, value

    def _group(self, at: int, end: int, number: int, depth: int) -> int:
        if depth > 32:
            raise _Bad
        while at < end:
            self.tick()
            tag, at = self.varint(at, end)
            inner, kind = tag >> 3, tag & 7
            if not inner or tag > 0xFFFFFFFF or kind > 5:
                raise _Bad
            if kind == 4:
                if inner != number:
                    raise _Bad
                return at
            if kind == 0:
                _, at = self.varint(at, end)
            elif kind == 3:
                at = self._group(at, end, inner, depth + 1)
            elif kind == 2:
                length, at = self.varint(at, end)
                at += length
            else:
                at += 8 if kind == 1 else 4
        raise _Short


def _signed(value: int, bits: int = 64) -> int:
    value &= (1 << bits) - 1
    return value - (1 << bits) if value >> (bits - 1) else value


# ------------------------------------------------------------------ the messages


def _dim(src: _Bytes, span) -> Dim:
    size: Dim = None
    for number, kind, value in src.fields(span):
        if number == 1 and kind == 0:
            size = _signed(value)
        elif number == 2 and kind == 2:
            size = src.text(value) or None
    # Some exporters write -1 for "any size", and ONNX Runtime reads it so.
    return None if isinstance(size, int) and size < 0 else size


def _tensor_type(src: _Bytes, spans) -> Tuple[str, Optional[Tuple[Dim, ...]]]:
    """A message given twice is one message, so its pieces are read one after the other."""
    element, dims = 0, None
    for span in spans:
        for number, kind, value in src.fields(span):
            if number == 1 and kind == 0:
                element = _signed(value, 32)
            elif number == 2 and kind == 2:
                dims = [] if dims is None else dims
                for n, k, v in src.fields(value):
                    if n == 1 and k == 2:
                        dims.append(_dim(src, v))
                        if len(dims) > _MOST:
                            raise _Bad
    return TYPES.get(element, "type %d" % element if element else ""), None if dims is None else tuple(dims)


_KINDS = {1: "tensor", 4: "list", 5: "map", 7: "unknown", 8: "sparse tensor", 9: "optional"}


def _value(src: _Bytes, span) -> Tensor:
    name, chosen, spans = "", 0, []
    for number, kind, value in src.fields(span):
        if number == 1 and kind == 2:
            name = src.text(value)
        elif number == 2 and kind == 2:
            for n, k, v in src.fields(value):
                if n in _KINDS and k == 2:
                    if n != chosen:             # only one kind can be set: the last one counts
                        chosen, spans = n, []
                    spans.append(v)
    if chosen in (1, 8):
        element, shape = _tensor_type(src, spans)
        return Tensor(name, element, shape, _KINDS[chosen])
    return Tensor(name, kind=_KINDS.get(chosen, "unknown"))


def _pair(src: _Bytes, span) -> Tuple[str, str]:
    key = text = ""
    for number, kind, value in src.fields(span):
        if number == 1 and kind == 2:
            key = src.text(value)
        elif number == 2 and kind == 2:
            text = src.text(value)
    return key, text


class _Weights:
    """What the stored tensors add up to, and the files they are kept in."""

    def __init__(self):
        self.names, self.parameters, self.files = set(), 0, {}

    def add(self, src: _Bytes, span, counts: bool = True) -> str:
        name, element, dims, away, pairs = "", 0, [], False, []
        for number, kind, value in src.fields(span):
            if number == 1 and kind == 0:
                dims.append(_signed(value))
            elif number == 1 and kind == 2:
                at = value[0]
                while at < value[1]:
                    size, at = src.varint(at, value[1])
                    dims.append(_signed(size))
                    if len(dims) > _MOST:
                        raise _Bad
            elif number == 2 and kind == 0:
                element = _signed(value, 32)
            elif number == 8 and kind == 2:
                name = src.text(value)
            elif number == 13 and kind == 2:
                pairs.append(_pair(src, value))
            elif number == 14 and kind == 0:
                away = value == 1
        count = 1
        for size in dims:
            count *= max(size, 0)
        if counts:
            self.parameters += count
        if away:
            self._away(dict(pairs), count * _BITS.get(TYPES.get(element, ""), 0))
        return name

    def _away(self, said: Dict[str, str], bits: int) -> None:
        def number(key):
            text = said.get(key, "")
            return int(text) if re.fullmatch(r"\d{1,18}", text) else 0
        where = said.get("location", "")
        if where in self.files or len(self.files) < _MOST:
            ends = number("offset") + (number("length") or (bits + 7) // 8)
            self.files[where] = max(self.files.get(where, 0), ends)


class _Operators:
    def __init__(self):
        self.counts: Dict[Tuple[str, str], int] = {}

    def graph(self, src: _Bytes, span, weights: _Weights, depth: int = 0) -> None:
        if depth > _DEEPEST:
            raise _Bad
        for number, kind, value in src.fields(span):
            if number == 1 and kind == 2:
                self.node(src, value, weights, depth)
            elif depth and number == 5 and kind == 2:
                weights.add(src, value)
            elif depth and number == 15 and kind == 2:
                _sparse(src, value, weights)

    def node(self, src: _Bytes, span, weights: _Weights, depth: int) -> None:
        name = domain = ""
        for number, kind, value in src.fields(span):
            if kind != 2:
                continue
            if number == 4:
                name = src.text(value)
            elif number == 7:
                domain = src.text(value)
            elif number == 5:
                for n, k, v in src.fields(value):       # an operator can hold a tensor or a graph
                    if k == 2 and n in (5, 10):
                        weights.add(src, v, counts=False)
                    elif k == 2 and n in (6, 11):
                        self.graph(src, v, weights, depth + 1)
        key = ("" if domain == "ai.onnx" else domain, name)
        if key in self.counts or len(self.counts) < _MOST:
            self.counts[key] = self.counts.get(key, 0) + 1


def _sparse(src: _Bytes, span, weights: _Weights) -> str:
    name = ""
    for number, kind, value in src.fields(span):
        if number == 1 and kind == 2:
            name = weights.add(src, value)
        elif number == 2 and kind == 2:
            weights.add(src, value, counts=False)
    return name


# ------------------------------------------------------------------ the file


def _look_alike(start: bytes) -> str:
    """What a file that isn't ONNX is, when its first bytes tell."""
    text = start.lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if start.startswith(b"version https://git-lfs.github.com/spec/"):
        return "It is a Git LFS placeholder, not the model. Fetch the real file with git lfs pull."
    if text.startswith((b"<!doctype", b"<html")):
        return "It is a web page saved under this name, not the model. Download the model file itself."
    if start.startswith(b"PK\x03\x04"):
        return "It is a zip archive, as a PyTorch checkpoint is. It has to be exported to ONNX first."
    if start.startswith(b"\x80") and start[1:2] in (b"\x02", b"\x03", b"\x04", b"\x05"):
        return "It is a Python pickle, as an old PyTorch checkpoint is. It has to be exported to ONNX first."
    if start[4:8] == b"ORTM":
        return "It is a model in ONNX Runtime's own .ort format, not an .onnx file."
    if start.startswith(b"\x89HDF"):
        return "It is an HDF5 file, as a Keras model is. It has to be exported to ONNX first."
    if start[8:10] == b'{"':
        return "It is a safetensors file, which holds weights and no network. The model has to be exported to ONNX."
    return ""


def _external(folder: str, files: Dict[str, int], late: Callable[[], bool]) -> Tuple[External, ...]:
    found = []
    for where, needs in sorted(files.items()):
        if late():
            found.append(External(where, None, needs=needs, why="the time for this model was used up"))
            continue
        # A path of its own could name a network share, and only looking would log on to it.
        if not where or "\0" in where:
            found.append(External(where, None, why="the model doesn't say which file"))
        elif where.startswith(("/", "\\")) or re.match(r"[A-Za-z]:|\w+://", where):
            found.append(External(where, None, needs=needs, why="it names a place outside the model's own folder"))
        else:
            try:
                info = os.stat(os.path.join(folder, where.replace("\\", "/") if os.sep == "/" else where))
                found.append(External(where, stat.S_ISREG(info.st_mode), info.st_size, needs))
            except (FileNotFoundError, NotADirectoryError):
                found.append(External(where, False, 0, needs))
            except (OSError, ValueError):
                found.append(External(where, None, needs=needs, why="Houdini's computer refused to look"))
    return tuple(found)


def read(path: str, seconds: float = _SECONDS, stop: Optional[Callable[[], bool]] = None) -> ModelFile:
    """Never raises for what is in the file or missing from it. ``stop``: asked now and then whether to end early."""
    path, end = str(path), time.perf_counter() + seconds

    def late() -> bool:
        return time.perf_counter() > end or stop is not None and stop()
    try:
        info = os.stat(path)
        if stat.S_ISDIR(info.st_mode):
            return ModelFile(path, UNREADABLE, "It is a folder.")
        if not stat.S_ISREG(info.st_mode):      # a pipe or a device could be read for ever
            return ModelFile(path, UNREADABLE, "It is not an ordinary file.")
        with open(path, "rb") as handle:
            return _read(path, handle, info.st_size, info.st_mtime, late)
    except (FileNotFoundError, NotADirectoryError):
        return ModelFile(path, MISSING, "There is no file at %s." % path)
    except (OSError, ValueError) as error:
        return ModelFile(path, UNREADABLE, "It can't be opened: %s." % (getattr(error, "strerror", "") or error))


def _read(path: str, handle: Any, size: int, modified: float, late: Callable[[], bool]) -> ModelFile:
    start = handle.read(512)
    more = {"size": size, "modified": modified}
    if not start:
        return ModelFile(path, NOT_ONNX, "The file is empty.", **more)
    other = _look_alike(start)
    if other:
        return ModelFile(path, NOT_ONNX, other, **more)
    src = _Bytes(handle, size, late)
    top: Dict[str, Any] = {"ir": None, "producer": "", "version": ""}
    graphs: List[Tuple[int, int]] = []
    functions: List[Tuple[int, int]] = []
    opsets, metadata, unread = [], [], []
    known = 0
    try:
        for number, kind, value in src.fields((0, size)):
            if number == 1 and kind == 0:
                top["ir"] = _signed(value)
            elif number == 7 and kind == 2:
                graphs.append(value)
            elif kind == 2 and number in (2, 3):
                top["producer" if number == 2 else "version"] = src.text(value)
            elif number == 8 and kind == 2 and len(opsets) < _MOST:
                opsets.append(_opset(src, value))
            elif number == 14 and kind == 2 and len(metadata) < _MOST:
                metadata.append(_pair(src, value))
            elif number == 25 and kind == 2 and len(functions) < _MOST:
                functions.append(value)
            known += number in (1, 2, 3, 7, 8, 14)
    except _Late:
        return ModelFile(path, UNREADABLE, "It takes too long to read.", **more)
    except _Bad as error:
        started = known and start[0] == 0x08 and top["ir"] is not None and 0 < top["ir"] < 1000
        if started and isinstance(error, _Short):
            return ModelFile(path, CUT_SHORT, "It ends too early, as after a copy or download that stopped.", **more)
        if started:
            return ModelFile(path, DAMAGED, "It starts as an ONNX file and then stops making sense.", **more)
        return ModelFile(path, NOT_ONNX, "What is in it is not an ONNX model.", **more)
    if not graphs:
        return ModelFile(path, NOT_ONNX, "There is no network in it, so it is not an ONNX model.", **more)
    weights, operators = _Weights(), _Operators()
    name, inputs, outputs = "", [], []
    try:
        for graph in graphs:
            for number, kind, value in src.fields(graph):
                if kind != 2:
                    continue
                if number == 2:
                    name = src.text(value)
                elif number == 5:
                    weights.names.add(weights.add(src, value))
                elif number == 15:
                    weights.names.add(_sparse(src, value, weights))
                elif number in (11, 12):
                    (inputs if number == 11 else outputs).append(_value(src, value))
                    if len(inputs) + len(outputs) > _MOST:
                        raise _Bad
    except _Late:
        return ModelFile(path, UNREADABLE, "It takes too long to read.", **more)
    except _Bad:
        return ModelFile(path, DAMAGED, "The description of its network can't be read.", **more)
    own, bad = set(), False
    try:
        for span in functions:
            own.add(_function(src, span, operators, weights))
        for graph in graphs:
            operators.graph(src, graph, weights)
    except _Late:
        unread.append("The list of operators, because the network is very large")
    except (_Bad, RecursionError):
        bad = True
    if bad:
        return ModelFile(path, DAMAGED, "One of its operators can't be read.", **more)
    # Up to IR 3 a weight had to be listed as an input too. It can be fed, but nobody has to.
    fed = tuple(t for t in inputs if t.name not in weights.names)
    counts = sorted(operators.counts.items(), key=lambda item: (-item[1], item[0]))
    label = lambda key: "%s:%s" % key if key[0] else key[1]
    return ModelFile(path, OK, ir=top["ir"] or 0, opsets=tuple(opsets), graph=name, metadata=tuple(metadata),
                     producer=" ".join(p for p in (top["producer"], top["version"]) if p), inputs=fed, outputs=tuple(outputs),
                     operators=tuple((label(k), n) for k, n in counts),
                     foreign=tuple(sorted(label(k) for k in operators.counts if k[0] and k not in own)),
                     parameters=weights.parameters, external=_external(os.path.dirname(path), weights.files, late),
                     unread=tuple(unread), **more)


def _opset(src: _Bytes, span) -> Tuple[str, int]:
    domain, version = "", 0
    for number, kind, value in src.fields(span):
        if number == 1 and kind == 2:
            domain = src.text(value)
        elif number == 2 and kind == 0:
            version = _signed(value)
    return domain, version


def _function(src: _Bytes, span, operators: _Operators, weights: _Weights) -> Tuple[str, str]:
    """An operator the file defines itself, as (domain, name). What it is made of counts too."""
    name = domain = ""
    for number, kind, value in src.fields(span):
        if number == 1 and kind == 2:
            name = src.text(value)
        elif number == 10 and kind == 2:
            domain = src.text(value)
        elif number == 7 and kind == 2:
            operators.node(src, value, weights, 0)
    return domain, name


__all__ = ["CUT_SHORT", "DAMAGED", "MISSING", "NOT_ONNX", "OK", "UNREADABLE", "External", "ModelFile", "Tensor", "read"]
