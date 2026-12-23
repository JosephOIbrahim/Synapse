"""Generated test pictures for sight: a shaded sphere (the lamp shade) and a crate on a floor.

Linear HxWx3 float32. Needs numpy; :func:`denoised` also needs cv2. Not renders: the
noise is made up to look like Monte Carlo noise (stronger where it is darker, long
bright tail, a few fireflies). Real pictures are still the test that counts.
"""

from __future__ import annotations

import numpy as np

BASE = dict(x=0.42, y=0.5, r=0.2, color=(0.6, 0.25, 0.15), light=(-0.6, -0.7, 0.8), power=1.0,
            tint=(1.0, 1.0, 1.0), floor=0.18, crate=True, sphere=True, checker=True)


def scene(w=960, h=540, **changes):
    s = {**BASE, **changes}
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    u, v = (xx + 0.5) / h, (yy + 0.5) / h
    light = np.asarray(s["light"], np.float32)
    light = light / np.linalg.norm(light)
    img = np.zeros((h, w, 3), np.float32)
    floor = v > 0.62
    if s["floor"]:
        shade = s["floor"] * (0.6 + 0.4 * light[2]) * np.ones_like(u)
        if s["checker"]:
            shade = shade * np.where((np.floor(u * 6) + np.floor(v * 9)) % 2 > 0, 1.0, 0.55)
        img += np.where(floor, shade, s["floor"] * (0.35 + 0.3 * v))[:, :, None]
        if s["sphere"]:     # soft contact shadow, away from the light
            sx, sy = s["x"] * w / h - 0.12 * light[0], s["y"] + s["r"] * 0.95
            dark = np.exp(-(((u - sx) / (s["r"] * 1.1)) ** 2 + ((v - sy) / (s["r"] * 0.3)) ** 2) * 1.5)
            img *= (1 - 0.7 * dark * floor)[:, :, None]
    if s["crate"]:
        cx = 0.78 * w / h
        box = (np.abs(u - cx) < 0.11) & (np.abs(v - 0.58) < 0.12)
        slats = 0.8 + 0.2 * np.sign(np.sin(v * 160))
        img[box] = (np.array([0.35, 0.24, 0.12], np.float32) * (0.5 + 0.5 * light[2]) * slats[:, :, None])[box]
    if s["sphere"]:
        dx, dy = (u - s["x"] * w / h) / s["r"], (v - s["y"]) / s["r"]
        z2 = 1 - dx * dx - dy * dy
        inside = z2 > 0
        z = np.sqrt(np.maximum(z2, 0))
        lam = np.maximum(dx * light[0] + dy * light[1] + z * light[2], 0)
        hx, hy, hz = light[0], light[1], light[2] + 1
        n = np.sqrt(hx * hx + hy * hy + hz * hz)
        gloss = np.maximum((dx * hx + dy * hy + z * hz) / n, 0)
        gloss = np.where(inside, np.minimum(gloss, 1), 0) ** 60
        ball = np.asarray(s["color"], np.float32) * (0.06 + lam)[:, :, None] + 0.5 * gloss[:, :, None]
        img[inside] = ball[inside]
    return (img * s["power"] * np.asarray(s["tint"], np.float32)).astype(np.float32)


def noisy(img, seed, level=0.15, fireflies=1e-5):
    """Monte Carlo-like: relative noise ``level`` at 0.18, more in the dark."""
    rng = np.random.default_rng(seed)
    y = img.mean(axis=2, keepdims=True)
    rel = np.minimum(level * np.sqrt(0.18 / np.maximum(y, 1e-3)), 1.5)
    shape = 1.0 / np.maximum(rel, 1e-3) ** 2
    shared = rng.standard_gamma(shape) / shape
    each = 1 + 0.25 * rel * rng.standard_normal(img.shape, np.float32)
    out = img * shared * np.maximum(each, 0)
    hot = rng.random(img.shape[:2]) < fireflies
    out[hot] += rng.uniform(5, 500, (int(hot.sum()), 1))
    return out.astype(np.float32)


def denoised(img, seed, level=0.15):
    """What a denoiser leaves: a few percent of soft blotches, edges kept."""
    import cv2

    h, w = img.shape[:2]
    rng = np.random.default_rng(seed)
    out = np.ones((h, w, 3), np.float32)
    for size, part in ((3, 0.12), (8, 0.08), (20, 0.05)):
        blot = cv2.GaussianBlur(rng.standard_normal((h, w, 3), np.float32), (0, 0), size)
        out += blot / blot.std() * level * part
    return img * np.maximum(out, 0)


def viewport(img, seed=None):
    """An 8-bit viewport picture read back to linear; ``seed`` adds one step of dither."""
    x = np.clip(img, 0, 1)
    code = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(np.maximum(x, 1e-9), 1 / 2.4) - 0.055) * 255
    if seed is not None:
        code = code + np.random.default_rng(seed).uniform(-0.5, 0.5, x.shape[:2])[:, :, None]
    v = np.clip(np.rint(code), 0, 255) / 255
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4).astype(np.float32)


#: name -> (changes at the end, extra changes at both ends, the kinds that are right)
CHANGES = {
    "light up half a stop": (dict(power=1.414), {}, {"brighter"}),
    "light down one stop": (dict(power=0.5), {}, {"darker"}),
    "light up a tenth": (dict(power=1.1), {}, {"brighter"}),
    "light made bluer": (dict(tint=(0.7, 1.0, 1.5)), {}, {"color"}),
    "sphere red to green": (dict(color=(0.15, 0.55, 0.2)), {}, {"color"}),
    "sphere red to blue": (dict(color=(0.15, 0.25, 0.7)), {}, {"color"}),
    "sphere twice as bright": (dict(color=(1.2, 0.5, 0.3)), {}, {"brighter"}),
    "sphere darker": (dict(color=(0.3, 0.125, 0.075)), {}, {"darker"}),
    "sphere moved far": (dict(x=0.6), {}, {"shape"}),
    "sphere moved a little": (dict(x=0.43), {}, {"shape"}),
    "sphere larger": (dict(r=0.24), {}, {"shape"}),
    "sphere gone": (dict(sphere=False), {}, {"shape"}),
    "crate appeared": (dict(crate=True), dict(crate=False), {"shape"}),
    "sphere gone, plain floor": (dict(sphere=False), dict(checker=False, crate=False), {"shape"}),
    "sphere gone, on black": (dict(sphere=False), dict(floor=0), {"shape"}),
    "light moved": (dict(light=(0.6, -0.7, 0.8)), {}, {"brighter", "darker"}),
    "light moved, on black": (dict(light=(0.6, -0.7, 0.8)), dict(floor=0), {"brighter", "darker"}),
    "small lamp brighter": (dict(power=1.0, color=(1.2, 0.5, 0.3)), dict(r=0.03), {"brighter"}),
}


def pair(name, w=960, h=540):
    end, both, kinds = CHANGES[name]
    start = {**both, **({} if name != "crate appeared" else {})}
    return scene(w, h, **start), scene(w, h, **{**both, **end}), kinds
