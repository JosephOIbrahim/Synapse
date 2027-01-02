# VEX how-to: loops
Repeating work, walking through lists, stopping early and counting things.

## Stack several waves with a for loop
A for loop repeats a block a set number of times. Start the total outside the loop, or it resets on every pass.
Run over: Points
```vex
float lift = 0;
for (int k = 1; k <= chi("count"); k++) {
    lift += sin(@P.x * k) * chf("amp") / k;
}
@P.y += lift;
```
Sliders: count = 3, amp = 0.2

## Find the middle of each face by visiting its points
foreach hands you each item of an array in turn. point() needs vector() around it here so VEX knows the type.
Run over: Primitives
```vex
int corners[] = primpoints(0, @primnum);
vector total = 0;
foreach (int pt; corners) {
    total += vector(point(0, "P", pt));
}
v@middle = total / len(corners);
```

## Stop looking once the first match is found
break leaves the loop at once. Set the answer to -1 first so "nothing found" is easy to spot. npoints(0) gives the point count.
Run over: Detail (only once)
```vex
int found = -1;
for (int k = 0; k < npoints(0); k++) {
    vector q = point(0, "P", k);
    if (q.y > chf("level")) {
        found = k;
        break;
    }
}
i@first_high = found;
```
Sliders: level = 0.5

## Gather values into a list and summarize them
append() grows an array and len() counts it. For element totals use npoints(0) and nprimitives(0).
Run over: Detail (only once)
```vex
float heights[];
for (int k = 0; k < npoints(0); k++) {
    vector q = point(0, "P", k);
    append(heights, q.y);
}
i@total = len(heights);
f@lowest = min(heights);
f@highest = max(heights);
f@average = avg(heights);
```

## Keep halving until something is small enough
while runs as long as its test is true. Always add a step limit, or a target of 0 can hang the cook.
Run over: Points
```vex
float left = length(@P);
int steps = 0;
while (left > chf("target") && steps < 50) {
    left *= 0.5;
    steps++;
}
i@steps = steps;
f@left = left;
```
Sliders: target = 0.3
