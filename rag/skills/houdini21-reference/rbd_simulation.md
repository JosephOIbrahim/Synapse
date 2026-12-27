# RBD (Rigid Body) Destruction

## Fracture, glue and simulate in SOPs
Streams go straight across: output 1 geometry, 2 constraints, 3 proxy into the same input (indexes 0, 1, 2).
```python
g = hou.node("/obj").createNode("geo", "crate_break")
box = g.createNode("box")
box.parmTuple("size").set((2, 2, 2))
box.parmTuple("t").set((0, 3, 0))
frac = g.createNode("rbdmaterialfracture")
frac.setInput(0, box)
glue = g.createNode("rbdconstraintproperties")
sim = g.createNode("rbdbulletsolver")
for i in range(3):
    glue.setInput(i, frac, i)
    sim.setInput(i, glue, i)
sim.parm("useground").set(1)  # ground
```

## Choose the material: concrete, glass, wood
`materialtype` tokens: `concrete`, `glass`, `wood`, `custom`, `metal`. The node also builds glue constraints (output 2). Inputs, from 1: geometry (index 0), constraint geometry (1), proxy geometry (2), extra points or cutters (3).
```python
# frac: rbdmaterialfracture
frac.parm("materialtype").set("wood")
```

## More or fewer concrete pieces
`concrete_scatterpts1` is Scatter Points for the first fracture level (default 5). `randomseed` changes the random result.
```python
# frac: rbdmaterialfracture
frac.parm("concrete_scatterpts1").set(20)
frac.parm("randomseed").set(3)
```

## Glue strength
On RBD Constraint Properties, glue holds two pieces until the force exceeds the strength; -1 never breaks (default 10000). Inputs, from 1: geometry, constraint geometry, proxy (indexes 0, 1, 2).
```python
# glue: rbdconstraintproperties
glue.parm("constrainttype").set("glue")  # glue, hard, soft
glue.parm("doglue_strength").set(1)
glue.parm("glue_strength").set(5000)
```

## Unbreakable base: edit strength per constraint
Constraint geometry is one two-point line per constraint, with a `strength` attribute. Wrangle the constraint stream (output 2, index 1) and feed the solver's input 2 (index 1).
```python
# g: geo
w = g.createNode("attribwrangle", "hold_base")
w.setInput(0, glue, 1)
w.parm("class").set("primitive")
w.parm("snippet").set("if (@P.y < 2.5) f@strength = -1;")
sim.setInput(1, w)
```

## Ground, substeps and gravity
RBD Bullet Solver: `useground` 0 none, 1 ground plane, 2 height field. `substeps` are Bullet substeps (default 10); more of them catch fast-moving pieces better. `substep` is Global Substeps. `gravity` is on by default.
```python
# sim: rbdbulletsolver
sim.parm("useground").set(1)
sim.parm("substeps").set(20)
sim.parm("startframe").set(1)
```

## Hold some pieces still (inactive)
RBD Configure writes the `active` point attribute; inactive pieces don't react. Its streams also go straight across. Put it between the constraint properties and the solver; a strength wrangle then reads its output 2.
```python
cfg = g.createNode("rbdconfigure")
for i in range(3):
    cfg.setInput(i, glue, i)
    sim.setInput(i, cfg, i)
cfg.parm("attributes").set(1)
cfg.parm("group1").set("@P.y<2.5")
cfg.parm("addactive1").set(1)
cfg.parm("active1").set(0)
```

## Collide with a wall or a moving object
Solver input 4 (Python index 3) takes packed collision geometry. Input 5 (index 4) is guide geometry. `collision_initialstate`: `static`, `animatedstatic` (moving), `deformingstatic`. Shape default is convex hull.
```python
# g: geo, sim: rbdbulletsolver
ball = g.createNode("sphere")
pack = g.createNode("pack")
pack.setInput(0, ball)
sim.setInput(3, pack)
sim.parm("collision_initialstate").set("animatedstatic")
```

## Constraints for pieces you already have
RBD Constraints from Rules inputs, from 1: geometry, constraint geometry, proxy, bounding geometry (indexes 0 to 3). Pieces are told apart by a piece attribute such as `name`. `connectiontype`: `surface`, `hinge`, `centroid`. `rule_searchradius` is the largest distance searched.
```python
# pieces: assemble
rules = g.createNode("rbdconstraintsfromrules")
rules.setInput(0, pieces)
rules.parm("rule_searchradius").set(0.1)
```

## Impact points for debris and dust
Turn on Add Impact Data; the solver offers the points at its `OUT_IMPACT_POINTS` null, and `impacts_fetchimpacts` makes an Object Merge for them. `impacts_impactthreshold` filters weak hits (default 100).
```python
# sim: rbdbulletsolver
sim.parm("useimpact").set(1)
sim.parm("impacts_fetchimpacts").pressButton()
```

## Cache the result to disk
File Cache after the solver's geometry output. Delete the frame keyframes before setting a range. Save to Disk then turns Load from Disk on. There is also an RBD I/O node (`rbdio`).
```python
c = g.createNode("filecache")
c.setInput(0, sim)
c.parm("trange").set("normal")
c.parmTuple("f").deleteAllKeyframes()
c.parmTuple("f").set((1, 120, 1))
c.parm("execute").pressButton()
```

## Bring the cache into Solaris
Point a SOP Import LOP at the File Cache, so the stage reads saved files and not the live simulation.
```python
imp = hou.node("/stage").createNode("sopimport", "crate_import")
imp.parm("soppath").set(c.path())
```

## Rigid bodies in a DOP network
Use the SOP solver above first. For a DOP build (RBD Packed Object, Rigid Body Solver, merge, gravity) see the DOP rigid body setup page.
