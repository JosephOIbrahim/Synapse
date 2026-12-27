# Smoke and Fire with the Pyro Solver (Houdini 22.0.508)

## Smoke and fire chain, start here
Mesh -> `pyrosource` -> `volumerasterizeattributes` -> `pyrosolver`, all in one Geometry object. No DOP network is needed.
The solver's input 1 (Python index 0) takes the source volumes, input 2 (index 1) the collider.
The solver reads named volumes, not points, so the rasterize node must sit between.
Smoke needs `density` and `temperature`. Fire needs `burn` too, sent to the solver's `flame` field.

## Build it in Python, step 1: source points
```python
geo = hou.node("/obj").createNode("geo", "pyro_table")
mesh = geo.createNode("torus", "burner")
points = geo.createNode("pyrosource", "source_points")
points.setInput(0, mesh)
points.parm("mode").set("0")
points.parm("particlesep").set(0.1)
points.parm("attributes").set(3)
for i, name in enumerate(("density", "temperature", "burn"), 1):
    points.parm(f"attribute{i}").set(name)
```
For smoke without fire leave `burn` out here and in the next two steps.

## Build it in Python, step 2: volumes
One VDB comes out for each name in `attributes`, which is empty at first. Give it the solver's voxel size.
```python
# points: pyrosource
raster = geo.createNode("volumerasterizeattributes", "volumes")
raster.setInput(0, points)
raster.parm("attributes").set("density temperature burn")
raster.parm("voxelsize").set(0.1)
```

## Build it in Python, step 3: solver
```python
solver = geo.createNode("pyrosolver", "solver")
solver.setInput(0, raster)
solver.parm("divsize").set(0.1)
pairs = (("density", "density"), ("temperature", "temperature"), ("burn", "flame"))
solver.parm("numsources").set(3)
for i, (volume, field) in enumerate(pairs, 1):
    solver.parm(f"source_volume{i}").set(volume)
    solver.parm(f"source_vfield{i}").set(field)
    solver.parm(f"source_voperator{i}").set("max")
```
Set every source yourself, whatever a new solver lists.

## Emit from a surface or from the inside
Pyro Source needs a mode for a mesh: its default, `1`, only keeps the points it is given.
`pscale` becomes Particle Separation x Particle Scale, unless the input already has `pscale`.
If no smoke shows, look at `pscale` first and raise `particlescale`.
Node: `pyrosource`
- `mode`: `0` scatters on the surface, `1` keeps the input points, `2` fills the inside of a closed mesh. Default `1`.
- `particlesep`: distance between points; smaller makes more points. Default 0.1.
- `particlescale`: size of each point against that distance. Default 2.
- `attributes`: how many attributes to make. Default 0.
- `attribute#`: `density`, `temperature`, `burn`, `v`, `custom` and others. Default `custom`.
- `scale#`: multiplies the finished value. Default 1.

## Match each source to a solver field
One entry per source: `source_volume#` is the incoming name, `source_vfield#` the solver field it feeds.
Usual pairs: `density` to `density`, `temperature` to `temperature`, `burn` to `flame`, `v` to `vel`.
SideFX recommends Maximum for flame: it refreshes the flame, where Add piles it up.
Node: `pyrosolver`
- `numsources`: number of entries. Set it yourself.
- `source_volume#`: name of the incoming volume. Default empty.
- `source_vfield#`: field in the simulation. Default empty.
- `source_rank#`: rank of the field: `scalar`, or `vector` for `vel`. Default `scalar`.
- `source_voperator#`: `max`, `add`, `copy`, `guide` (Pull) and others. Default `add`.

## Smoke comes out as an even, dull column
Break up the source before touching the solver: put an Attribute Noise between the Pyro Source and the rasterize node.
```python
# points: pyrosource
# raster: volumerasterizeattributes
noise = geo.createNode("attribnoise", "source_noise")
noise.setInput(0, points)
noise.parm("attribtype").set("float")
noise.parm("attribs").set("temperature")
noise.parm("operation").set("mult")
noise.parm("animated").set(1)
raster.setInput(0, noise)
```

