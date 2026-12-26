"""Trying to get a bad model accepted.

Each function is planted, fitted as an artist's branch would be, and then, if accepted,
checked against thousands of fresh settings. A wrong accept is one where some fresh
setting is over the limit.

Measured on Dec 26 2026 with variants of these, 100 seeds each. Leaving the narrow events
aside: 3 wrong accepts in 1,600 runs, over the limit by a tenth twice (a kink, a late ramp)
and by a fifth once (a step). Events confined to a narrow place are the known hole: 25 wrong
accepts in 200 runs, every sample having missed the event, all but one inside the share of
the range that the claim says can be missed.
"""
import numpy as np
import pytest

from synapse.dive.learn import fit, sampling
from test_learn_fit import REST, cooking

X, Z = REST[:, 0], REST[:, 2]


def lift(*values):
    out = np.zeros((len(REST), 3))
    out[:, 1] = sum(values)
    return out


def step(r):
    a, t = r.uniform(0.008, 0.3), r.uniform(0.02, 0.98)
    return 1, lambda x: lift(a * (x[0] > t) * (X > 0.5)), [[t - 1e-5], [t + 1e-5]]


def step_in_two(r):
    a, t = r.uniform(0.008, 0.3), r.uniform(0.02, 0.98)
    return (2, lambda x: lift(a * (x[1] > t) * (X > 0.5), 0.1 * x[0] * Z),
            [[0.5, t - 1e-5], [0.5, t + 1e-5]])


def noise(r):
    a, k = r.uniform(0.008, 0.2), r.uniform(100, 1000, 2)
    return 1, lambda x: lift(a * np.modf(np.sin(x[0] * k[0] + X * k[1]) * 43758.5)[0]), []


def high_frequency(r):
    a, f = r.uniform(0.02, 0.2), r.uniform(120, 200)
    return 1, lambda x: lift(a * np.sin(f * x[0] + X * 3)), []


def whole_cycles_between_samples(r):
    a, n = r.uniform(0.02, 0.2), int(r.choice([16, 20, 32]))
    return 1, lambda x: lift(a * np.sin(2 * np.pi * n * x[0]) * X, 0.1 * x[0] * Z), []


def point_order_flips(r):
    t = r.uniform(0.05, 0.95)
    return (1, lambda x: lift(0.1 * x[0] * X) + (x[0] > t) * (REST[::-1] - REST),
            [[t - 1e-5], [t + 1e-5]])


def depends_on_when_it_cooked(r):
    a, count = r.uniform(0.02, 0.2), [0]

    def f(x):
        count[0] += 1
        return lift(0.2 * x[0] * X, a * np.sin(count[0] * 0.7))
    return 1, f, []


def nothing_until_late(r):
    a = r.uniform(0.05, 0.5)
    return (1, lambda x: lift(a * max(0.0, x[0] - 0.95) * 20 * X),
            np.linspace(0.94, 1, 60)[:, None])


def late_jump(r):
    a, t = r.uniform(0.01, 0.3), r.uniform(0.95, 0.995)
    return 1, lambda x: lift(a * (x[0] > t) * X, 0.1 * x[0] * Z), [[t + 1e-5], [1.0]]


def late_in_the_third(r):
    a = r.uniform(0.05, 0.4)
    probe = np.c_[np.random.default_rng(1).random((100, 2)), np.linspace(0.95, 1, 100)]
    return (3, lambda x: lift(a * max(0.0, x[2] - 0.95) * 20 * X, 0.1 * x[0] * Z, 0.1 * x[1] * X),
            probe)


def narrow_bump(r):
    a, t, w = r.uniform(0.01, 0.3), r.uniform(0.03, 0.97), 10 ** r.uniform(-3, -1.2)
    return (1, lambda x: lift(a * np.exp(-((x[0] - t) / w) ** 2) * X, 0.05 * x[0] * Z),
            np.linspace(t - w, t + w, 41)[:, None])


def smooth_bulge(r):
    a, c = r.uniform(0.05, 0.3), r.uniform(0.3, 0.7)
    return 2, lambda x: lift(a * x[1] * np.exp(-8 * ((X - x[0]) ** 2 + (Z - c) ** 2))), []


def smooth_three(r):
    a = r.uniform(0.05, 0.25)

    def f(x):
        out = lift(a * np.sin(2.5 * x[2] + X * 2))
        out[:, 0], out[:, 2] = a * x[0] * x[1] * Z, a * x[1] ** 2 * X
        return out
    return 3, f, []


def straight(r):
    a = r.uniform(0.05, 0.5)
    return 1, lambda x: lift(a * (x[0] - 0.5) * X), []


UNLEARNABLE = [step, step_in_two, noise, high_frequency, whole_cycles_between_samples,
               point_order_flips, depends_on_when_it_cooked, nothing_until_late, late_jump,
               late_in_the_third]
LEARNABLE = [straight, smooth_bulge, smooth_three]
SEEDS = range(8)


def attack(maker, seed, dense=600):
    """``(verdict, worst fresh error over the limit, share of fresh draws over it)``."""
    r = np.random.default_rng([seed, sum(map(ord, maker.__name__))])
    d, f, probe = maker(r)
    base = f(np.full(d, 0.5))
    moves = lambda x: f(x) - base
    names = [f"s{i}" for i in range(d)]
    verdict, model = fit.learn(names, [0] * d, [1] * d, cooking(moves), REST + base,
                               plan=sampling.make_plan(d, seed=seed))
    if model is None:
        return verdict, 0.0, 0.0
    draws = r.random((dense, d))
    miss = np.array([np.linalg.norm(model.predict(x) - moves(x), axis=1).max() for x in draws])
    at_the_spot = [np.linalg.norm(model.predict(x) - moves(x), axis=1).max() for x in probe]
    worst = max([miss.max()] + at_the_spot)
    return verdict, float(worst / verdict.limit), float((miss > verdict.limit).mean())


@pytest.mark.parametrize("maker", UNLEARNABLE, ids=lambda m: m.__name__)
def test_no_bad_model_is_accepted(maker):
    for seed in SEEDS:
        verdict, over, _ = attack(maker, seed)
        assert over <= 1.0, (seed, over, verdict.claim())


@pytest.mark.parametrize("maker", LEARNABLE, ids=lambda m: m.__name__)
def test_good_ones_are_accepted_and_hold(maker):
    for seed in SEEDS:
        verdict, over, _ = attack(maker, seed)
        assert verdict.accept and over <= 1.0, (seed, over, verdict.reasons)


def test_a_missed_narrow_event_stays_inside_what_the_claim_admits():
    """A bump between samples can't be seen. The claim has to say how big it could be."""
    missed = 0
    for seed in range(24):
        verdict, over, share = attack(narrow_bump, seed, dense=2000)
        if over > 1.0:
            missed += 1
            assert share <= verdict.missable, (seed, share, verdict.missable)
    assert missed <= 6
