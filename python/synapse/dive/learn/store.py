"""One measured setting, one file. Written whole or not at all, and checked when read."""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np


@dataclass
class Sample:
    values: list                              # slider values that were set
    points: Optional[np.ndarray] = None       # (points, 3) float32, None when it failed
    topology: str = ""                        # counts and wiring of the mesh
    seconds: float = 0.0                      # cook time
    error: str = ""                           # why there are no points
    attributes: dict = field(default_factory=dict)   # other point data -> hash


def write_json(path: str, data) -> None:
    tmp = path + ".part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def read_json(path: str):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _checksum(points: np.ndarray) -> str:
    return hashlib.sha256(np.ascontiguousarray(points, np.float32).tobytes()).hexdigest()


def write_sample(path: str, sample: Sample) -> None:
    points = np.zeros((0, 3), np.float32) if sample.points is None else sample.points
    meta = {"values": [float(v) for v in sample.values], "topology": sample.topology,
            "seconds": sample.seconds, "error": sample.error, "attributes": sample.attributes,
            "failed": sample.points is None, "sha256": _checksum(points)}
    tmp = path + ".part"
    with open(tmp, "wb") as f:
        np.savez(f, meta=json.dumps(meta), points=np.asarray(points, np.float32))
    os.replace(tmp, path)


def read_sample(path: str, values=None) -> Optional[Sample]:
    """The sample, or None when the file is missing, damaged or for other slider values."""
    try:
        with np.load(path, allow_pickle=False) as f:
            meta = json.loads(str(f["meta"]))
            points = np.array(f["points"], np.float32)
        if _checksum(points) != meta["sha256"]:
            return None
        if values is not None and not np.allclose(meta["values"], values, rtol=0, atol=1e-12):
            return None
        return Sample(meta["values"], None if meta["failed"] else points, meta["topology"],
                      meta["seconds"], meta["error"], meta["attributes"])
    except (OSError, ValueError, KeyError):
        return None
    except Exception:  # noqa: BLE001 -- a half-written zip raises its own types
        return None
