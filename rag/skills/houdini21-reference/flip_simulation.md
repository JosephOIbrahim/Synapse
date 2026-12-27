# FLIP Fluid Simulation

## Water setup: the SOP node chain
Inside a Geometry node: FLIP Container -> FLIP Boundary (source) -> FLIP Collide (colliders) -> FLIP Solver -> Particle Fluid Surface.
Container, Boundary, Collide and Solver pass three streams. Wire them straight across: output 1 to input 1 (particles), 2 to 2 (container), 3 to 3 (collisions). In Python `b.setInput(i, a, i)` for i = 0, 1, 2.
FLIP Boundary and FLIP Collide take their own geometry in input 4 (Python index 3).

## Build a FLIP sim in Python
A sphere emits water into a container with a box collider.

```python
import hou

geo = hou.node("/obj").createNode("geo", "water")

tank = geo.createNode("flipcontainer", "container")
tank.parm("particlesep").set(0.05)
tank.parmTuple("size").set((4.0, 3.0, 4.0))
tank.parmTuple("t").set((0.0, 1.5, 0.0))

ball = geo.createNode("sphere", "emit_shape")
ball.parm("type").set("poly")
ball.parmTuple("rad").set((0.3, 0.3, 0.3))
ball.parmTuple("t").set((0.0, 2.2, 0.0))

src = geo.createNode("flipboundary", "source")
for i in range(3):
    src.setInput(i, tank, i)
src.setInput(3, ball)                          # input 4: the source shape
src.parm("type").set("source")
src.parm("boundarytype").set("vel")
src.parmTuple("velocity").set((0.0, -1.0, 0.0))

crate = geo.createNode("box", "crate")
crate.parmTuple("size").set((1.0, 0.6, 1.0))
crate.parmTuple("t").set((0.0, 0.6, 0.0))

col = geo.createNode("flipcollide", "colliders")
for i in range(3):
    col.setInput(i, src, i)
col.setInput(3, crate)                         # input 4: the collider

sim = geo.createNode("flipsolver", "solver")
for i in range(3):
    sim.setInput(i, col, i)
sim.parm("overrideres").set(1)
sim.parm("particlesep").set(0.05)              # same value as the container

mesh = geo.createNode("particlefluidsurface", "surface")
mesh.setInput(0, sim, 0)                       # input 1: particles
mesh.parm("particlesep").set(0.05)

mesh.setDisplayFlag(True)
mesh.setRenderFlag(True)
geo.layoutChildren()
```

## Resolution: particle separation
Particle Separation on FLIP Container sets the detail: smaller means more particles, more detail and a slower sim (default 0.1). It also sets the voxel and collision resolution. SideFX says to give the FLIP Solver the same value, and Particle Fluid Surface should match the sim too.

Node: `flipcontainer`
- `particlesep`: particle separation
- `gridscale`: grid scale (default 2)
- `size`, `t`: domain size and center. A shape wired into the container's input defines the domain instead.
- `gravity`, `gravitydir`: gravity strength and direction

## Start with water already in the tank (waterline)
On the FLIP Solver, turn on Enable Waterline (`dowaterline`) and set the height with `waterline`. The waterline must lie inside the container. Wiring is just container outputs 1-3 to solver inputs 1-3. `water_velocity` (Additional Velocity) makes the water move. Turn the waterline off when something is wired into the solver's input 4.

## Sources and drains: FLIP Boundary
FLIP Boundary is the SOP source. `type` is `source` (emit particles) or `sink` (delete them). `boundarytype` is `none`, `vel` or `pressure`. `velocity` adds a direction, `normalvel` emits along the normals, `computevel` includes the shape's own motion. Hydrostatic Pressure (`hydro_pressure`, `hydro_offset` = water level) can fill a container up to a level. Merge several shapes before input 4.

## Colliders: FLIP Collide
Wire the object into input 4. Volume Collide (`dovolume`) is for solid objects and volumes, Surface Collide (`dosurface`) for flat or open geometry. Compute Velocity (`computevel`, on by default) reads motion from moving or deforming colliders; `velscale` above 1 gives stronger splashes. On the solver, `collision` is `none`, `particle` or `movetoiso` (Move Outside Collision, used by SideFX for volume-only colliders). `useground` set to `ground` adds a ground plane.

