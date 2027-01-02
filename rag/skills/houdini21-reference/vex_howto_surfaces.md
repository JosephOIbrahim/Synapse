# VEX how-to: surfaces
Using a second mesh: snapping, sampling, ray casting and following it.

## Snap points onto another surface
minpos() returns the closest position on the surface. Geometry functions count from 0, so the second connector is 1.
Run over: Points. Input 2: the target surface.
```vex
vector hit = minpos(1, @P);
@P = lerp(@P, hit, chf("blend"));
```
Sliders: blend = 1

## Pick up values from the closest spot on a surface
xyzdist() finds the primitive and the parametric uv of the closest spot; primuv() reads any attribute there. That parametric uv is not the texture uv.
Run over: Points. Input 2: a surface with uv.
```vex
int pr;
vector st;
f@dist = xyzdist(1, @P, pr, st);
v@surf_uv = primuv(1, "uv", pr, st);
```

## Make points follow a deforming mesh
Look up each point on the still mesh, then read the same spot on the moving one. Both meshes need identical topology.
Run over: Points. Input 2: the still mesh. Input 3: the moving mesh.
```vex
int pr;
vector st;
xyzdist(1, @P, pr, st);
vector still = primuv(1, "P", pr, st);
v@anchor = primuv(2, "P", pr, st);
@P += v@anchor - still;
```

## Drop points straight down onto the ground
intersect() fires a ray. The direction's length is how far it reaches, and -1 back means a miss.
Run over: Points. Input 2: the ground.
```vex
vector ray = set(0, -chf("reach"), 0);
vector hit, st;
int pr = intersect(1, @P, ray, hit, st);
if (pr >= 0) @P = hit;
```
Sliders: reach = 100

## Copy a position from input 2 by point number
This stores a matching point's position as a target. It only makes sense when both inputs share point order; guard against a shorter input 2.
Run over: Points. Input 2: the source geometry.
```vex
v@target = @P;
if (@ptnum < npoints(1)) {
    v@target = point(1, "P", @ptnum);
}
```

## Place points on a mesh by texture UV
uvsample() reads an attribute at a texture coordinate. Reading P at random uv values scatters your points over the mesh.
Run over: Points. Input 2: a mesh with uv.
```vex
float u = rand(@ptnum + 0.37);
float w = rand(@ptnum + 71.9);
@P = uvsample(1, "P", "uv", set(u, w, 0.0));
```
