# MPM Solver (Material Point Method), Houdini 22

## MPM chain: source, container, collider, solver
MPM is built from SOP nodes. `mpmsource` turns geometry into material points, `mpmcontainer` sets
resolution, start frame and domain, `mpmcollider` makes obstacles, `mpmsolver` simulates.

Solver inputs, counting from 1 (Python index):

| Input | Index | Takes |
|---|---|---|
| 1 | 0 | MPM sources (merge several with a Merge SOP) |
| 2 | 1 | MPM colliders (merge several) |
| 3 | 2 | MPM container |

Source and collider: input 1 (index 0) is geometry, input 2 (index 1) is the container.

## Sand pile on a slab
These are the values SYNAPSE's small sand recipe sets. They are a small starting point.

```python
import hou

geo = hou.node("/obj").createNode("geo", "sand_pile")

container = geo.createNode("mpmcontainer", "sand_container")
container.parm("particlesep").set(0.04)
container.parm("gridscale").set(2.0)
container.parmTuple("size").set((3.0, 3.0, 3.0))
container.parmTuple("center").set((0.0, 1.5, 0.0))

block = geo.createNode("box", "sand_block")
block.parmTuple("size").set((0.4, 0.4, 0.4))
block.parmTuple("t").set((0.0, 0.5, 0.0))

source = geo.createNode("mpmsource", "sand_source")
source.setInput(0, block)
source.setInput(1, container)
source.parm("emissiontype").set("once")
source.parm("geotype").set("0")          # Volume
source.parm("materialtype").set("sandy")
source.parm("density").set(1600.0)
source.parm("sandfrictionangle").set(30.0)

slab = geo.createNode("box", "slab")
slab.parmTuple("size").set((2.4, 0.2, 2.4))
slab.parmTuple("t").set((0.0, -0.1, 0.0))

collider = geo.createNode("mpmcollider", "slab_collider")
collider.setInput(0, slab)
collider.setInput(1, container)
collider.parm("type").set("0")           # Static
collider.parm("response").set("bounce")
collider.parm("voxelsizeoverride").set(1)
collider.parm("voxelsize").set(0.04)
collider.parm("friction").set(1.0)

solver = geo.createNode("mpmsolver", "sand_solver")
solver.setInput(0, source)
solver.setInput(1, collider)
solver.setInput(2, container)
solver.parmTuple("substeprange").set((1, 200))
solver.parm("groundactive").set(0)       # the slab holds the sand

out = geo.createNode("null", "OUT_sand")
out.setInput(0, solver)
out.setDisplayFlag(True)
out.setRenderFlag(True)
geo.layoutChildren()
```

## Soft jello drop on the ground plane
No collider node: the solver's own ground plane (on by default) catches the block. Values are
SYNAPSE's small jello recipe.

```python
import hou

geo = hou.node("/obj").createNode("geo", "jello_drop")

container = geo.createNode("mpmcontainer", "jello_container")
container.parm("particlesep").set(0.03)
container.parmTuple("size").set((2.0, 2.0, 2.0))
container.parmTuple("center").set((0.0, 1.0, 0.0))

block = geo.createNode("box", "jello_block")
block.parmTuple("size").set((0.3, 0.3, 0.3))
block.parmTuple("t").set((0.0, 0.8, 0.0))

source = geo.createNode("mpmsource", "jello_source")
source.setInput(0, block)
source.setInput(1, container)
source.parm("emissiontype").set("once")
source.parm("geotype").set("0")          # Volume
source.parm("materialtype").set("elastic")
source.parm("density").set(1000.0)
source.parm("e").set(2.0)
source.parm("eexp").set("4")             # stiffness = 2 x 10,000

solver = geo.createNode("mpmsolver", "jello_solver")
solver.setInput(0, source)
solver.setInput(2, container)
solver.parmTuple("substeprange").set((1, 200))
solver.parm("groundactive").set(1)
solver.parmTuple("groundpos").set((0.0, 0.0, 0.0))
geo.layoutChildren()
```

## Material behavior: sand, snow, water, jello, honey
`materialtype` (label Behavior) picks how points act: `elastic` (jello, rubber), `chunky` (snow,
soil, concrete: keeps deformation past a threshold), `liquid` (water), `viscous` (honey-like),
`sandy` (dry or wet sand). The `materialpreset` menu's tokens are not known; set `materialtype`.

Node: `mpmsource`

| Parameter | Meaning (default) |
|---|---|
| `materialtype` | Behavior (`chunky`) |
| `density` | Density (400) |
| `e` | Stiffness; higher means smaller timesteps and a slower sim (1.4) |
| `eexp` | Power of ten that multiplies `e`, token is the exponent (`5`) |
| `k` | Incompressibility: resistance to losing volume (1.0) |
| `compressionhardening` | Stiffens material as it is compressed for good (10) |
| `sandfrictionangle` | Sand: low flows, high stacks (30) |
| `sandcohesion` | Sand cohesion (0) |
| `viscosity` | Viscosity (0.501) |

## Filled or hollow, once or continuous
`geotype` `0` fills the volume of the shape; `1` puts points only on its surface.
`emissiontype` `once` emits on the first substep; `continuous` emits while the activation
attribute is 1. Turning on `overlappingemissionexpansion` lets new points emit over old ones and
push them apart by `expansion`; high values can need more minimum substeps.

## Detail and point count
`particlesep` on `mpmcontainer` (default 0.025) sets the resolution of the whole sim; sources and
colliders use it unless they override it. Smaller means more points and a slower cook.
`gridscale` (default 2) times `particlesep` is the background voxel size.

## Domain walls
Each wall of `mpmcontainer` can be `opened` (default), `closed` or `kill`. Set
`allboundsoverride` on and use `allbounds` for all of them. With every wall opened, `size` has
no effect on the sim.

## Colliders: static, moving, deforming
`type` on `mpmcollider`: `0` Static (cheapest), `1` Animated (Rigid), `2` Animated (Deforming).
Use `2` only for geometry that changes shape; it costs more.

Node: `mpmcollider`

| Parameter | Meaning (default) |
|---|---|
| `type` | Collider type (`0`) |
| `response` | `bounce` or `kill` (delete points) |
| `friction` | Friction against the material (1.0) |
| `sticky` | Lets material stay attached when friction is high enough (0) |
| `createfrictiongrid` | Read friction from a point attribute, so it varies over the surface |
| `createstickygrid` | The same for stickiness |
| `expandtovol` | Expand to Cover Velocity, for moving colliders (on) |

## Unstable or slow solve
Node: `mpmsolver`

| Parameter | Meaning (default) |
|---|---|
| `substeprange` | Substeps min and max per frame (1, 10000); raise the min if unstable |
| `materialcondition` | Timestep multiplier from stiffness; raising it relaxes the limit (0.9) |
| `cflcondition` | Fraction of a voxel a point may travel per timestep (1.0) |
| `staticmaterials` | Assume Unchanging Material Properties (on); turn off if materials change mid-sim |
| `globalsubsteps` | DOP substeps per frame, with `doglobalsubsteps` on; more can smooth continuous emission |
| `particlelevelcollisions` | Second, costlier collision pass, for thin colliders |
| `gravity` | Three values (0, -9.81, 0) |
