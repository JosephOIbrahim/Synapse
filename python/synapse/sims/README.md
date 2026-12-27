# synapse.sims

Simulation caches by prompt, plus small Houdini 22 sim recipes, QC checks and the assays that prove them.

**Houdini 22.0.508 only.**

---

## The one cache write path

- `cache_control.py` + `cache_job.py`: cache one File Cache or Vellum I/O SOP (2.0 or later) by prompt. Estimate, start (only with the artist's yes), watch, stop, per-node Manual / Automatic.
- Everything else in this folder **builds**; only `cache_control` **writes**.

---

## Sim recipes (`h22_recipes.py`)

Each builder takes a parent node and options, and returns a dict: node paths, resolved types, every parm it set, notes.

**`mpm_sand_pile`**: box → `mpmsource` (Sandy, once) + `mpmcontainer` + slab → `mpmcollider` (Static) → `mpmsolver` → `OUT_` null. About 1,000 points.

**`mpm_jello_drop`**: box → `mpmsource` (Elastic, soft) + `mpmcontainer` → `mpmsolver` with its ground plane on.

**`cache_sim_versioned`**: a File Cache 2.0 after a sim: constructed path, `$HIP/geo`, `$HIPNAME.$OS`, versioning on, Simulation on, missing frames are errors.
- `cache_type="vellumio", streams=3` puts a Vellum I/O there instead, with geometry, constraints and collision wired through. Same folders and file names.
- It does **not** pick the version. `cache_control.estimate` / `start` plan a version folder that holds no files.

**`wedge_sim_cache`**: a topnet: Wedge (Value List into one sim parm) → ROP Fetch (`batchall`) → Wait for All. Each wedge gets its own folder (`.w`@wedgeindex``).
- **Built only.** SYNAPSE never cooks it: its writes would bypass `cache_control`. Cooking it is the artist's act.

Every builder:
- picks node types at runtime (`resolve_type`, highest installed version);
- sets menus **by token string** (`parm.set("token")`), never by index;
- clears the `$FSTART/$FEND` keyframes on a new ROP Fetch `range` and File Cache `f` before setting them;
- **raises** on a missing parm or menu token; never cooks, saves or writes.

Starting values are CPU-test guesses, not production settings.

---

## Cloth (`cloth.py`)

`make(hou, source, collider, pin)` turns one object or SOP into a light Vellum cloth in its own object under `/obj`. No source: a test sheet over a ball.

Object Merge → Fuse, Subdivide or Remesh (only where needed) → Vellum Constraints → Vellum Solver → Vellum I/O.

- Reads the source once, on the start frame, in world units. Large meshes are sampled and the reply says so.
- Refuses in words **before** it builds: packed, volumes, curves, no polygons, same node twice, pins that hold most of the cloth.
- One undo step. A failed build leaves nothing. The only change to the artist's scene is the source object's display flag.
- `PROVEN_IN_HOUDINI` stays False until the network has run on 22.0.508.

---

`qc.py`: point count, bounds, floor, NaN, max speed, attributes, stuck sim, frames on disk. `receipt.py`: digest, path redaction, pass / fail / not_run.

---

## How to run

**No Houdini:**

```
python -m pytest tests/test_sims_h22.py tests/test_sim_cache.py tests/test_vellum_cloth_build.py -q
```

The fake `hou` takes its node types, parms and menu tokens from the 22.0.508 dump in `rag/catalog/h22.0.508/`.

**Real hython (Windows, no window):**

```
powershell -ExecutionPolicy Bypass -File scripts\run_sims_assays.ps1 -OutDir harness\notes
```

- Default hython: `C:\Program Files\Side Effects Software\Houdini 22.0.508\bin\hython.exe`. Other builds are refused.
- Sets `HOUDINI_OCL_DEVICETYPE=CPU` and temp prefs for its own process only. `-Device GPU` cooks on the graphics card.
- Runs the probe (read-only), then the cook assay. Writes two receipts. Deletes its temp folder unless `-KeepTemp`.

**MPM is OpenCL.** On the processor the MPM Solver's own Kernel Options keep every grain from moving along Z (22.0.508). The recipes leave the options blank, and the cook checks that grains move along X and Z alike. `mpm_device.py` tells the artist about other solvers.

The cook receipt records the device before and after the cooks.
- Not a CPU → the MPM cook items **fail** with the reason (never a silent skip).
- No CPU OpenCL on the machine → re-run with `-Device GPU` to use the graphics card. Free the GPU first.

---

## Proven vs not yet

**Proven (pytest):** every type, parm, component count and menu token the recipes set exists on 22.0.508; token-only menu sets; keyframe clearing; the recipe cache is one `cache_job` accepts.

**UNVERIFIED (needs the assays on 22.0.508):**
- that the networks cook, and how long they take on CPU OpenCL;
- that `HOUDINI_OCL_DEVICETYPE=CPU` selects the CPU, and that `ocldeviceinfo()` reports it;
- the whole cloth network, and that a ROP Fetch can write Vellum I/O;
- that Subdivide and Remesh keep the point groups cloth pins use;
- anything in `PROBE_TARGETS` (Material Preset tokens, ROP Fetch Cache Mode, solver attributes);
- the background cache job on an MPM sim (its out-of-process hython must also see CPU OpenCL).
