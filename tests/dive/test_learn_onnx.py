"""The hand-written ONNX file, run by onnxruntime, gives the model's own numbers."""
import numpy as np
import pytest

from synapse.dive.learn import fit, onnx_out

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
