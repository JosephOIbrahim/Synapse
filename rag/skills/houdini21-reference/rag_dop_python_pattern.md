# Building a DOP Simulation from Python

## Order of work
1. Check the source SOP exists and is packed. 2. Create the DOP network. 3. Object into solver, then forces. 4. Set the display flag on the last node. 5. Import into SOPs and cache. For rigid bodies the SOP RBD Bullet Solver needs none of this.

## Check the source first
Stop with a clear message when the path is wrong or pieces have no `name`.
```python
src = hou.node("/obj/crate_src/OUT")
if src is None:
    raise RuntimeError("no source SOP")
if not src.geometry().findPointAttrib("name"):
    raise RuntimeError("source has no name points: pack it first")
```

## Build the network
Object, solver, then gravity; each takes the previous node on input 1 (index 0).
```python
dop = hou.node("/obj").createNode("dopnet", "crate_sim")
obj = dop.createNode("rbdpackedobject", "pieces")
obj.parm("soppath").set("/obj/crate_src/OUT")
solve = dop.createNode("rigidbodysolver")
solve.setInput(0, obj)
grav = dop.createNode("gravity")
grav.setInput(0, solve)
grav.setDisplayFlag(True)
dop.layoutChildren()
```

## Add a ground
Ground on merge input 1, simulation on input 2 (indexes 0 and 1), gravity fed by the merge.
```python
# dop: dopnet, solve: rigidbodysolver, grav: gravity
ground = dop.createNode("groundplane")
mrg = dop.createNode("merge")
mrg.setInput(0, ground)
mrg.setInput(1, solve)
grav.setInput(0, mrg)
```

## Gravity and wind values
Gravity `force` defaults to (0, -9.80665, 0). Wind Force `vel` is the wind velocity; wire it after gravity.
```python
# grav: gravity
grav.parmTuple("force").set((0, -9.80665, 0))
wind = dop.createNode("windforce")
wind.setInput(0, grav)
wind.parmTuple("vel").set((3, 0, 0))
wind.setDisplayFlag(True)
```

## Import and cache
DOP Import fetches the geometry; File Cache writes it. Delete the range keyframes before setting frames.
```python
out = hou.node("/obj").createNode("geo", "crate_out")
imp = out.createNode("dopimport")
imp.parm("doppath").set(dop.path())
imp.parm("importstyle").set("fetch")
c = out.createNode("filecache")
c.setInput(0, imp)
c.parm("trange").set("normal")
c.parmTuple("f").deleteAllKeyframes()
c.parmTuple("f").set((1, 120, 1))
c.setDisplayFlag(True)
```
