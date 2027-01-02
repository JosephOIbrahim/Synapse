# VEX how-to: rotation
Orienting copies with N, up and orient, and rotating geometry.

## Set N and up so copies stand out from a ball
Copies aim Z along N and Y along up. up must not be parallel to N, so swap the helper axis near the poles.
Run over: Points
```vex
@N = normalize(@P);
vector helper = {0, 1, 0};
if (abs(dot(@N, helper)) > 0.95) helper = {0, 0, 1};
vector side = normalize(cross(helper, @N));
v@up = cross(@N, side);
```

## Orient copies from a facing direction
orient is a quaternion that overrides N and up on copies. maketransform() takes the Z axis, then the Y hint.
Run over: Points
```vex
vector aim = normalize(@P);
vector hint = {0, 1, 0};
if (abs(dot(aim, hint)) > 0.95) hint = {0, 0, 1};
p@orient = quaternion(maketransform(aim, hint));
```

## Spin each copy randomly around its normal
Build a base orient, then multiply a spin in front of it. In qmultiply the second rotation happens first. For upward normals; change the hint if N can point along Z.
Run over: Points
```vex
vector axis = normalize(@N);
vector4 base = quaternion(maketransform(axis, {0, 0, 1}));
float r = rand(@ptnum + chf("seed"));
float a = r * radians(chf("spread"));
p@orient = qmultiply(quaternion(a, axis), base);
```
Sliders: seed = 3, spread = 360

## Blend smoothly from one rotation to another
slerp() blends quaternions evenly. Blending angles stored in orient with lerp() would skew them.
Run over: Points
```vex
vector4 first = quaternion(0.0, {0, 1, 0});
vector4 last = quaternion(radians(chf("angle")), {0, 1, 0});
p@orient = slerp(first, last, relbbox(0, @P).x);
```
Sliders: angle = 90

## Rotate the geometry itself around a pivot
Move the pivot to the origin, multiply by a rotation matrix, move back. rotate() wants radians. Rotate N too if you have it.
Run over: Points
```vex
matrix3 m = ident();
rotate(m, radians(chf("angle")), normalize(chv("axis")));
vector pivot = chv("pivot");
@P = (@P - pivot) * m + pivot;
```
Sliders: angle = 90, axis = {0, 1, 0}, pivot = {0, 0, 0}

## Aim every copy at a target
dihedral() gives the shortest turn from one direction to another, here from the copy's Z axis to the target.
Run over: Points
```vex
vector aim = normalize(chv("target") - @P);
vector4 turn = dihedral({0, 0, 1}, aim);
p@orient = turn;
```
Sliders: target = {0, 5, 0}