## Source on a moving object
Let a Trail make `v` before the Pyro Source, name `v` on the rasterize node too, and pull `vel` toward it.
```python
# mesh: torus
# points: pyrosource
# solver: pyrosolver
trail = geo.createNode("trail", "motion")
trail.setInput(0, mesh)
trail.parm("result").set("velocity")
points.setInput(0, trail)
solver.parm("numsources").set(4)
solver.parm("source_volume4").set("v")
solver.parm("source_vfield4").set("vel")
solver.parm("source_rank4").set("vector")
solver.parm("source_voperator4").set("guide")
```

## More detail, or a faster test: voxel size
`divsize` (Voxel Size) is the main control of detail and of cost. Half the size takes about eight times the memory and time.
The default 0.1 suits a base about one unit across; use a larger size for a larger source. Settle the motion at a coarse size first.
Node: `pyrosolver`
- `divsize`: voxel size of the smoke. Default 0.1.
- `veldivscale`: coarser velocity only; about 2 or more saves time, loses motion detail. Default 1.

## Smoke rises too fast, too slowly or too high
Heat lifts smoke. Raise `buoyancylift` for a faster, taller rise. Lower `tempcooling` to keep the smoke hot and rising for longer.
Node: `pyrosolver`
- `enable_buoyancy`: turns the lift on. Default on.
- `buoyancylift`: strength of the lift. Default 1.
- `tempcooling`: how fast temperature falls to zero. Default 0.5.
- `temperature0`: kelvin where the temperature field is 0. Default 300.
- `temperature1`: kelvin where the temperature field is 1. Default 3000.
- `timescale`: above 1 speeds everything up, below 1 slows it down. Default 1.

## Smoke lingers or vanishes too soon
`dissipation` (default 0.1) is the share of smoke lost every 1/24 second: 0.1 takes away 10%, 1 removes it at once. Lower it for smoke that stays.
Leave `dissipation_doclamp` on: it clears smoke thinner than `dissipation_clampbelow` (default 0.005), which would keep the simulated region large and slow.

## Flames are too short, too tall, or make no smoke
`flames_lifespan` (default 2) is the seconds a flame value of 1 lasts. Raise it for longer flames; a value of 0.5 lasts half as long.
Flames make no smoke or heat of their own until you turn that on.
Node: `pyrosolver`
- `soot_doemit`: flame gives off smoke, as much as `soot_amount` (default 1). Default off.
- `temperature_doadd`: flame gives off heat, as much as `temperature_amount` (default 1). Default off.
- `div_doadd`: flame pushes the gas outward, for fireballs, by `div_amount` (default 0.7; negative pulls inward). Default off.

## Break up smooth smoke and flames
Get the overall motion right first. Each of these is off until its `enable_` switch is on.
Node: `pyrosolver`
- `disturbance`: fine detail at the thin edge of the smoke, switch `enable_disturbance`. Default 0.5.
- `shredding`: turns the flow without speeding it up, against straight vertical flames, switch `enable_shredding`. Default 0.5.
- `turbulence`: large swirls of size `turbulence_swirlsize`, switch `enable_turbulence`. Default 0.1.
- `viscosity`: higher makes a smoother, calmer flow, switch `enable_viscosity`. Default 0.

## Shredding or disturbance does nothing
Each one works only where a field says so. Shredding follows `flame`, so smoke without fire gets none: set `shredding_field` to `density`.
Disturbance fades out where `density` reaches 0.05; its limits are `disturbance_thresholdfield` and `disturbance_threshold`.
Detail smaller than a voxel can't show, so check `divsize` too.

## Blow the smoke sideways: wind
Turn on `enable_wind`, then set `wind_strength` (default 1) and `wind_direction` (default 1, 0, 0).
The wind isn't part of the exported `vel` unless `addwindtovel` is on.

