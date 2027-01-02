# VEX how-to: vectors
Directions, distances, remapping, spaces and primitive measurements.

## Find how much a surface faces a direction
dot() of two unit vectors is 1 when aligned, 0 at right angles, -1 when opposite. acos() turns it into an angle; clamp first to avoid bad values.
Run over: Points
```vex
vector dir = normalize(chv("dir"));
f@facing = dot(normalize(@N), dir);
f@angle = degrees(acos(clamp(f@facing, -1, 1)));
```
Sliders: dir = {0, 1, 0}

## Get a sideways direction that circles the center
cross() returns a vector at right angles to both inputs. Swapping the inputs reverses it.
Run over: Points
```vex
vector outward = normalize(@P - getbbox_center(0));
v@side = normalize(cross(@N, outward));
```

## Step points toward a goal
length() is the size of a vector and normalize() keeps only its direction. min() stops points overshooting.
Run over: Points
```vex
vector toward = chv("goal") - @P;
f@dist = length(toward);
@P += normalize(toward) * min(chf("step"), f@dist);
```
Sliders: goal = {0, 4, 0}, step = 0.5

## Remap numbers: fit, clamp, lerp and smooth
fit() changes ranges, clamp() limits, smooth() eases between two edges, lerp() mixes two values. relbbox() gives 0..1 inside the bounding box.
Run over: Points
```vex
f@across = relbbox(0, @P).x;
f@soft = smooth(-2, 2, @P.x);
f@limited = clamp(@P.x, -2.0, 2.0);
f@mixed = lerp(10.0, 20.0, f@across);
f@ranged = fit(@P.x, -2.0, 2.0, 0.0, 100.0);
```

## Convert a position into another space and back
A 4x4 matrix holds rotation and translation. Multiply to go in, multiply by invert() to come back. Order of rotate and translate matters.
Run over: Points
```vex
matrix m = ident();
rotate(m, radians(chf("angle")), {0, 1, 0});
translate(m, chv("offset"));
v@moved = @P * m;
v@back = v@moved * invert(m);
```
Sliders: angle = 90, offset = {3, 0, 0}

## Measure the area of each face
Primitive intrinsics are built-in values read with primintrinsic(). They do not appear as ordinary attributes.
Run over: Primitives
```vex
f@area = primintrinsic(0, "measuredarea", @primnum);
```
