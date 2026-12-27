# MPM Workflows After the Basic Setup, Houdini 22

## Basic chain first
`mpmsource` into `mpmsolver` input 1 (Python index 0), `mpmcollider` into input 2 (index 1),
`mpmcontainer` into input 3 (index 2). The container also goes into input 2 of the source and of the
collider. Snow, soil and concrete are `materialtype` `chunky`, sand is `sandy`, on `mpmsource`.
The steps below start from a finished sim.

## Break a solid model along MPM cracks
Simulate first, then cut the original model. Turn on `exportf` (Deformation Gradient, off by
default) on `mpmsolver`; keep `exportjp` on. Then two nodes:

| Node | Input 1 (index 0) | Input 2 (index 1) |
|---|---|---|
| `mpmpostfracture` | geometry to fracture | MPM particles (solver) |
| `mpmdeformpieces` | named pieces (from post-fracture) | MPM particles (solver) |

```python
import hou

geo = hou.node("/obj/crate_sim")
model = geo.node("crate_model")
solver = geo.node("mpm_solver")          # solver: mpmsolver
solver.parm("exportf").set(1)

fracture = geo.createNode("mpmpostfracture", "crate_fracture")
fracture.setInput(0, model)
fracture.setInput(1, solver)
fracture.parm("endframe").set(120)       # the sim's last frame

pieces = geo.createNode("mpmdeformpieces", "crate_pieces")
pieces.setInput(0, fracture)
pieces.setInput(1, solver)
pieces.parm("type").set("both")
geo.layoutChildren()
```

## Crack settings
Node: `mpmpostfracture`

| Parameter | Meaning (default) |
|---|---|
| `minjp` | Stretching needed for a point to count as breaking (0.5) |
| `alignfractures` | Line pieces up with the stretched points |
| `enablefillerpts` | Extra points that prevent long thin pieces |
| `cutteralgo` | `boolean` (detailed edges) or `voronoi` (safer on bad geometry) |
| `endframe` | Last frame of the sim (240) |

## Bending pieces, rigid pieces and gaps
`type` on `mpmdeformpieces`: `both` (deform and move each piece), `piece` (one transform per
piece), `point` (deform points). In `both`, `stretchtol` sets the blend: 0 acts like `piece`,
high acts like `point`. `enableclosegaps` closes cracks that open at the switch, useful for
metal; `gaptol` and `gapwidth` control it.

## Dust and debris from the breaking areas
`mpmdebrissource` makes emission points where material is breaking. Input 1 (index 0) is the MPM
particles; input 2 (index 1) is an MPM Surface of the sim, used as a collider.

Node: `mpmdebrissource`

| Parameter | Meaning (default) |
|---|---|
| `mindjp` | Minimum rate of stretching to emit (0.25) |
| `minspeed` | Minimum speed to emit (0.5) |
| `maxdist` | Distance from the surface, in particle separations (1.0) |
| `ratiotokeep` | Share of selected points kept (1.0) |
| `stretchnptsperpt` | Points per point, from stretching (5) |
| `speednptsperpt` | Points per point, from speed (5) |
| `spreadacrossvel` | Spread points along velocity to avoid stepping (on) |

## Mesh or volume from the particles
`mpmsurface` inputs, counting from 1: MPM particles (index 0), another MPM Surface's SDF and
velocity (index 1), rest source model (index 2), surface mask VDB to drop hidden polygons
(index 3). `outputtype` is `surface`, `density` or `polygonmesh`.

```python
import hou

geo = hou.node("/obj/crate_sim")
solver = geo.node("mpm_solver")          # solver: mpmsolver

sdf = geo.createNode("mpmsurface", "mpm_sdf")
sdf.setInput(0, solver)
sdf.parm("outputtype").set("surface")

mesh = geo.createNode("mpmsurface", "mpm_mesh")
mesh.setInput(0, solver)
mesh.setInput(1, sdf)
mesh.parm("outputtype").set("polygonmesh")
geo.layoutChildren()
```

## Smoother or rougher surface
`surfacingmethod` is `vdbfromparticles` (the sturdier choice) or `neuralpointsurfacing` (newer).
For the neural one, `model` is `balanced`, `smooth`, `liquid`, `granular` or `custom`.

Node: `mpmsurface`

| Parameter | Meaning |
|---|---|
| `enabledilate` | With `sdfdilate`: grow the surface |
| `enablesmooth` | With `iterations`: smooth it |
| `enableerode` | With `sdferode`: shrink it |
| `enablemaskedsmooth` | Smooth again but protect stretched or curved areas |
| `adaptivity` | Higher gives fewer polygons (default 0.005) |

## Droplets and surface tension
On `mpmsolver`, `stenable` turns surface tension on for liquid and viscous materials.
`stmethod` is `point` (more stable, slower) or `grid` (faster, less accurate). `surfacetension`
is the strength (default 0.1); `kernelwidth` applies to `point`. With `point`, a phase ID on
`mpmsource` (`enablephase`, `phase`) stops different liquids attracting each other.

## Deep snow or big beds that mostly sit still
Auto sleep skips points that are not moving. On `mpmsolver`: `enablesleep` on; `speedtol`
(default 0.05) is the speed that wakes a point; `delay` (default 0.5 s) is how long it must be
slow to sleep; `initstate` `0` starts asleep, `1` awake. A state set on the source wins.

## Mixed materials and sticking
Give each material its own `mpmsource` and merge them into solver input 1 (index 0). Turn
`staticmaterials` off if materials change during the sim. To make material cling to a collider,
raise `sticky` and `friction` on `mpmcollider`, or raise `projdist` (Detection Distance) on the
solver.

## Cache before surfacing
Put a File Cache after `mpmsolver` and build surfacing and debris from the cached points, so
changes downstream don't re-solve the sim.
