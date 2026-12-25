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
comparison (13,000,000) and in `retina/picture_cuda.py` for the checks (22,500,000). SYNAPSE
starts a new worker each time, so `total` is the column that counts, not `warm_compare`. If the card is faster at no size, it stays off for that job.

In the table of the checks, `warm_compare` is the whole check, warm.

## Measured

RTX 4090 with a model and Houdini open, December 24, 2026, made-up pictures. Totals in
milliseconds, CPU / card, then the same warm:

| Size | Comparison | Warm | Checks | Warm |
|---|---|---|---|---|
| 960x540 | 512 / 615 | 53 / 55 | 446 / 570 | 12 / 15 |
| 1920x1080 | 579 / 703 | 87 / 74 | 490 / 612 | 30 / 23 |
| 2560x1440 | 668 / 774 | 126 / 97 | 537 / 674 | 52 / 36 |
| 3840x2160 | 856 / 933 | 175 / 119 | 681 / 744 | 92 / 49 |
| 7680x4320 | 2239 / 1908 | 500 / 305 | 1265 / 1216 | 317 / 139 |

48 frames at 3840x2160 (`sequence_bench.py`), best setup of each side: fireflies 17.43 s on
the CPU and 5.82 s on the card; the comparison 5.40 s and 5.43 s, so it stays on the CPU. With one process and
8 threads, which is how SYNAPSE runs it, one try each: fireflies 24.92 s and 6.54 s, the
comparison 9.60 s and 5.88 s.

### With about 3 GB of the card free

That is what the model server left on December 24. The times above were taken before SYNAPSE
kept 1 GB free, and memory fell to 0.5 GB during them. With that rule, one 4K firefly frame
needs 2,113 MB free: 1,089 to work in and 1,024 left alone. By arithmetic, not by a run:

- **One process, as SYNAPSE runs it, still fits.** It works on one frame at a time on the card, so 6.54 s against 24.92 s should hold, 3.8 times.
- **The 2.99 is not promised.** The card's best setup was two processes, and beside a second one some frames may go to the CPU. One process on the card against the CPU's best setup is 2.7 times (6.54 s and 17.43 s).
- **Under about 2.5 GB free at the start, or 2,113 MB later on, frames go to the CPU.** The run then takes up to the CPU's time and says why. Answers stay the same.

`harness/probes/card_full_probe.py` checks the last point on a real card: another program
fills it partway through a run, and never takes more than was free at the start. An earlier
form of it had no such limit. On December 24, with 4,651 MB free, it took 14.6 GB, because
Windows moved the model server's memory off the card instead of refusing. In that run 48
frames took 6.63 s on the card and 30.28 s on the processor, one try each.

Not timed: real renders at these sizes.
