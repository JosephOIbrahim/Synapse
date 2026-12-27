"""The stand-in model: fitted honestly, refused with a reason, small in memory."""
import numpy as np
import pytest

from synapse.dive.learn import fit, sampling


def shape(n=14):
    g = np.linspace(0.0, 1.0, n)
    u, v = np.meshgrid(g, g)
    return np.c_[u.ravel(), 0.1 * np.sin(3 * u).ravel(), v.ravel()]


REST = shape()


def bend(x, rest=REST):
    """A smooth two-slider deform, as moves from the middle of both sliders."""
    a = 1.5 * (x[0] - 0.5) * rest[:, 2]
    out = np.zeros((len(rest), 3))
    out[:, 0] = 0.4 * np.sin(a)
    out[:, 1] = 0.4 * (1 - np.cos(a)) + 0.3 * (x[1] - 0.5) * rest[:, 0] ** 2
    return out


def cooking(function, log=None):
    def cook(which, settings):
        if log is not None:
            log.append((which, np.array(settings)))
        return np.stack([function(x).ravel() for x in settings]).astype(np.float32)
    return cook


def test_a_smooth_branch_is_accepted_and_holds_on_fresh_settings():
    verdict, model = fit.learn(["bend", "lift"], [0, 0], [1, 1], cooking(bend), REST)
    assert verdict.accept, verdict.reasons
    for x in np.random.default_rng(3).random((500, 2)):
        miss = np.linalg.norm(model.predict(x) - bend(x), axis=1).max()
        assert miss <= verdict.limit
    assert verdict.claim().startswith("Preview only.") and "never saw" in verdict.claim()
    assert fit.ALWAYS_TRUE in verdict.claim()
    assert "no problem" not in verdict.claim().lower()


def test_sliders_in_their_own_units():
    lo, hi = [-90.0, 2.0], [90.0, 5.0]
    real = lambda x: bend([(x[0] + 90) / 180, (x[1] - 2) / 3])
    verdict, model = fit.learn(["angle", "lift"], lo, hi, cooking(real), REST)
    assert verdict.accept, verdict.reasons
    assert np.abs(model.predict([30.0, 4.0]) - real([30.0, 4.0])).max() < verdict.limit
    assert set(verdict.worst_at) == {"angle", "lift"} and 2.0 <= verdict.worst_at["lift"] <= 5.0
    assert model.out_of_range([30.0, 4.0]) == []
    assert model.out_of_range([91.0, 1.0]) == ["angle", "lift"]


def test_the_sealed_settings_are_fixed_first_and_read_last():
    log = []
    fit.learn(["a", "b"], [0, 0], [1, 1], cooking(bend, log), REST)
    assert [which for which, _ in log][-1] == "sealed"
    assert [which for which, _ in log].count("sealed") == 1
    plan = sampling.make_plan(2)
    assert np.array_equal(log[-1][1], plan.sealed)
    used = np.vstack([x for which, x in log if which != "sealed"])
    for row in plan.sealed:
        assert np.abs(used - row).max(1).min() > 1e-6


def test_the_plan_is_the_same_every_time_and_fills_the_space():
    a, b = sampling.make_plan(3), sampling.make_plan(3)
    for name in ("fit", "choose", "sealed"):
        assert np.array_equal(getattr(a, name), getattr(b, name))
        assert ((getattr(a, name) >= 0) & (getattr(a, name) <= 1)).all()
    assert {(0.0, 0.0, 0.0), (1.0, 1.0, 1.0), (0.5, 0.5, 0.5)} <= {tuple(r) for r in a.fit}
    spread = sampling.COUNTS[3][2]
    for j in range(3):                                  # one sealed setting in every slice
        assert sorted((a.sealed[:spread, j] * spread).astype(int)) == list(range(spread))


