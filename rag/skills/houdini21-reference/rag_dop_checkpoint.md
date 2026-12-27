# Simulation Checkpoints and Caching

## Save checkpoints on a DOP network
`explicitcache` is Save Checkpoints: cached frames are written as `.sim` files, and an existing checkpoint is loaded and not cooked again. Use `$SF` in `explicitcachename`, not `$F`.
```python
dop = hou.node("/obj").createNode("dopnet", "sim")
dop.parm("explicitcache").set(1)
dop.parm("explicitcachename").set("$HIP/checkpoint/crate.$SF.sim")
dop.parm("explicitcachecheckpointspacing").set(10)
dop.parm("explicitcachensteps").set(0)  # keep all
```

## Resume after a stop
Keep the checkpoint files and cook the frame you want: with a checkpoint at frame 50, frame 100 can start from 50 instead of the first frame. Leave `startframe` alone; it is where the simulation begins.

## Checkpoints on the RBD Bullet Solver SOP
`savecheckpoints` turns them on. Base Name and Base Folder say where, `checkpoint_explicitcachespacing` the frame interval, `checkpoint_explicitcachensteps` the trail length.
```python
g = hou.node("/obj").createNode("geo", "rigid")
sim = g.createNode("rbdbulletsolver")
sim.parm("savecheckpoints").set(1)
sim.parm("checkpoint_explicitcachespacing").set(10)
```

## Memory cache limit
`cacheenabled` keeps cooked frames; `cachemaxsize` is the limit in MB (default 5000). Over it, old entries are deleted, or saved to disk when `cachetodisk` (Allow Caching To Disk) is on.
```python
# dop: dopnet
dop.parm("cacheenabled").set(1)
dop.parm("cachemaxsize").set(5000)
dop.parm("cachetodisk").set(1)
```

## Write geometry files with File Cache
Cache the SOP result, not the live sim. Delete the range keyframes before setting frames. `cachesim` (Simulation) cooks frames in order. `execute` is Save to Disk, which then turns Load from Disk on.
```python
# g: geo, sim: rbdbulletsolver
c = g.createNode("filecache")
c.setInput(0, sim)
c.parm("trange").set("normal")
c.parmTuple("f").deleteAllKeyframes()
c.parmTuple("f").set((1, 240, 1))
c.parm("cachesim").set(1)
c.parm("execute").pressButton()
```

## See changes after editing upstream
While Load from Disk is on, File Cache reads its files and ignores edits above it.
```python
# c: filecache
c.parm("loadfromdisk").set(0)
```
