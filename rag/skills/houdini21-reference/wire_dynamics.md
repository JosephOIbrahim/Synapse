# Wire and Strand Dynamics

Cables, ropes, vines and strands in Houdini 22.0.508. Use Vellum SOPs: curves into
`vellumconstraints`, then `vellumsolver`. There is no `vellumhair` node type.

## Hanging cable or rope: the setup
Solver input 1 is geometry (Python 0), input 2 constraints (Python 1), input 3 collision (Python 2).
Wire the constraints node's two outputs straight across. From Python, set `constrainttype`, `domass`
and `dothickness`, or density and thickness do nothing.

```python
import hou

geo = hou.node("/obj").createNode("geo", "cable_sim")
line = geo.createNode("line", "cable_curve")
line.parmTuple("origin").set((-2.5, 3.0, 0.0))
line.parmTuple("dir").set((1.0, 0.0, 0.0))
line.parm("dist").set(5.0)
resample = geo.createNode("resample", "even_spacing")
resample.setInput(0, line)
resample.parm("length").set(0.1)

pins = geo.createNode("attribwrangle", "pin_ends")
pins.setInput(0, resample)
pins.parm("snippet").set(
    'if (neighbourcount(0, @ptnum) == 1) setpointgroup(0, "pins", @ptnum, 1);')

wire = geo.createNode("vellumconstraints", "wire_constraints")
wire.setInput(0, pins)
wire.parm("constrainttype").set("hair")
wire.parm("domass").set("calcvarying")
wire.parm("dothickness").set("on")
wire.parm("thickness").set(0.02)
wire.parm("pingroup").set("pins")
wire.parm("pintype").set("hard")

solver = geo.createNode("vellumsolver", "wire_solver")
solver.setInput(0, wire, 0)   # input 1: geometry
solver.setInput(1, wire, 1)   # input 2: constraints
solver.parm("useground").set(1)
solver.setDisplayFlag(True)
solver.setRenderFlag(True)
geo.layoutChildren()
```

## Hair or string: which constraint
`hair` holds length along each segment plus bend and twist, so it can carry torsion. `string` is
lighter: length and angle only, segments spin freely. Both work on polyline curves.

## Stiffer or floppier cable
Stiffness is a number times a power of ten from a second menu, set with a string token. Change by
factors of ten.

Node: `vellumconstraints`
| Parameter | What it does | Default |
|---|---|---|
| `stretchstiffness` | resists stretching | 1 |
| `stretchstiffnessexp` | its power of ten | "10" |
| `bendstiffness` | resists bending | 1 |
| `bendstiffnessexp` | its power of ten | "0" |
| `stretchdampingratio` | calms stretch jitter, below 1 | 0.001 |
| `benddampingratio` | calms bend jitter | 0.01 |
| `stretchrestscale` | rest length scale, below 1 pulls the cable tighter | 1 |
| `density` | used when `domass` is a Calculate choice | 0.1 |
| `thickness` | point radius, stored as `pscale` | 0.01 |

```python
import hou

wire = hou.node("/obj/cable_sim/wire_constraints")  # wire: vellumconstraints
wire.parm("bendstiffness").set(1.0)
wire.parm("bendstiffnessexp").set("-2")
```

## Pinning ends and roots
Name a point group in `pingroup`. `pintype` "hard" is permanent, "stopped" can be released later,
"soft" is springy. `matchanimation` makes pins follow an animated input curve. `pinrotation` ("none",
"same", "soft") decides whether a pinned segment's direction is held.

## Attach a wire to a moving object
To follow animation, animate the input curve and turn on `matchanimation`. To fasten points to other
geometry, use a `vellumconstraints` node with `constrainttype` "attach"; the target goes in its input 3
(Python 2).

## Wire colliding with geometry
Wire polygon geometry straight into solver input 3 (Python 2); no collider node is needed. Its
topology should not change over time. Raise solver `substeps` for fast motion.

```python
import hou

geo = hou.node("/obj/cable_sim")
ball = geo.createNode("sphere", "ball")
ball.parm("type").set("polymesh")
ball.parmTuple("t").set((0.0, 1.5, 0.0))
solver = geo.node("wire_solver")  # solver: vellumsolver
solver.setInput(2, ball)          # input 3: collision
```

## Wind on cables
Set it on the solver. `wind` is a direction, `windspeed` scales it, `winddrag` sets how strongly the
strands are pulled along. Wind acts as drag, so zero wind still slows motion like still air.

```python
import hou

solver = hou.node("/obj/cable_sim/wire_solver")  # solver: vellumsolver
solver.parmTuple("wind").set((1.0, 0.0, 0.3))
solver.parm("windspeed").set(3.0)
```

## Start the cable already sagging
Shape the curve before the constraints node with a point wrangle. This is a parabola, close to a
hanging curve, on top of the straight line.

```vex
float t = float(@ptnum) / float(@numpt - 1);
@P.y -= 4.0 * chf("sag") * t * (1.0 - t);
```

Rest lengths are measured from the curve you feed in, so this also adds cable length.

## Render cables as tubes
`vellumpostprocess` with `doextrude` turns wires into tubes sized by `pscale` times `extrude_scale`,
with `wire_div` sides. Take its inputs from the solver's outputs in order: geometry, constraints.

```python
import hou

geo = hou.node("/obj/cable_sim")
solver = geo.node("wire_solver")
post = geo.createNode("vellumpostprocess", "cable_tubes")
post.setInput(0, solver, 0)
post.setInput(1, solver, 1)
post.parm("doextrude").set(1)
post.parm("wire_div").set(8)
```

## Cache a wire sim
Put `vellumio::2.0` after the solver with its outputs wired straight across. Import into Solaris with
a SOP Import LOP (`sopimport`) pointed at the cache or the tube node with `soppath`.

## Jitter, stretch or pass-through
Stretch: raise the solver's `niter`, then `substeps`. Jitter: raise damping (below 1). Passing through
a collider: raise `substeps` and check the curve does not start inside it.

## DOP Wire Solver
Houdini also has a DOP `wiresolver` with `wireobject`. The wire object's `soppath` names the curves,
`klinear` and `kangular` are its stretch and bend springs, `density` and `width` its weight and size.
The object stream goes into the solver's input 1 (Python 0). Prefer Vellum unless a scene already
uses DOP wires.

```python
import hou

net = hou.node("/obj").createNode("geo", "dop_wire").createNode("dopnet", "wire_dop")
obj = net.createNode("wireobject", "wire")
obj.parm("soppath").set("/obj/cable_sim/even_spacing")
wires = net.createNode("wiresolver", "solver")
wires.setInput(0, obj)
```

This block builds only the object and solver; it adds no forces.
