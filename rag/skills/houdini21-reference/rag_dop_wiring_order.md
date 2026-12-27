# DOP Node Wiring

## Objects go into the solver, forces come after
A DOP force or solver modifies the object stream wired into input 1 (Python index 0). So wire object, then solver, then forces; a force is not a second branch on a merge. A merge takes all object streams or all data streams.
```python
dop = hou.node("/obj").createNode("dopnet", "wiring")
obj = dop.createNode("rbdpackedobject", "pieces")
solve = dop.createNode("rigidbodysolver")
solve.setInput(0, obj)
grav = dop.createNode("gravity")
grav.setInput(0, solve)
grav.setDisplayFlag(True)
```

## Collide with a ground or static object: merge order
On a DOP Merge, with `affectortype` `ordered` (Left Affects Right, the default), lower inputs affect higher ones. Put the ground on input 1 (index 0) and the simulated objects on input 2 (index 1). `mutual` makes every input affect the others.
```python
# dop: dopnet, solve: rigidbodysolver, grav: gravity
ground = dop.createNode("groundplane")
mrg = dop.createNode("merge")
mrg.setInput(0, ground)
mrg.setInput(1, solve)
grav.setInput(0, mrg)
```

## Rigid Body Solver inputs
From 1: Objects (index 0), Pre-Solve (index 1), Post-Solve (index 2). It covers both the RBD and Bullet engines. Pre-Solve and Post-Solve take microsolvers that run before or after the main step, such as a SOP Solver.

## Smoke and fire solver inputs
`pyrosolver::2.0`, from 1: Object (index 0), Pre-solve (1), Velocity Update (2), Advection (3), Sourcing post-solve (4). Source volumes usually come from a Volume Source into input 5. Today's usual route is the Pyro Solver SOP.

## FLIP and Vellum solver inputs
FLIP Solver, from 1: fluid object (index 0), Particle Velocity (1), Volume Velocity (2), Sourcing post-solve (3).
Vellum Solver DOP, from 1: Objects to Solve (index 0), Particle Forces (1), Post-Solve (2).

## Gravity, wind and other forces
Input 1 (index 0) is the objects the force changes; `group` limits it to matching names. Left unconnected, the node makes data for an Apply Data node or another data node.
```python
# dop: dopnet, grav: gravity
wind = dop.createNode("windforce")
wind.setInput(0, grav)
wind.parmTuple("vel").set((3.0, 0.0, 0.0))
wind.setDisplayFlag(True)
```