## Smoke is cut off, or shows steps at its edge
The container follows the smoke by itself. With `clampsize` on it stops at a box, `maxsize` around `t`, and smoke that reaches the box vanishes.
Node: `pyrosolver`
- `resize_padding`: free space kept around the smoke. Raise it for stair steps at the edge; too much is slow. Default 0.3.
- `substeps`: most steps per frame. Raise it for stair steps, or streaks from fast motion. Default 1.
- `resize_field`: fields the container follows. Default `density flame`.

## Add a floor or a collider
For a flat floor set `closeystatus` to `below`. An object goes into input 2 (Python index 1).
Closed polygons work as they are; SideFX suggests a signed distance VDB. Only `gpu` needs it named `collision`. A fog VDB stops nothing.
```python
# solver: pyrosolver
solver.parm("closeystatus").set("below")
solver.parm("closeyat").set(0)
crate = geo.createNode("box", "crate")
collider = geo.createNode("vdbfrompolygons", "collider_sdf")
collider.setInput(0, crate)
solver.setInput(1, collider)
```
A moving one also needs points with `v`: merge in both outputs of a Collision Source.
If smoke passes through it, raise `col_iterations` (IOP Iterations).

## Sparse, dense or graphics card
`solver` picks the method. `sparse`, the default, works only where there is smoke. `dense` fills the whole container.
`gpu` (Minimal OpenCL) is fast for tests, but its container doesn't grow, it keeps no cache to scrub, and sources and colliders need a frame range.
`opencl` works only with `dense`.

## Play from the start frame
Each frame builds on the one before, so cook in order from `startframe`. After a change press Reset Simulation (`resimulate`) and start again.
```python
# solver: pyrosolver
solver.parm("resimulate").pressButton()
for frame in range(1, 49):
    hou.setFrame(frame)
    solver.cook()
```

## Save the simulation to disk
A new File Cache keeps `$FSTART` and `$FEND` in its range until the keyframes are deleted. Keep `cachesim` on: frames depend on each other.
The default file type `.bgeo.sc` holds everything. Choose `.vdb` only when every piece is a VDB.
```python
# solver: pyrosolver
cache = geo.createNode("filecache", "pyro_cache")
cache.setInput(0, solver)
cache.parm("trange").set("normal")
cache.parm("cachesim").set(1)
for name, value in (("f1", 1), ("f2", 48), ("f3", 1)):
    cache.parm(name).deleteAllKeyframes()
    cache.parm(name).set(value)
cache.parm("execute").pressButton()
```

## Make cache files smaller
Put a `pyropostprocess` between the solver and the File Cache. `conv_vdb` converts to VDB, `conv_usefp16` halves the size of the numbers.
With `conv_vdb` on, `conv_docull` drops `vel` where there is no smoke. For flame without smoke turn on `doflamedensity`, or a renderer may skip it.

## Set the look of smoke and fire
Put a Pyro Bake Volume after the cache. It sets the viewport look and assigns a pyro material.
Its fire is off at first and reads `temperature`; point it at `flame` to follow the flames.
```python
# cache: filecache
look = geo.createNode("pyrobakevolume", "pyro_look")
look.setInput(0, cache)
look.parm("enablefire").set(1)
look.parm("firek_volumename").set("flame")
look.parm("firecolor_volumename").set("flame")
```

## Render in Solaris with Karma
A SOP Import brings the volumes to the stage. Import the cached result, so rendering doesn't run the simulation.
Karma XPU draws volumes only with three shaders; the one for pyro is XPU Pyro Preview (`kma_pyropreview`).
A higher Volume Step Rate samples the smoke more finely and can take much longer.
```python
stage = hou.node("/stage")
smoke = stage.createNode("sopimport", "smoke")
smoke.parm("soppath").set("/obj/pyro_table/pyro_look")
settings = stage.createNode("karmarendersettings", "settings")
settings.setInput(0, smoke)
settings.parm("volumesteprate").set(0.25)
```
