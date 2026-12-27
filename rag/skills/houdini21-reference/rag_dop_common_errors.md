# Simulation Problems and What to Check

## Pieces fall through the ground
RBD Bullet Solver SOP has no ground by default: set `useground` to 1. In DOPs put the ground on merge input 1 (index 0) and the solver output on input 2, with affector `ordered` or `mutual`.
```python
# sim: rbdbulletsolver
sim.parm("useground").set(1)
```

## Fast pieces pass through walls
Raise Bullet substeps on the SOP solver (`substeps`, default 10); more of them improve collision detection for fast objects. In DOPs use `substeps` on the Rigid Body Solver.
```python
# sim: rbdbulletsolver
sim.parm("substeps").set(20)
```

## Nothing moves
Check the `active` point attribute (0 means it does not react), and glue `strength` of -1, which never breaks. Check that the objects reach the solver: its input 1 in DOPs, geometry input 1 in SOPs.
```python
# solve: rigidbodysolver
print(solve.inputs())
```

## Collision shape looks wrong
The default shape is `convexhull`, a convex wrap that does not follow hollows. `concave` can, but is not fully supported by the Bullet Solver. Show the shape to check it. Object-level scale is not supported by Bullet.
```python
# sim: rbdbulletsolver
sim.parm("showgeorep").set(1)
```

## Read the node's own errors
Ask each node after a cook instead of guessing.
```python
dop = hou.node("/obj/crate_sim")
for n in [dop] + list(dop.allSubChildren()):
    if n.errors() or n.warnings():
        print(n.path(), n.errors(), n.warnings())
```

## Old result after an edit
Reset the simulation: `resimulate` on an object-level DOP network, `resetsim` on the RBD Bullet Solver SOP. A File Cache with Load from Disk on keeps showing its files.
```python
# sim: rbdbulletsolver
sim.parm("resetsim").pressButton()
```

## Simulation does not advance
Simulation updates may be off. Check and turn them on.
```python
if not hou.simulationEnabled():
    hou.setSimulationEnabled(True)
```
