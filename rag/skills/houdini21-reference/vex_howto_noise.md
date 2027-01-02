# VEX how-to: noise
Bumps, layered detail, animation, swirls and repeatable random values.

## Add soft bumps to a surface
noise() gives about 0..1, so subtract 0.5 to push both in and out. snoise() is already about -1..1. Raise freq for smaller bumps.
Run over: Points
```vex
float n = noise(@P * chf("freq"));
@P += @N * (n - 0.5) * chf("amp");
```
Sliders: freq = 0.8, amp = 1

## Layer noise for finer detail
Each layer is twice as fine and half as strong. Without halving the strength the result turns to gravel.
Run over: Points
```vex
float total = 0;
float f = chf("freq");
float a = chf("amp");
for (int k = 0; k < 4; k++) {
    float n = noise(@P * f);
    total += (n - 0.5) * a;
    f *= 2;
    a *= 0.5;
}
@P.y += total;
```
Sliders: freq = 0.6, amp = 1

## Make the noise move over time
Slide the lookup position with @Time. Adding time to the result would only raise the whole surface.
Run over: Points
```vex
vector drift = set(@Time * chf("speed"), 0, 0);
float n = snoise(@P * chf("freq") + drift);
@P.y += n * chf("amp");
```
Sliders: speed = 1, freq = 0.7, amp = 0.5

## Swirl points with curl noise
curlnoise() returns a swirling vector that tends not to bunch points together. This stores it as v and takes one small step.
Run over: Points
```vex
vector push = curlnoise(@P * chf("freq"));
v@v = push * chf("strength");
@P += v@v * chf("step");
```
Sliders: freq = 0.8, strength = 1, step = 0.1

## Give every point its own random size
rand() returns the same number for the same seed, so seed with id to stop flicker when points are born or die. Without an id attribute, use @ptnum.
Run over: Points
```vex
float r = rand(i@id + chf("seed") * 17.31);
f@pscale = fit01(r, chf("small"), chf("big"));
```
Sliders: seed = 1, small = 0.02, big = 0.1

## Move each piece by one random amount
Seed with the piece number so all its points agree. Seeding with @ptnum would tear the pieces apart.
Run over: Points
```vex
float r = rand(i@piece + chf("seed"));
@P.y += r * chf("lift");
```
Sliders: seed = 2.5, lift = 1
