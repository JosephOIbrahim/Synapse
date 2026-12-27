# Reading DOP Simulation Data in Python

## List the simulated objects
Get the simulation from the DOP network node (`simulation()` raises an error on other nodes). Data reflects the current simulation time, so set the frame first.
```python
dop = hou.node("/obj/crate_sim")
hou.setFrame(50)
for obj in dop.simulation().objects():
    print(obj.name(), list(obj.subData().keys()))
```

## Get an object's geometry
`geometry()` returns read-only SIM geometry, or None. `freeze()` on it gives a copy that does not change when things recook.
```python
# dop: dopnet
for obj in dop.simulation().objects():
    geo = obj.geometry()
    if geo:
        keep = geo.freeze()
        print(obj.name(), len(keep.points()), keep.boundingBox())
```

## Read records (the values on a data)
Ask each data which record types it has, then read the fields.
```python
# dop: dopnet
for obj in dop.simulation().objects():
    for kind in obj.recordTypes():
        rec = obj.record(kind)
        if rec:
            for f in rec.fieldNames():
                print(kind, f, rec.field(f))
```

## Walk the whole data tree
`subData()` maps names to child data; `findSubData("a/b")` follows a slash path.
```python
def dump(data, name, depth=0):
    print("  " * depth + name, data.dataType())
    for child, sub in data.subData().items():
        dump(sub, child, depth + 1)

# dop: dopnet
for obj in hou.node("/obj/crate_sim").simulation().objects():
    dump(obj, obj.name())
```

## Points that stand for objects
DOP Import with import style `points` makes one point per object with position, orientation and velocity, without HOM loops.
```python
g = hou.node("/obj").createNode("geo", "readback")
imp = g.createNode("dopimport")
imp.parm("doppath").set("/obj/crate_sim")
imp.parm("importstyle").set("points")
```
