# DOP Rigid Body Setup

## Prefer the SOP solver
For new rigid body work use RBD Material Fracture, RBD Constraint Properties and RBD Bullet Solver in SOPs. Build the DOP form only when the network has to be in DOPs.

## Pieces the DOP network can read
RBD Packed Object makes one object per packed primitive (one point with a transform). A `name` attribute tells pieces apart and lets constraints find them. Assemble does not pack until `pack_geo` is on.
```python
geo = hou.node("/obj").createNode("geo", "crate_src")
box = geo.createNode("box")
box.parmTuple("t").set((0, 3, 0))
frac = geo.createNode("rbdmaterialfracture")
frac.setInput(0, box)
pack = geo.createNode("assemble", "OUT")
pack.setInput(0, frac)
pack.parm("pack_geo").set(1)
```

## Object, solver and ground in DOPs
Object into solver input 1; ground on merge input 1, solver on merge input 2 (indexes 0, 1); gravity after.
```python
# pack: assemble
dop = hou.node("/obj").createNode("dopnet", "crate_sim")
obj = dop.createNode("rbdpackedobject", "pieces")
obj.parm("soppath").set(pack.path())
solve = dop.createNode("rigidbodysolver")
solve.setInput(0, obj)
mrg = dop.createNode("merge")
mrg.setInput(0, dop.createNode("groundplane"))
mrg.setInput(1, solve)
grav = dop.createNode("gravity")
grav.setInput(0, mrg)
grav.setDisplayFlag(True)
```

## Collision shape, density, friction, bounce
On RBD Packed Object. `bullet_georep` defaults to `convexhull`; also `concave`, `box`, `capsule`, `cylinder`, `compound`, `sphere`, `plane`. Concave is not fully supported by the Bullet Solver. Catalogue defaults: density 1000, friction 1, bounce 0.5.
```python
# obj: rbdpackedobject
obj.parm("bullet_georep").set("box")
obj.parm("density").set(1000)
obj.parm("friction").set(1.0)
obj.parm("bounce").set(0.5)
```

## More substeps
`substeps` on the Rigid Body Solver (default 10). `substep` on the DOP network is a different, network-wide setting.
```python
# solve: rigidbodysolver
solve.parm("substeps").set(20)
```

## Wake pieces from SOP attributes
`active` (0 or 1) on the pieces says which ones react. To have the object re-read it from the SOP, turn on Overwrite Attributes from SOP; points are matched by `name`.
```python
# obj: rbdpackedobject
obj.parm("overwritefromsop").set(1)
obj.parm("overwriteattributes").set("active")
```

## Glue and other constraints
Constraint geometry is two-point lines whose end points carry `name`. The simplest route is the RBD Bullet Solver SOP, constraint geometry on its input 2 (Python index 1). In DOPs the Constraint Network node reads it through `soppath`; it has its own inputs, so check them on the node before wiring.

## Read the result back in SOPs
DOP Import: set the DOP network path and import style `fetch` (Fetch Geometry from DOP Network).
```python
# geo: geo, dop: dopnet
imp = geo.createNode("dopimport")
imp.parm("doppath").set(dop.path())
imp.parm("objpattern").set("*")
imp.parm("importstyle").set("fetch")
```
