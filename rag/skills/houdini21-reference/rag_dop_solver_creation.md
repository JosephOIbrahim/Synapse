# Creating Simulation Solvers

## Pick the SOP solver first
Today's route, all SOP nodes: rigid bodies `rbdbulletsolver`, smoke and fire `pyrosolver`, liquids `flipsolver`, cloth and soft bodies `vellumsolver`, snow, sand and mud `mpmsolver`. Create them in a geometry network.
```python
g = hou.node("/obj").createNode("geo", "sim")
solver = g.createNode("vellumsolver")
```
Each type has its own input streams; see its page.

## Rigid body solver in DOPs
`rigidbodysolver` (RBD and Bullet engines): input 1 objects, 2 pre-solve, 3 post-solve (Python 0, 1, 2). `bulletrbdsolver` is the Bullet Solver data node; its input 1 also takes objects.
```python
dop = hou.node("/obj").createNode("dopnet", "rigid")
obj = dop.createNode("rbdpackedobject", "pieces")
solve = dop.createNode("rigidbodysolver")
solve.setInput(0, obj)
solve.parm("substeps").set(10)  # default
solve.setDisplayFlag(True)
```

## FLIP solver in DOPs
`flipobject` into `flipsolver::2.0` input 1 (index 0); gravity takes the solver output. Particle spacing is `particlesep` on the object (default 0.1). Set `soppath` on the object to your source geometry.
```python
dop = hou.node("/obj").createNode("dopnet", "liquid")
obj = dop.createNode("flipobject", "water")
obj.parm("particlesep").set(0.1)
solve = dop.createNode("flipsolver::2.0")
solve.setInput(0, obj)
grav = dop.createNode("gravity")
grav.setInput(0, solve)
grav.setDisplayFlag(True)
```

## Smoke and fire in DOPs
`pyrosolver::2.0` needs a smoke object on input 1; sourcing goes on input 5 (Python index 4). The older `smokeobject` is marked deprecated in this build, so build new smoke and fire with the Pyro Solver SOP.

## Substeps: where each one is
Rigid Body Solver `substeps` (default 10). RBD Bullet Solver SOP: `substeps` are Bullet substeps, `substep` global. DOP network: `substep`. Raise them when fast pieces pass through things, then compare.
