# Pausing Simulation While Editing

## Turn simulation off, then put it back
`hou.setSimulationEnabled(False)` does what the simulation menu at the bottom right of the main window does: it stops simulation updates; SideFX gives better interactivity as the reason. Save the old state and restore it in `finally`.
```python
was_on = hou.simulationEnabled()
try:
    hou.setSimulationEnabled(False)
    dop = hou.node("/obj").createNode("dopnet", "edit")
    grav = dop.createNode("gravity")
finally:
    hou.setSimulationEnabled(was_on)
```

## Reusable guard for several edits
Wrap a block of node creation or parameter changes so the earlier state returns even when a step raises.
```python
from contextlib import contextmanager

@contextmanager
def sim_paused():
    was_on = hou.simulationEnabled()
    hou.setSimulationEnabled(False)
    try:
        yield
    finally:
        hou.setSimulationEnabled(was_on)
```

## Start over from the first frame
The DOP network's Reset Simulation button (`resimulate`, on the object-level network) clears the simulation cache.
```python
dop = hou.node("/obj").createNode("dopnet", "reset_me")
dop.parm("resimulate").pressButton()
```
