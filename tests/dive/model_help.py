"""Scenes that use .onnx files, on top of the stand-in: ONNX settings, volumes, image and task networks.

``Studio(scene, tmp_path, monkeypatch)`` adds what the stand-in lacks for one test and takes it back
after. Every method it adds to a Houdini class is checked against the symbol table, like the rest."""
import json

import stand_in.parms as parms
import stand_in.scene as scenes
from stand_in import _strict as S
from stand_in import catalog, geometry, node as N, sops

_COUNTED = {"inputs": "in", "outputs": "out", "model_inputs": "model_input_", "model_outputs": "model_output_",
            "node_inputs": ("node_input_", "input#", "inputrgba", "resample_"), "node_outputs": ("node_output_", "output#")}


def _templates(counter):
    starts, names = _COUNTED[counter], set()
    for category in ("Sop", "Cop"):
        for name, spec in catalog.types(category).items():
            if name.split("::")[0] not in ("onnx", "ml_regressioninference", "ml_regressioninferencecore"):
                continue
            if any(p["name"] == counter for p in spec["parms"]):
                names |= {p["name"] for p in spec["parms"] if "#" in p["name"] and p["name"].startswith(starts)}
    return tuple(sorted(names))


@S.hou_class("hou.primType")
class _PrimType(S.Strict):
    def __init__(self, name):
        self.__dict__["_n"] = name

    def __repr__(self):
        return "primType.%s" % self._n


@S.hou_class("hou.Volume")
class Volume(S.Strict):
    def __init__(self, name, size):
        self.__dict__.update(_name=name, _size=size)

    def resolution(self):
        return self._size

    def channelCount(self):
        return 1

    def type(self):
        return _PrimType("Volume")

    def attribValue(self, _attrib):
        return self._name


@S.hou_class("hou.VDB")
class VDB(Volume):
    def type(self):
        return _PrimType("VDB")


@S.hou_class("hou.ImageLayer")
class Layer(S.Strict):
    def __init__(self, size, channels):
        self.__dict__.update(_size=size, _channels=channels)

    def bufferResolution(self):
        return self._size

    def channelCount(self):
        return self._channels


@S.hou_class("hou.CopNode")
class CopNode(N.OpNodeBase):
    """Holds the image a test gave it, or none."""

    def layer(self, output_index=0):
        if self._dirty and self._scene._guard is False:
            self._scene.violations.append("cooked %s without a yes" % self.path())
        return self.__dict__.get("_image")

    def isBypassed(self):
        return self._bypass


# As they were before the first Studio, so a test can make two.
_REAL_CLASS, _EXISTS, _COPY = scenes._node_class, N.NodeBase._instance_exists, geometry.Geo.copy
_PRIMS, _INTRINSIC, _FIND = geometry.Geometry.prims, geometry.Geometry.intrinsicValue, geometry.Geometry.findPrimAttrib


class Studio:
    def __init__(self, scene, folder, monkeypatch):
        self.scene, self.folder = scene, folder
        for counter in _COUNTED:
            monkeypatch.setitem(parms.COUNTERS, counter, _templates(counter))
        monkeypatch.setattr(scenes, "_node_class", lambda c, t: CopNode if c == "Cop" else _REAL_CLASS(c, t))

        def nine(node, state, name):            # "input_shape12" is the second size of input 1, not input 12
            return _EXISTS(node, state, name[:-1] if state.spec.get("num_components") == 9 else name)
        monkeypatch.setattr(N.NodeBase, "_instance_exists", nine)
        held = lambda g: getattr(g._geo, "_volumes", ())
        monkeypatch.setattr(geometry.Geometry, "prims", lambda g: held(g) or _PRIMS(g))
        monkeypatch.setattr(geometry.Geometry, "intrinsicValue", lambda g, n: len(held(g)) if held(g) and n == "primitivecount" else _INTRINSIC(g, n))
        monkeypatch.setattr(geometry.Geometry, "findPrimAttrib", lambda g, n: object() if held(g) and n == "name" else _FIND(g, n))

        def with_volumes(geo):
            new = _COPY(geo)
            new._volumes = getattr(geo, "_volumes", ())
            return new
        monkeypatch.setattr(geometry.Geo, "copy", with_volumes)
        self.geo = scene.geo("ml")

    # -- files

    def save(self, proto, name="net.onnx"):
        path = self.folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(proto if isinstance(proto, bytes) else proto.SerializeToString())
        return str(path)

    # -- what arrives

    def points(self, count=100, name="points1", parent=None, **attributes):
        """A node with ``count`` points. Each attribute is a size, or a list of values."""
        def fill(geo, _cook):
            geo.set_topology([[0.0, 0.0, 0.0]] * count, [])
            for key, value in attributes.items():
                where, key = key.split("__") if "__" in key else ("point", key)
                size = {"point": count, "prim": geo.nprims, "detail": 1}[where]
                geo.set(where, key, [[1.0] * value] * size if isinstance(value, int) else value, "string" if isinstance(value, list) and isinstance(value[0], str) else None)
        source = self.scene.node(parent or self.geo, "box", name + "_box")
        node = self.scene.node(parent or self.geo, "null", name, source)
        self.scene.set_python(node, fill)
        return node

    def volumes(self, name="volumes1", vdb=False, **sizes):
        def fill(geo, _cook):
            geo._volumes = tuple((VDB if vdb else Volume)(n, s) for n, s in sizes.items())
        source = self.scene.node(self.geo, "box", name + "_box")
        node = self.scene.node(self.geo, "null", name, source)
        self.scene.set_python(node, fill)
        return node

    def network(self, kind, name):
        """A network of images ("Cop") or tasks ("Top") under /obj."""
        net = self.scene._make(self.scene.obj, name, "Object", {"Cop": "copnet", "Top": "topnet"}[kind], N.OpNode)
        net.__dict__["_child_category"] = kind
        return net

    def image(self, net, name, size, channels, cooked=True):
        node = self.scene._make(net, name, "Cop", "file", CopNode)
        node.__dict__.update(_image=Layer(size, channels), _dirty=not cooked)
        return node

    # -- the nodes

    def onnx(self, source, path, inputs=(), outputs=(), name="onnx1", parent=None, **more):
        """``inputs``: dicts with name, dtype, shape, type, data."""
        values = {"modelfile": path, "inputs": len(inputs), "outputs": len(outputs), **more}
        for side, rows in (("input", inputs), ("output", outputs)):
            for i, row in enumerate(rows):
                for key, value in row.items():
                    if key == "shape":
                        value = tuple(value) + (0,) * (9 - len(value))
                    values["%s_%s%d" % (side, key, i + 1)] = value
        node = self.scene.node(parent or self.geo, "onnx", name, source)
        self.scene.set(node, **values)
        self.scene.set_python(node, lambda _geo, _cook: None)       # it cooks without a word
        return node

    def cook(self):
        self.scene.cook_all()

    def ask(self, call, *args, **more):
        """Asks with the scene guarded: a change or a cook fails the test."""
        before = self.scene.fingerprint()
        with self.scene.read_only():
            answer = call(*args, hou=self.scene.hou, **more)
        assert self.scene.fingerprint() == before
        return answer


def parms_of(category, type_name):
    return {p["name"]: p for p in catalog.types(category)[type_name]["parms"]}


def plain(answer):
    return json.dumps(answer, default=lambda o: getattr(o, "__dict__", str(o)))
