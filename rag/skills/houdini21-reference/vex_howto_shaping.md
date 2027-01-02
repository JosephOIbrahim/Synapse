# VEX how-to: shaping
Deforming geometry with waves, bulges, bends, twists, tapers and falloffs.

## Make rolling waves
sin() of a position gives ripples; subtracting time makes them travel. The mesh needs enough divisions to show the curve.
Run over: Points
```vex
float phase = @P.x * chf("freq") - @Time * chf("speed");
@P.y += sin(phase) * chf("amp");
```
Sliders: freq = 2, speed = 3, amp = 0.4

## Bulge out the middle
Scale X and Z more near a chosen height and leave far points alone. A negative amount pinches. This scales around the world Y axis.
Run over: Points
```vex
float d = abs(@P.y - chf("center"));
float w = 1 - smooth(0, chf("width"), d);
float s = 1 + chf("amount") * w;
@P.x *= s;
@P.z *= s;
```
Sliders: center = 0, width = 0.7, amount = 0.5

## Bend an upright shape over to one side
Each height is wrapped onto a circle, so length is kept. At angle 0 nothing happens (and it avoids dividing by zero).
Run over: Points
```vex
vector lo, hi;
getbbox(0, lo, hi);
float total = radians(chf("angle"));
if (total != 0 && hi.y > lo.y) {
    float t = (@P.y - lo.y) / (hi.y - lo.y);
    float rad = (hi.y - lo.y) / total;
    float cx = (lo.x + hi.x) * 0.5;
    float arm = rad - (@P.x - cx);
    @P.x = cx + rad - arm * cos(total * t);
    @P.y = lo.y + arm * sin(total * t);
}
```
Sliders: angle = 90

## Twist a shape around its height
The turn grows from the bottom to the top. Compute new X and Z from the old values before writing @P.
Run over: Points
```vex
float a = radians(chf("angle")) * relbbox(0, @P).y;
float c = cos(a);
float s = sin(a);
@P = set(@P.x * c - @P.z * s, @P.y, @P.x * s + @P.z * c);
```
Sliders: angle = 90

## Taper toward the top with a ramp
The ramp chooses where the narrowing happens and tip sets how thin it gets.
Run over: Points
```vex
float t = relbbox(0, @P).y;
float k = chramp("profile", t);
float s = lerp(1.0, chf("tip"), k);
@P.x *= s;
@P.z *= s;
```
Sliders: tip = 0.2, profile = ramp rising from 0 to 1

## Raise the area around a point with soft falloff
Distance is flipped so the weight is 1 at the center and 0 at the radius. The ramp shapes the slope.
Run over: Points
```vex
float d = distance(@P, chv("center"));
float closeness = fit(d, 0, chf("radius"), 1, 0);
float k = chramp("falloff", closeness);
@P.y += k * chf("height");
```
Sliders: center = {0, 0, 0}, radius = 3, height = 1, falloff = ramp rising from 0 to 1