@pytest.mark.parametrize("sliders", [1, 2, 3])
def test_the_extra_sealed_settings_close_the_widest_gaps(sliders):
    plan = sampling.make_plan(sliders)
    spread = sampling.COUNTS[sliders][2]
    used = np.vstack([plan.fit, plan.choose, plan.sealed[:spread]])
    every = np.vstack([plan.fit, plan.choose, plan.sealed])
    widest = lambda rows, j: np.diff(np.unique(np.r_[0.0, 1.0, rows[:, j]])).max()
    for j in range(sliders):
        assert widest(every, j) < 0.75 * widest(used, j)
    for row in plan.sealed:                             # still nothing it was shaped on
        assert np.abs(np.vstack([plan.fit, plan.choose]) - row).max(1).min() > 1e-6


def refused(function, names=("a",)):
    d = len(names)
    verdict, model = fit.learn(list(names), [0] * d, [1] * d, cooking(function), REST)
    assert not verdict.accept and model is None and verdict.reasons
    assert verdict.claim().startswith("No preview was made")
    return verdict


def lift(amount):
    out = np.zeros((len(REST), 3))
    out[:, 1] = amount
    return out


def test_refusals_say_why():
    assert "moved no point" in refused(lambda x: lift(0.0)).reasons[0]
    assert any("limit" in r for r in refused(lambda x: lift(0.2 * (x[0] > 0.31))).reasons)
    assert any("not-a-number" in r for r in refused(lambda x: lift(np.nan if x[0] > 0.7 else x[0])).reasons)
    refused(lambda x: lift(0.2 * max(0.0, x[0] - 0.95) * 20 * REST[:, 0]))


def test_rows_on_disk_give_the_same_answer(tmp_path):
    def mapped(which, settings):
        rows = cooking(bend)(which, settings)
        path = tmp_path / f"{which}.f32"
        rows.tofile(path)
        return np.memmap(path, np.float32, "r", shape=rows.shape)

    plain = fit.learn(["a", "b"], [0, 0], [1, 1], cooking(bend), REST)[0]
    disk = fit.learn(["a", "b"], [0, 0], [1, 1], mapped, REST)[0]
    assert disk.accept and disk.worst == pytest.approx(plain.worst, rel=1e-6)


def test_blocks_of_columns_match_one_block(monkeypatch):
    def both():
        verdicts = []
        for block in (one, 600):
            monkeypatch.setattr(fit, "_BLOCK", block)
            verdicts.append(fit.learn(["a", "b"], [0, 0], [1, 1], cooking(bend), REST)[0])
        return verdicts

    one = fit._BLOCK
    # Three ways of fitting come out equally good here, so the last digit of a sum picks between them,
    # and that digit depends on the machine. Left with one way, only the blocks can make a difference.
    assert all(verdict.accept for verdict in both())
    monkeypatch.setattr(fit, "_candidates", lambda z: [("cubic", 1.0, 1e-6, 3)])
    whole, sliced = both()
    assert whole.accept and sliced.accept
    assert sliced.worst == pytest.approx(whole.worst, abs=1e-3 * whole.limit)


def test_a_model_survives_saving(tmp_path):
    _, model = fit.learn(["a", "b"], [0, 0], [1, 1], cooking(bend), REST)
    model.save(tmp_path / "m.npz")
    again = fit.Model.load(tmp_path / "m.npz")
    assert np.array_equal(again.predict([0.2, 0.9]), model.predict([0.2, 0.9]))


def test_left_one_out_is_exact():
    """The quick formula equals refitting without the setting."""
    rng = np.random.default_rng(0)
    z = rng.random((20, 2)) * 2 - 1
    w = np.c_[np.sin(2 * z[:, 0]), z[:, 1] ** 2]
    pw = fit.powers(2, 1)
    weights, poly = fit._solve("cubic", z, w, 1.0, 0.0, pw)
    model = fit.Model(["a", "b"], [-1, -1], [1, 1], "cubic", 1.0, z, weights, pw, poly,
                      np.zeros(3), np.zeros((2, 3)))
    miss = fit.left_out(model, w)
    for i in (0, 7, 19):
        keep = np.arange(20) != i
        cw, cp = fit._solve("cubic", z[keep], w[keep], 1.0, 0.0, pw)
        r2 = ((z[i] - z[keep]) ** 2).sum(-1)
        guess = fit._terms(z[i:i + 1], pw) @ cp + fit._kernel("cubic", r2, 1.0) @ cw
        assert np.allclose(w[i] - guess[0], miss[i], atol=1e-6)
