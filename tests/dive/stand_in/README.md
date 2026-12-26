# The stand-in Houdini

A small, strict `hou` for tests. Houdini is not installed where this code is written.

## Use it

```python
def test_colour_comes_from_the_wrangle(scene):            # or `worlds`, or `make_scene(World(...))`
    g = scene.geo()                                        # /obj/geo1
    box = scene.node(g, "box", "box1", size=(2, 2, 2))     # parent, type, name, inputs..., parms
    red = scene.node(g, "color", "red", box, colorr=1, colorg=0, colorb=0)
    boost = scene.wrangle(g, "boost", red, snippet="@Cd *= 2;",
                          run=lambda geo, cook: geo.set("point", "Cd", geo.get("point", "Cd") * 2))
    out = scene.display(scene.node(g, "null", "OUT", boost))
    scene.cook_all()                                       # as the artist left it
    before = scene.fingerprint()
    with scene.read_only():                                # a change or a cook here fails the test
        ...                                                # call the code under test
    assert scene.fingerprint() == before
```

Fixtures (tests/dive/conftest.py): `scene` is the default world, `worlds` runs the test once in each
of the 21 worlds, `make_scene(World(...))` picks one. `import hou` gives the scene's `hou`.

## One example per context

```python
# SOP, several levels down
net = scene.node(g, "subnet", "deep", box)
inner = scene.node(net, "color", "tint")
inner.setInput(0, net.indirectInputs()[0])                 # do this inside `with scene.building():`
# a locked digital asset whose inside has not loaded yet
def build(asset):
    n = asset.createNode("color", "inner")
    n.parm("colorr").setExpression('ch("../tint")')
tool = scene.asset(g, "tool", "studio::tool::1.0", build, box, delayed=True, spare={"tint": 0.5})
# references and time
box.parm("sizex").setExpression('ch("../red/colorr") * 2')  # in `with scene.building():`
box.parm("sizey").setExpression("$F")

# LOP: real pxr stages
imp = scene.node("/stage", "sopimport", "imp", soppath="/obj/geo1/OUT")
key = scene.node("/stage", "light", "key", imp, xn__inputsexposure_vya=3.0)
lib = scene.node("/stage", "materiallibrary", "mats", key)
red = scene.node(lib, "mtlxstandard_surface", "red", base_color=(1, 0, 0))
use = scene.node("/stage", "assignmaterial", "use", lib,
                 primpattern1="/imp/mesh_0", matspecpath1="/materials/red")
scene.add_usd("/lib/shot.usda", 'over "lights"\n{\n}\n')
top = scene.node("/stage", "sublayer", "shot", use, filepath1="/lib/shot.usda")

# VOP: nodes inside a material library, wired by input name
tex = scene.node(lib, "mtlximage", "tex", file="rock.exr")
with scene.building():
    red.setNamedInput("base_color", tex, "out")

# files and simulations
scene.add_file("/cache/a.bgeo.sc", box.geometry()._geo)
scene.node(g, "file", "cache", file="/cache/a.bgeo.sc")
sim = scene.node(g, "dopimport", "sim")                     # opaque, changes with the frame
```

Also: `net.createNetworkDot()`, `node.setHardLocked(True)`, `scene.add_take(name, parms=[...])`, `asset(..., library=path)`.
Changing the scene from a test: use `scene.node` and `scene.set`, or wrap calls in
`with scene.building():` (only needed inside `read_only`). Also: `set_python` (any node's cook),
`set_error`, `set_warning`, `add_spare`, `set_frame`, `cooks`, `syncs`, `reset_counts`.

## What a green test here shows

- The code calls only names that are in the 22.0.508 symbol table, and only the ones used here.
  Every other name raises.
- Node types and parameter names are in the 22.0.508 catalog.
- The logic is right for real numbers and real USD layers, in every listed world.
- The code did not change the scene or cook out-of-date nodes inside `read_only`.

## What it does not show

- That Houdini behaves this way. The symbol table says a name exists, not what it returns, what
  arguments it takes or when it raises. Return types here are a reading of the documentation.
- That the SOPs match Houdini's. They are simplified: point order, default values, groups,
  normals, blast, sort and scatter will not match number for number. For-each and compiled blocks
  pass data through once. DOPs are made-up points. VEX is never run: `run=` stands in for it.
- That Solaris composes the same way. The layers are real USD, but which layers Houdini makes,
  how it orders them and what each LOP authors are guesses.
- Anything about time or size: no threads, no UI freeze, no locked-asset load cost, tiny scenes.
- Parameter names of vector components, menus typed as Int, and hscript beyond `ch`, `chs`,
  `$F`, `$T`, `$HIP`, `$HIPNAME`, `$OS` and simple arithmetic.

Everything unmeasured is in `../ASSUMPTIONS.md`. `scripts/dive_probe.py` measures it in Houdini.
A switch in `world.py` means the code must be right both ways; a single setting means a wrong guess
there would not be caught by any test.
