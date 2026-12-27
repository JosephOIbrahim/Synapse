# Vellum Simulation

Cloth, hair and wire, grains, soft body and balloons in Houdini 22.0.508, built from SOP nodes.

## Which wire goes where (Vellum Solver inputs)
`vellumsolver` input 1 is geometry (Python 0), input 2 is constraints (Python 1), input 3 is collision
geometry (Python 2). `vellumconstraints` output 1 is geometry (Python 0) and output 2 is constraints
(Python 1). Wire them straight across: 1 to 1, 2 to 2. The collider goes to input 3.
There is no `vellumcollider`, `vellumhair` or `vellumcloth` node type: use `vellumconstraints` and set
its `constrainttype`.

## Cloth: make a flag or sheet simulate
From Python a `vellumconstraints` node starts as `distance`, with Mass and Thickness left unchanged,
so `density` and `thickness` do nothing until `domass` and `dothickness` are set. Set them yourself.

```python
import hou

geo = hou.node("/obj").createNode("geo", "flag_sim")
sheet = geo.createNode("grid", "sheet")
sheet.parm("orient").set("zx")
sheet.parmTuple("size").set((2.0, 2.0))
sheet.parm("rows").set(50)
sheet.parm("cols").set(50)
sheet.parmTuple("t").set((0.0, 1.8, 0.0))

cloth = geo.createNode("vellumconstraints", "cloth_constraints")
cloth.setInput(0, sheet)
cloth.parm("constrainttype").set("cloth")
cloth.parm("domass").set("calcvarying")
cloth.parm("density").set(0.1)
cloth.parm("dothickness").set("calcuniform")

solver = geo.createNode("vellumsolver", "cloth_solver")
solver.setInput(0, cloth, 0)   # input 1: geometry
solver.setInput(1, cloth, 1)   # input 2: constraints
solver.parm("useground").set(1)
solver.setDisplayFlag(True)
solver.setRenderFlag(True)
geo.layoutChildren()
```

## Stiffness: how stiff the fabric is
Each stiffness is a number times a power of ten chosen in a second menu. Set the menu with a string
token: `bendstiffness` 1 with `bendstiffnessexp` "-4" means 1 x 10^-4. Change by factors of ten.
A softer fabric such as silk wants lower bend stiffness and a finer mesh; a finer mesh needs more
bend stiffness to curve the same way.

Node: `vellumconstraints`
| Parameter | What it does | Default |
|---|---|---|
| `stretchstiffness` | resists stretching | 1 |
| `stretchstiffnessexp` | its power of ten | "10" |
| `stretchdampingratio` | calms jitter, keep below 1 | 0.001 |
| `bendstiffness` | resists folding | 1 |
| `bendstiffnessexp` | its power of ten | "0", so set e.g. "-4" for 10^-4 |
| `benddampingratio` | calms jitter | 0.01 |
| `docompress` | turns on separate compression settings | off |
| `compressstiffness` | resists squashing | 1 |
| `stretchrestscale` | rest length scale, below 1 pulls points together | 1 |

## Thickness and weight
`dothickness` "calcuniform" sizes thickness from edge length (scale `thicknessscale`, default 0.25);
"on" uses the `thickness` value. It is stored as `pscale`, a point radius. Keep it smaller than the
edge length, or the cloth collides with itself and crawls to a stop.
`domass` "calcvarying" computes mass from `density`; "on" uses `mass`.

## Pinning: hold corners or an edge
Make a point group first, then name it in `pingroup` on the constraints node. `pintype` "hard" is
permanent (mass set to zero), "stopped" sets a `stopped` flag that can be released later, "soft" is a
springy pin. `matchanimation` makes pins follow an animated input during the solve.
With strong bend stiffness, hard pins can be unstable: try soft pins.

```python
import hou

geo = hou.node("/obj/flag_sim")
cloth = geo.node("cloth_constraints")
pins = geo.createNode("attribwrangle", "pin_left_edge")
pins.setInput(0, geo.node("sheet"))
pins.parm("snippet").set('if (@P.x < -0.99) setpointgroup(0, "pins", @ptnum, 1);')
cloth.setInput(0, pins)
cloth.parm("pingroup").set("pins")  # cloth: vellumconstraints
cloth.parm("pintype").set("hard")   # cloth: vellumconstraints
```

## Collision: land the cloth on an object
Wire polygon collision geometry into solver input 3: in Python `solver.setInput(2, ball)`. It may
animate, but its point and face count should stay the same from frame to frame. Collider points
without `pscale` use the solver's `thickness` (default 0.01). Start the cloth clear of the collider
and of itself. For a sphere SOP, set `type` to "polymesh". The `minimal` solver mode needs the
collider prepared with a VDB Collider SOP first.

## Solver quality: substeps, iterations, wind
Stretchy cloth: raise `niter` first (cheaper), then `substeps`. Fast motion needs substeps.
A starting guess for `niter` is the number of edges between the farthest points of the mesh.

Node: `vellumsolver`
| Parameter | What it does | Default |
|---|---|---|
| `substeps` | slices per frame; try 2 or 5 if stretchy | 1 |
| `niter` | constraint iterations | 100 |
| `smoothiter` | spreads leftover error | 10 |
| `doselfcollisions` | cloth hits itself (needs `enablecollisions`) | on |
| `useground` | ground plane, placed by `groundpos` | off |
| `gravity` | three values | 0, -9.80665, 0 |
| `wind` | wind direction; acts as drag, so zero is still air | 0, 0, 0 |
| `windspeed` | scales the wind | 1 |
| `winddrag` | how strongly points are dragged | 0.1 |
| `veldamping` | velocity damping | 0 |
| `startframe` | first simulated frame | 1 |