## Thick fluid and surface tension
These are on the FLIP Container, not the solver. Turn on the toggle first.

Node: `flipcontainer`
- `viscosity`: Enable Viscosity toggle
- `default_viscosity`: the viscosity amount
- `dovaryingviscosity`: viscosity per particle
- `dosurfacetension`: Enable Surface Tension toggle
- `surfacetension`: the surface tension amount

If a thick fluid goes unstable or explodes, SideFX suggests turning off Solve Viscosity with Adaptivity (`useadaptiveviscosity` on the solver) or raising Global Substeps (`substep`).

## Solver settings
Node: `flipsolver`
- `startframe`: start frame
- `substep`: global substeps
- `minimumsubsteps`, `substeps`: min and max substeps
- `veltransfer`: `apic` (default) or `flip`
- `donarrowband`: keep particles only near the surface (on by default), less memory
- `doreseeding`: reseeding, which stays on while narrow band is on

## Mesh the water: Particle Fluid Surface
Input 1 takes the particles (solver output 1). Input 2 takes collision geometry to cut away when Subtract Collision Volumes (`docollisions`) is on. Input 3 takes mask volumes.

Node: `particlefluidsurface`
- `particlesep`: match the sim
- `voxelsize`: voxel scale, times particle separation (default 0.75)
- `influenceradius`: influence scale (default 3)
- `surfacedistance`: droplet scale (default 1), keep it below the influence scale
- `dosmooth`, `smoothiterations`: smoothing
- `dodilate`, `dilateoffset`: grow the surface
- `doerode`, `erodeoffset`: shrink the surface
- `transferattribs`: attributes copied to the mesh
- `conversion`: output type, for example `poly` or `vdb`

## Whitewater: spray, foam, bubbles
Chain: Whitewater Source -> Whitewater Solver -> Whitewater Post-Process -> File Cache.
Source inputs: 1 liquid sim with `surface` and `vel` fields, 2 container, 3 collisions (FLIP Solver outputs 1, 2, 3). Solver and Post-Process take outputs 1, 2, 3 of the node before, straight across.

```python
import hou

geo = hou.node("/obj/water")
sim = geo.node("solver")

source = geo.createNode("whitewatersource", "ww_source")
for i in range(3):
    source.setInput(i, sim, i)

ww = geo.createNode("whitewatersolver", "ww_sim")
for i in range(3):
    ww.setInput(i, source, i)
ww.parm("lifespan").set(5.0)          # average life in seconds (default 5)
```

The source emits from curvature, acceleration and vorticity by default (`enablecurvature`, `enableacceleration`, `enablevorticity`, with ranges `curvaturerange`, `accelerationrange`, `vorticityrange`). `speedrange` limits it by speed. On the solver, `emissionamount` scales the amount, `goaldepth` sets where foam sits, and `foamagingrate`, `sprayagingrate`, `bubblesagingrate` change how long each lasts.

## Cache the sim to disk
File Cache holds one stream. Cache solver output 1 (particles); add one File Cache each for container and collisions if a later node needs them. Fluid Compress before the cache makes it smaller: wire its input 1 to solver output 1 and give it the same particle separation. A new File Cache keeps $FSTART/$FEND until the keyframes are deleted.

```python
import hou

geo = hou.node("/obj/water")

cache = geo.createNode("filecache", "cache_particles")
cache.setInput(0, geo.node("solver"), 0)
cache.parm("filemethod").set("explicit")
cache.parm("file").set("$HIP/geo/water.$F4.bgeo.sc")
cache.parmTuple("f").deleteAllKeyframes()
cache.parmTuple("f").set((1, 120, 1))
geo.node("surface").setInput(0, cache)
```

Press Save to Disk on the File Cache to write the frames; that turns Load from Disk (`loadfromdisk`) on.

## Bring the water into Solaris

```python
import hou

stage = hou.node("/stage")
water = stage.createNode("sopimport", "water_import")
water.parm("soppath").set("/obj/water/surface")
water.parm("primpath").set("/fx/water")
```
