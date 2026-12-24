# Sight bench

Times the picture comparison and the picture checks (docs/SIGHT.md) on the CPU and on the graphics card.

```
python bench.py                       # generated pictures: 960x540 up to 7680x4320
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

The crossover on `total` is where `MIN_PIXELS` belongs: in `retina/change_cuda.py` for the
comparison (2,000,000 now) and in `retina/picture_cuda.py` for the checks (8,000,000 now).
Both are estimates. If the card is faster at no size, it stays off for that job.

In the table of the checks, `warm_compare` is the whole check, warm.

## Not measured yet

Nothing here has run on a graphics card, or on real renders. The scenes in `scenes.py`
are generated, and so is their noise.