## Draping: settle a garment before the shot
`vellumdrape` pre-rolls fabric over a character, including stitching flat pieces. It has three inputs
and three outputs; keep geometry, constraints and collision in the same order as on the solver.
`dofreeze` outputs one frame, `freezeframe`, an absolute frame after the start frame. A saved drape
holds both geometry and constraints, and you need both. On the solver, `zerodynamics` (Clear
Dynamics) starts a new sim clean from the drape.

## Soft body: a squashy solid
Make tetrahedra with `tetconform` (tet size: `maxtetscale`); there is no `solidconform` type. Then
chain two constraints: `distance` for shape, `tetvolume` for volume. `tetvolume` alone does not
resist stretch or shear.

```python
import hou

geo = hou.node("/obj").createNode("geo", "softbody_sim")
box = geo.createNode("box", "crate")
box.parmTuple("t").set((0.0, 1.0, 0.0))
tets = geo.createNode("tetconform", "tets")
tets.setInput(0, box)
edges = geo.createNode("vellumconstraints", "edge_constraints")
edges.setInput(0, tets)
edges.parm("constrainttype").set("distance")
edges.parm("domass").set("calcvarying")
edges.parm("dothickness").set("calcuniform")
volume = geo.createNode("vellumconstraints", "volume_constraints")
volume.setInput(0, edges, 0)   # geometry
volume.setInput(1, edges, 1)   # constraints so far
volume.parm("constrainttype").set("tetvolume")
solver = geo.createNode("vellumsolver", "soft_solver")
solver.setInput(0, volume, 0)
solver.setInput(1, volume, 1)
solver.parm("useground").set(1)
solver.setDisplayFlag(True)
```

## Balloon: inflatable with volume
Chain a `cloth` constraints node into a second one set to `pressure`, straight across as in the soft
body. Pressure keeps the starting volume, so squashing one side bulges another. Each piece gets its
own volume, chosen by `piecemode`.

## Hair and wire: simulate curves
Feed polyline curves to `vellumconstraints`. `constrainttype` "hair" holds length, bend and twist;
"string" is lighter and lets segments spin. Pin roots with `pingroup`; `pinrotation` controls whether
the root direction is held. Curve thickness is `pscale`.

## Grains: sand and pebbles
Use `vellumconstraints_grain` in place of `vellumconstraints`, then the same straight-across wiring
into the solver. `createpoints` fills a closed volume with points. `grainsize` is the particle
diameter. Set the solver's `substeps` to at least 5.

## Sticky or clumping grains
`dofriction` with `friction` on the grain node multiplies the solver's friction. `doattractionweight`
with `attractionweight` multiplies the solver's `attractionweight`, which defaults to 0, so raise
it on the solver too.

## Cache the sim with Vellum I/O
Use `vellumio::2.0` after the solver, all three outputs straight across (the third passes through,
uncached). `storage` "packed" (default) saves geometry and constraints as one sequence and allows a
restart; "geometry" leaves output 2 empty. Saving turns on `loadfromdisk`; turn it off to re-sim.
Delete any keyframes on the frame range `f` before setting your own.

```python
import hou

geo = hou.node("/obj/flag_sim")
solver = geo.node("cloth_solver")
cache = geo.createNode("vellumio::2.0", "cloth_cache")  # streams: geo, constraints, collision
for i in range(3):
    cache.setInput(i, solver, i)
cache.parm("trange").set("normal")
for p in cache.parmTuple("f"):
    p.deleteAllKeyframes()
cache.parmTuple("f").set((1, 120, 1))
cache.setDisplayFlag(True)
cache.setRenderFlag(True)
# to write the files: cache.parm("execute").pressButton()
```

## Get the sim into Solaris and Karma
In `/stage`, create a SOP Import LOP (`sopimport`) and point `soppath` at the cache or a clean-up node
after it. By default it writes time samples when the SOP is time dependent.

```python
import hou

stage = hou.node("/stage")
imp = stage.createNode("sopimport", "flag_import")
imp.parm("soppath").set("/obj/flag_sim/cloth_cache")
imp.parm("pathprefix").set("/World/flag")
```

## Render thickness and smoothing
`vellumpostprocess` cleans the result: `doweld` fuses welded points, `subdivide` ("catmull" for quads,
"loop" for triangles) smooths, `doextrude` thickens cloth and turns wires into tubes (`wire_div`
sides). Import that node into Solaris instead of the raw sim.

## Sim explodes or jitters
Check for self-intersection on the first frame and thickness larger than an edge. Jitter from stiff
constraints: raise the damping ratio (below 1). With hard pins and stiff bend, use soft pins and more
`smoothiter`.

## Cloth passes through things
Raise `substeps` for fast motion. Check `thickness`, that the collider's topology is constant, and
that nothing starts intersecting.

## Cloth stretches like rubber
Raise `niter`, then `substeps`, and check mass and density. To see where, set the solver's `vis_mode`
to "stretchdistance" or "stretchratio".
