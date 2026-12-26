"""Made-up scenes with .onnx files, shared by the panel tests and the pictures."""
import sys
from pathlib import Path

DIVE = Path(__file__).resolve().parents[1] / "dive"
if str(DIVE) not in sys.path:
    sys.path.insert(0, str(DIVE))


def studio(folder, monkeypatch):
    from model_help import Studio
    from stand_in import Scene, World
    return Studio(Scene(World()).install(monkeypatch), Path(folder), monkeypatch)


def row(name, data, shape, dtype="float32", type="point"):
    return dict(name=name, data=data, shape=shape, dtype=dtype, type=type)


def one_too_many(st):
    """The setup the card's first sentence is about: pscale got into the list."""
    import onnx_models as m
    source = st.points(2500, name="cloud", P=3, pscale=1)
    path = st.save(m.linear(3, 2), "wrinkle_weights.onnx")
    node = st.onnx(source, path, [row("x", "P pscale", (-1, 4))], [row("y", "uv:2", (-1, 2))], name="wrinkles")
    st.cook()
    return node


def two_inputs(st):
    """The second tensor has the wrong type, and one is missing its attribute."""
    import onnx_models as m
    from onnx import TensorProto as T
    source = st.points(480, name="cloud", P=3, piece=1)
    path = st.save(m.two(["N", 3], ["N", 1], second=T.INT64, names=("positions", "piece")), "piece_motion.onnx")
    node = st.onnx(source, path, [row("positions", "rest", (-1, 3)), row("piece", "piece", (-1, 1))],
                   [row("y", "P", (-1, 3)), row("z", "piece", (-1, 1), "int64")], name="piece_motion")
    st.cook()
    return node


def fits(st):
    import onnx_models as m
    node = st.onnx(st.points(2500, name="cloud", P=3), st.save(m.linear(3, 2), "wrinkle_weights.onnx"), [row("x", "P", (-1, 3))], [row("y", "uv:2", (-1, 2))], name="wrinkles")
    st.cook()
    return node


def whole_scene(st):
    import onnx_models as m
    one_too_many(st)
    net = st.scene.node(st.scene.node(st.geo, "subnet", "face_rig"), "subnet", "wrinkle_pass")
    deform = st.scene.node(net, "ml_deform", "ml_deform1")
    st.scene.set(deform, modelfile=st.save(m.linear(312, 64, inputs=(1,)), "models/face_deform.onnx"))
    images = st.network("Cop", "comp")
    mask = st.scene.node(images, "ml_computervisioninference", "find_people", st.image(images, "plate", (1920, 1080), 3))
    st.scene.set(mask, modelfile=st.save(m.conv([1, 3, 640, 640], 3), "models/people.onnx"), resolution=0)
    tasks = st.network("Top", "train")
    trainer = st.scene.node(tasks, "ml_trainregression", "train_face")
    folder = str(st.folder)
    st.scene.set(trainer, datasetfolder=folder + "/data", datasetbasename="data_set", modelsfolder=folder + "/models", modelbasename="face_deform", modelexportappendepoch=0)
    st.save(b"examples", "data/data_set.raw")
    st.cook()
    return st.scene.hou.node("/")
