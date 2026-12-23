# Sight bench

Times the picture comparison (docs/SIGHT.md) on the CPU and on the graphics card.

```
python bench.py                       # generated pictures: 960x540, 1920x1080, 3840x2160
python bench.py --frames D:/renders   # your own EXRs, paired by size
python bench.py --accuracy 100        # also: known changes, and 100 noise-only pairs of each kind
```

Use the worker's Python (OpenCV, NumPy, OpenImageIO). Without CUDA the card's rows stay
empty. It writes `results/bench.json`, or the file named with `--out`.

## Reading the table

All times are milliseconds, the median of `--repeat` runs (3).

| Column | What it is |
|---|---|
| `process` | Starting and closing Python |
| `load` | Loading OpenCV, NumPy and OpenImageIO |
| `read` | Reading both EXRs |
| `first` | The comparison in a new process. On the card this includes starting CUDA |
| `total` | All of the above: what a prompt waits for, plus drawing the comparison |
| `upload` | Copying both pictures to the card, warm |
| `pixel_step` | The part that can run on the card, warm, upload included |
| `warm_compare` | The whole comparison, warm: what a worker that stays open would cost |

`first` on the card less `warm_compare` on the card is about what CUDA costs to start.

The crossover on `total` is where `MIN_PIXELS` in `retina/change_cuda.py` belongs. It is
2,000,000 now, which is an estimate.

## Not measured yet

Nothing here has run on a graphics card, or on real renders. The scenes in `scenes.py`
are generated, and so is their noise.
