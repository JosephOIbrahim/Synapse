"""Generated pictures for the picture checks: planted faults and clean ones.

Linear HxWx3 float32, like a render. ``practice`` is for tuning, ``exam`` is run once.
They share no scene. PASS_MARK.md has the rules.
"""
from __future__ import annotations

import sys
from collections import namedtuple
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "sight_bench"))
try:
    import scenes
finally:
    sys.path.pop(0)

#: ``fault`` is the check that has to speak, "" for a clean picture. ``box`` is where the
#: scene says the subject is (fractions, y from the top), or None.
Case = namedtuple("Case", "name fault picture mode box")

W, H = 960, 540


def _grid(w, h):
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    return (x + .5) / w, (y + .5) / h


def _soft(rng, w, h, size):
    import cv2
    small = rng.random((max(2, round(h / size)), max(2, round(w / size)))).astype(np.float32)
    return cv2.resize(small, (w, h), interpolation=cv2.INTER_CUBIC)


# -- backgrounds with nothing in them --------------------------------------------

def black(rng, w=W, h=H):
    return np.zeros((h, w, 3), np.float32)


def flat(rng, w=W, h=H):
    return np.full((h, w, 3), rng.uniform(.05, .6), np.float32) * rng.uniform(.8, 1.2, 3).astype(np.float32)


def backdrop(rng, w=W, h=H):
    x, y = _grid(w, h)
    glow = np.exp(-(((x - rng.uniform(.3, .7)) / .5) ** 2 + ((y - rng.uniform(.2, .6)) / .6) ** 2))
    return (rng.uniform(.1, .4) * (.25 + glow))[:, :, None] * rng.uniform(.8, 1.2, 3).astype(np.float32)


def table_edge(rng, w=W, h=H):
    out = backdrop(rng, w, h)
    line = int(h * rng.uniform(.6, .85))
    out[line:] *= rng.uniform(.3, .6)
    return out


# -- scenes with something in them ------------------------------------------------

def studio(rng, w=W, h=H, subject=True):
    """An upright box with a cap on a table, lit from one side."""
    out = table_edge(rng, w, h)
    x, y = _grid(w, h)
    cx, half, top, low = rng.uniform(.35, .65), rng.uniform(.05, .11), rng.uniform(.3, .42), rng.uniform(.72, .82)
    box = (cx - half, top - .1, cx + half, low)
    if subject:
        body = (abs(x - cx) < half) & (y > top) & (y < low)
        cap = (abs(x - cx) < half * .5) & (y > top - .1) & (y <= top)
        side = .3 + .7 * np.clip((x - cx) / half * .5 + .5, 0, 1)
        color, metal = rng.uniform(.08, .7, 3).astype(np.float32), rng.uniform(.3, .8, 3).astype(np.float32)
        out[body] = (side[:, :, None] * color)[body]
        out[cap] = ((.15 + .85 * abs(np.sin(x * 90)))[:, :, None] * metal)[cap]
    return out, box


def seamless(rng, w=W, h=H, subject=True):
    """A dark object on pure white: a product picture, meant to be white."""
    out = np.full((h, w, 3), 1.15, np.float32)
    x, y = _grid(w, h)
    cx, cy, r = rng.uniform(.4, .6), rng.uniform(.45, .55), rng.uniform(.17, .25)
    dx, dy = (x - cx) * w / h / r, (y - cy) / r
    inside = dx * dx + dy * dy < 1
    if subject:
        shade = np.clip(.5 - .4 * dx - .4 * dy, .05, 1)
        out[inside] = (shade[:, :, None] * rng.uniform(.1, .6, 3).astype(np.float32))[inside]
    return out, (cx - r * h / w, cy - r, cx + r * h / w, cy + r)


def night(rng, w=W, h=H):
    """Mostly black, a few small lamps and what they light. Dark on purpose."""
    out = np.full((h, w, 3), .002, np.float32)
    x, y = _grid(w, h)
    for _ in range(5):
        cx, cy = rng.uniform(.1, .9), rng.uniform(.25, .7)
        d2 = ((x - cx) * w / h) ** 2 + (y - cy) ** 2
        out += (.004 / (d2 + .006))[:, :, None] * np.array([1., .7, .35], np.float32)
        out[d2 < .012 ** 2] = 3.
    out[y > .75] *= .4
    return out


