# Ocean FX

## Ocean waves without a sim: the node chain
Ocean Spectrum makes the wave data; Ocean Evaluate shapes geometry with it. In Ocean Evaluate, input 1 (Python index 0) takes the geometry to deform, such as a grid, and input 2 (index 1) takes the spectrum. To get splashes around an object, add a FLIP sim (see "Waves hitting objects").

```python
import hou

geo = hou.node("/obj").createNode("geo", "ocean")

grid = geo.createNode("grid", "surface_grid")

spec = geo.createNode("oceanspectrum", "swell")
spec.parm("gridsize").set(50.0)
spec.parm("windspeed").set(8.0)

waves = geo.createNode("oceanevaluate", "waves")
waves.setInput(0, grid)          # input 1: geometry to deform
waves.setInput(1, spec)          # input 2: spectrum
waves.parm("time").setExpression("$T")

waves.setDisplayFlag(True)
waves.setRenderFlag(True)
geo.layoutChildren()
```

## Wave size and shape
On Ocean Spectrum, higher Wind Speed gives larger waves, and Chop sharpens the crests (too much and they fold over). Resolution Exponent is a power of two (8 = 256x256): higher adds finer waves and costs more.

Node: `oceanspectrum`
- `res`: resolution exponent (default 7)
- `gridsize`: world size of the spectrum (default 50)
- `windspeed`: wind speed (default 5)
- `winddir`: wind direction
- `chopscale`: chop (default 0.7)
- `dirbias`: directional bias
- `swell`: swell
- `ampscale`: amplitude scale
- `depth`: water depth
- `spectrumtype`: `phillips` or `tma`
- `seed`: change for a different pattern
- `timescale`: speed up or slow down the waves

## Layer several wave scales
Merge two or more Ocean Spectrum nodes (big swell, small chop) and wire the Merge into input 2 of Ocean Evaluate. Give each its own grid size, wind and seed.

```python
import hou

geo = hou.node("/obj/ocean")

ripples = geo.createNode("oceanspectrum", "ripples")
ripples.parm("gridsize").set(12.0)
ripples.parm("seed").set(7)

layers = geo.createNode("merge", "spectra")
layers.setInput(0, geo.node("swell"))
layers.setInput(1, ripples)
geo.node("waves").setInput(1, layers)
```

## Looping waves
Turn on Loop Over Time (`loop`) on Ocean Spectrum and set Loop Period (`loopperiod`) in seconds. Very short periods can show quantization artifacts.

## Crest and velocity attributes
Ocean Evaluate can add attributes for foam or shading. `cusp` (toggle) measures crest sharpness: below 0 the wave is stretched, above 1 the peak has inverted. `cuspdir` points along the peaks. `pointvel` adds point velocity.

Node: `oceanevaluate`
- `time`: time at which the ocean is evaluated
- `cusp`: add the cusp attribute
- `cuspdir`: add the cusp direction attribute
- `pointvel`: add point velocity
- `downsample`: evaluate at lower resolution
- `previewgrid`: show a preview grid

## Waves hitting objects: FLIP ocean
FLIP Container outputs 1, 2, 3 go to FLIP Solver inputs 1, 2, 3. An Ocean Evaluate with Surface SDF and Velocity volumes on goes into solver input 4 (Boundary Flow, Python index 3). Leave the solver's Waterline off. Add FLIP Collide between container and solver (outputs 1-3 to inputs 1-3), with the object in its input 4.

```python
import hou

geo = hou.node("/obj/ocean")

tank = geo.createNode("flipcontainer", "container")
tank.parm("particlesep").set(0.2)              # preview
tank.parmTuple("size").set((20.0, 10.0, 20.0))

flow = geo.createNode("oceanevaluate", "flow")
flow.setInput(1, geo.node("spectra"))          # input 2: spectrum
flow.parm("time").setExpression("$T")
flow.parm("surface").set(1)                    # Surface SDF volume
flow.parm("vel").set(1)                        # Velocity volume
flow.parmTuple("size").set((25.0, 15.0, 25.0))
flow.parm("uniformsamples").set("size")
flow.parm("divsize").set(0.1)

boat = geo.createNode("box", "crate")

col = geo.createNode("flipcollide", "colliders")
for i in range(3):
    col.setInput(i, tank, i)
col.setInput(3, boat)                          # input 4: the collider

sim = geo.createNode("flipsolver", "ocean_sim")
for i in range(3):
    sim.setInput(i, col, i)
sim.setInput(3, flow)                          # input 4: Boundary Flow
sim.parm("overrideres").set(1)
sim.parm("particlesep").set(0.2)
sim.parm("dowaterline").set(0)
```

On the solver, `boundarytype` is `velocity` or `pressure`. With `pressure`, also turn on Hydrostatic Pressure (`pressure`) on the Ocean Evaluate. SideFX suggests separation 0.2 to 0.1 for previews and 0.05 for finals.

## Mesh the ocean sim
Wire solver output 1 into Particle Fluid Surface input 1. The band around the domain that feeds the waves gets surfaced too: clip it with Use Bounding Box.

```python
import hou

geo = hou.node("/obj/ocean")

mesh = geo.createNode("particlefluidsurface", "ocean_mesh")
mesh.setInput(0, geo.node("ocean_sim"), 0)     # input 1: particles
mesh.parm("particlesep").set(0.2)              # match the sim
mesh.parm("dobbox").set(1)
mesh.parmTuple("size").set((18.0, 10.0, 18.0))
```

## Whitewater on the sim
Whitewater Source takes FLIP Solver outputs 1, 2, 3 in inputs 1, 2, 3, and Whitewater Solver takes the source's outputs 1, 2, 3 the same way. Input 1 of the source needs `surface` and `vel` fields. Settings are on the FLIP fluid page.

## Foam on a spectral ocean: Ocean Foam
Ocean Foam needs no FLIP sim. Wire the spectrum (or merged spectra) into its input. `mode` is `emit` (particles for your own sim) or `solve` (runs a 2D foam sim).

Node: `oceanfoam`
- `mode`: `emit` or `solve`
- `density`: particle density
- `size`, `t`: emission region size and center
- `mincusp`: emit where crests are at least this sharp (default 0.25)
- `life`: life expectancy
- `ptkeep`: kept attributes; rendering needs `pscale rest age life`

## Render the ocean in Solaris
The Houdini Procedural: Ocean LOP displaces render geometry from a saved spectrum file. Save the Ocean Spectrum output to disk first, and save it again after changing the spectrum, then press Reload Geometry. Foam particles from Ocean Foam can be given as a file sequence.

Node: `houdinioceanprocedural`
- `spectrumfile`: saved spectrum file
- `rendergeo`: geometry to dice and displace
- `time`: evaluation time
- `enablefoam`, `foamfile`: foam particles
- `surfacematerial`: water surface material

## Cache the ocean sim
A File Cache holds one stream, so cache solver output 1 (particles). A new one keeps $FSTART/$FEND until the keyframes are deleted.

```python
import hou

geo = hou.node("/obj/ocean")

cache = geo.createNode("filecache", "ocean_cache")
cache.setInput(0, geo.node("ocean_sim"), 0)
cache.parm("filemethod").set("explicit")
cache.parm("file").set("$HIP/geo/ocean.$F4.bgeo.sc")
cache.parmTuple("f").deleteAllKeyframes()
cache.parmTuple("f").set((1, 120, 1))
```
