# VEX how-to: color
Writing Cd from position, speed and masks, plus hue shifts and random brightness.

## Blend two colors from bottom to top
fit() turns a height into 0..1 and lerp() mixes the colors with it. Set low and high to match your model's size.
Run over: Points
```vex
float t = fit(@P.y, chf("low"), chf("high"), 0, 1);
v@Cd = lerp(chv("bottom"), chv("top"), t);
```
Sliders: low = -1, high = 1, bottom = {0, 0, 1}, top = {1, 0, 0}

## Color points by how fast they move
Speed is the distance moved since the last frame divided by the frame time. Feed a Time Shift set to $F-1 into the second input. Point numbers must match on both.
Run over: Points. Input 2: the same geometry one frame earlier.
```vex
vector old = point(1, "P", @ptnum);
f@speed = distance(@P, old) / @TimeInc;
float t = clamp(f@speed / chf("max_speed"), 0, 1);
v@Cd = lerp({0.1, 0.1, 0.5}, {1, 0.9, 0.2}, t);
```
Sliders: max_speed = 48

## Paint a second color only inside a mask
A mask is a 0..1 float. This uses your mask attribute if there is one, and otherwise makes a soft left-to-right one.
Run over: Points
```vex
float m = smooth(-0.5, 0.5, @P.x);
if (haspointattrib(0, "mask")) {
    m = point(0, "mask", @ptnum);
}
v@Cd = lerp(chv("base"), chv("paint"), m);
```
Sliders: base = {0.2, 0.2, 0.2}, paint = {0.9, 0.4, 0.1}

## Shift the hue across the surface
Change hue in HSV, not RGB. Hue wraps around, so subtract floor() to keep it in 0..1. A grey start color will not change.
Run over: Points
```vex
vector hsv = rgbtohsv(chv("start"));
float h = hsv.x + @P.x * chf("spread");
hsv.x = h - floor(h);
v@Cd = hsvtorgb(hsv);
```
Sliders: start = {0.8, 0.2, 0.2}, spread = 0.1

## Vary the brightness from point to point
Multiplying all three channels by one number changes brightness and keeps the hue. A separate random number per channel would give confetti.
Run over: Points
```vex
float r = rand(@ptnum + chf("seed"));
float gain = fit01(r, 1 - chf("vary"), 1 + chf("vary"));
v@Cd = chv("base") * gain;
```
Sliders: seed = 4, vary = 0.3, base = {0.2, 0.5, 0.3}