def landscape(rng, w=W, h=H):
    x, y = _grid(w, h)
    out = np.dstack([.25 + .4 * y, .35 + .35 * y, .6 + .1 * y]).astype(np.float32)
    for k in range(4):
        ridge = .35 + .14 * k + .12 * _soft(rng, w, 1, w / (5 + 4 * k))[0]
        ground = .25 * (.6 ** k) * (.6 + .8 * _soft(rng, w, h, 6))
        mask = y > ridge[None, :]
        out[mask] = (ground[:, :, None] * np.array([.7, .9, .5], np.float32))[mask]
    return out


def cloth(rng, w=W, h=H):
    """Close-up of a weave: fine detail everywhere, which is not noise."""
    x, y = _grid(w, h)
    weave = .5 + .25 * np.sin(x * w * .9) * np.sin(y * h * .9)
    folds = .3 + .7 * _soft(rng, w, h, 160)
    return (weave * np.clip(folds, .1, 2))[:, :, None] * rng.uniform(.2, .7, 3).astype(np.float32)


def shelves(rng, w=W, h=H):
    out = backdrop(rng, w, h) * .6
    for row in range(3):
        base = int(h * (.33 + .3 * row))
        out[base:base + 6] = .3
        x = int(w * .06)
        while x < w * .9:
            bw, bh = int(rng.uniform(.03, .09) * w), int(rng.uniform(.08, .22) * h)
            out[base - bh:base, x:x + bw] = rng.uniform(.03, .7, 3) * np.linspace(.5, 1, bw)[None, :, None]
            x += bw + int(rng.uniform(.005, .04) * w)
    return out


# -- how a picture reaches the check -----------------------------------------------

def _clean_look(picture, seed, look):
    if look == "viewport":
        return scenes.viewport(picture), "viewport"
    if look == "denoised":
        return scenes.denoised(picture, seed, .08), "render"
    return scenes.noisy(picture, seed, .02, 0.), "render"          # converged: a trace of grain


LOOKS = ("viewport", "denoised", "converged")


def _set(empties, clean, subjects, seeds):
    for number, seed in enumerate(seeds):
        for index, make in enumerate(empties):
            rng = np.random.default_rng(seed * 100 + index)
            for look in LOOKS:
                picture, mode = _clean_look(make(rng), seed, look)
                yield Case(f"empty {make.__name__} {look} {seed}", "empty", picture, mode, None)
        for index, make in enumerate(clean):
            rng = np.random.default_rng(seed * 100 + 50 + index)
            base, box = make(rng)
            for look in LOOKS:
                picture, mode = _clean_look(base, seed, look)
                yield Case(f"clean {make.__name__} {look} {seed}", "", picture, mode, box)
            dim, bright = base * 2. ** -rng.uniform(6, 8), base * 2. ** rng.uniform(5.5, 7)
            for look in ("viewport", "converged"):
                picture, mode = _clean_look(dim, seed, look)
                yield Case(f"dark {make.__name__} {look} {seed}", "dark", picture, mode, None)
                if make.__name__ == "night":
                    continue        # brighter, it is a normal evening picture, not a blown out one
                picture, mode = _clean_look(bright, seed, look)
                yield Case(f"bright {make.__name__} {look} {seed}", "bright", picture, mode, None)
            yield Case(f"noisy {make.__name__} {seed}", "noise",
                       scenes.noisy(base, seed, rng.uniform(.3, .6), 1e-4), "render", None)
        for index, make in enumerate(subjects):
            rng = np.random.default_rng(seed * 100 + 80 + index)
            base, box = make(rng, subject=False)
            for look in LOOKS:
                picture, mode = _clean_look(base, seed, look)
                yield Case(f"gone {make.__name__} {look} {seed}", "subject|empty", picture, mode, box)


def _plain(make):
    def made(rng):
        return make(rng), None
    made.__name__ = make.__name__
    return made


def _lamp(rng, subject=True):
    """The sphere and crate the picture comparison is tested on."""
    x, y, r = rng.uniform(.3, .5), rng.uniform(.4, .5), rng.uniform(.14, .22)
    base = scenes.scene(x=x, y=y, r=r, sphere=subject, checker=False, crate=subject)
    return base, (x - r * H / W, y - r, x + r * H / W, y + r)


def practice():
    return _set((black, backdrop), (_lamp, _plain(landscape)), (_lamp,), range(1, 7))


def exam(first=1000, seeds=8):
    """The scenes ``practice`` leaves out."""
    return _set((flat, table_edge), (studio, seamless, _plain(night), _plain(cloth), _plain(shelves)),
                (studio,), range(first, first + seeds))
