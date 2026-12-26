"""What each slider moves, read from measured shapes."""
import numpy as np

from synapse.dive.learn import store, xray
from synapse.dive.learn.xray import Slider

g = np.linspace(0.0, 1.0, 11)
U, V = np.meshgrid(g, g)
REST = np.c_[U.ravel(), V.ravel(), np.zeros(U.size)].astype(np.float32)
SLIDERS = [Slider("lift", 0.0, 0.0, 1.0), Slider("push", 0.0, 0.0, 1.0),
           Slider("unused", 2.0, 0.0, 4.0)]


def shape(values):
    lift, push, _ = values
    top = REST[:, 1] > 0.6
    out = REST.copy()
    out[top, 2] += lift * 0.5
    out[:, 0] += push * 0.1 + lift * push * 0.4 * REST[:, 1]
    return out


def measured(settings, function=shape, **change):
    def load(k):
        values = settings[k]
        return store.Sample(values, function(values), "quads", 0.25, **change)
    return load


def test_each_slider_says_how_far_where_and_with_what_held():
    settings = xray.sweep_settings(SLIDERS)
    assert settings[0] == [0.0, 0.0, 2.0]
    report = xray.analyse(SLIDERS, settings, measured(settings))
    lift, push, unused = report.sliders
    assert np.isclose(lift.travel, 0.5) and "the top" in lift.where and lift.share < 0.5
    assert np.isclose(push.travel, 0.1) and push.where == "over the whole shape"
    assert unused.travel == 0
    text = "\n".join(report.lines())
    assert "unused: moved nothing in this sweep" in text and "with lift=0, push=0" in text
    assert "does nothing" not in text


def test_what_two_sliders_do_only_together_is_named():
    settings = xray.sweep_settings(SLIDERS)
    report = xray.analyse(SLIDERS, settings, measured(settings))
    assert [(t.first, t.second) for t in report.together] == [("lift", "push")]
    assert np.isclose(report.together[0].extra, 0.4)


def test_a_range_that_breaks_is_reported_with_the_last_good_value():
    def breaking(values):
        return REST[:50] if values[0] > 0.6 else shape(values)

    settings = xray.sweep_settings(SLIDERS)
    report = xray.analyse(SLIDERS, settings, measured(settings, breaking))
    assert any("changes the point count from 0.666667 to 1 (fine at 0.5)" in b
               for b in report.sliders[0].breaks), report.sliders[0].breaks
    assert report.sliders[0].counts == [50, 121]


def test_errors_and_not_a_number_are_listed():
    settings = xray.sweep_settings(SLIDERS)

    def load(k):
        if settings[k][1] == 1.0:
            return store.Sample(settings[k], None, error="Invalid attribute")
        points = shape(settings[k])
        if settings[k][0] == 1.0:
            points[0] = np.nan
        return store.Sample(settings[k], points, "quads")

    report = xray.analyse(SLIDERS, settings, load)
    assert any("fails to cook (Invalid attribute)" in b for b in report.sliders[1].breaks)
    assert any("not-a-number" in b for b in report.sliders[0].breaks)
    assert report.failed


def test_a_sample_file_is_whole_or_ignored(tmp_path):
    path = str(tmp_path / "s.npz")
    store.write_sample(path, store.Sample([1.0, 2.0], REST, "quads", 0.5))
    assert np.array_equal(store.read_sample(path, [1.0, 2.0]).points, REST)
    assert store.read_sample(path, [1.0, 2.5]) is None
    data = open(path, "rb").read()
    open(path, "wb").write(data[: len(data) // 2])
    assert store.read_sample(path) is None
    store.write_sample(path, store.Sample([1.0], None, error="boom"))
    assert store.read_sample(path).points is None and store.read_sample(path).error == "boom"
