"""The hand-written ONNX file, run by onnxruntime, gives the model's own numbers."""
import numpy as np
import pytest

from synapse.dive.learn import fit, onnx_out, save_as_onnx

ort = pytest.importorskip("onnxruntime")


@pytest.mark.parametrize("kind", ["poly", "gauss", "inverse", "cubic", "plate"])
@pytest.mark.parametrize("degree", [1, 3])
def test_onnx_matches_the_python_model(tmp_path, kind, degree):
    rng = np.random.default_rng(1)
    z = rng.random((12, 2)) * 2 - 1
    pw = fit.powers(2, degree)
    model = fit.Model(["a", "b"], [-3.0, 10.0], [5.0, 20.0], kind, 0.7, z,
                      rng.standard_normal((12, 3)) * 0.1, pw, rng.standard_normal((len(pw), 3)),
                      rng.standard_normal(21), rng.standard_normal((3, 21)))
    onnx_out.export(model, str(tmp_path / "m.onnx"))
    session = ort.InferenceSession(str(tmp_path / "m.onnx"), providers=["CPUExecutionProvider"])
    # fresh settings, a centre itself (r = 0), and one outside the range
    for x in ([1.0, 12.5], list(model.lo + (z[0] + 1) / 2 * (model.hi - model.lo)), [9.0, 9.0]):
        got = session.run(None, {"controls": np.array(x, np.float32)})[0]
        assert got.shape == (7, 3)
        assert np.allclose(got, model.predict(x), atol=1e-4)
    try:
        import onnx
    except ImportError:
        return
    onnx.checker.check_model(str(tmp_path / "m.onnx"), full_check=True)


def test_save_as_onnx_writes_the_jobs_model(tmp_path):
    rng = np.random.default_rng(4)
    z, pw = rng.random((9, 1)) * 2 - 1, fit.powers(1, 1)
    model = fit.Model(["a"], [0.0], [2.0], "cubic", 1.0, z, rng.standard_normal((9, 2)) * 0.1, pw,
                      rng.standard_normal((len(pw), 2)), rng.standard_normal(12),
                      rng.standard_normal((2, 12)))
    model.save(str(tmp_path / "model.npz"))
    path = save_as_onnx(str(tmp_path), str(tmp_path / "shared.onnx"))
    session = ort.InferenceSession(path, providers=["CPUExecutionProvider"])
    got = session.run(None, {"controls": np.array([0.4], np.float32)})[0]
    assert np.allclose(got, model.predict([0.4]), atol=1e-4)
