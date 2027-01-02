# VEX how-to: neighbors
Finding nearby or connected points, averaging them and smoothing.

## Count the points close to each point
nearpoints() lists points within a radius, closest first, and includes the point itself. Ask for one extra and remove yourself.
Run over: Points
```vex
int found[] = nearpoints(0, @P, chf("radius"), chi("limit") + 1);
removevalue(found, @ptnum);
i@near_count = len(found);
```
Sliders: radius = 0.8, limit = 8

## Measure the gap to the closest other point
pcfind() returns the point itself first, so ask for two and take the second. Check the length in case nothing else is in range.
Run over: Points
```vex
int found[] = pcfind(0, "P", @P, chf("radius"), 2);
f@gap = -1;
if (len(found) > 1) {
    vector q = point(0, "P", found[1]);
    f@gap = distance(@P, q);
}
```
Sliders: radius = 10

## Average the height of the points around me
pciterate() steps through a point cloud one match at a time. Skip your own number and count what you add.
Run over: Points
```vex
int h = pcopen(0, "P", @P, chf("radius"), chi("limit"));
float total = 0;
int used = 0;
while (pciterate(h)) {
    int other;
    pcimport(h, "point.number", other);
    if (other == @ptnum) continue;
    vector q;
    pcimport(h, "P", q);
    total += q.y;
    used++;
}
pcclose(h);
f@local_height = @P.y;
if (used > 0) f@local_height = total / used;
```
Sliders: radius = 1, limit = 500

## Blur point positions by distance
pcfilter() gives a weighted average that favors closer points, including this one. Blend sets how far to move.
Run over: Points
```vex
int h = pcopen(0, "P", @P, chf("radius"), chi("limit"));
vector soft = pcfilter(h, "P");
pcclose(h);
@P = lerp(@P, soft, chf("blend"));
```
Sliders: radius = 1, limit = 10, blend = 0.5

## Count the edges at each mesh point
neighbours() follows the mesh edges, not distance.
Run over: Points
```vex
int linked[] = neighbours(0, @ptnum);
i@links = len(linked);
```

## Smooth a mesh
Move each point toward the average of its edge neighbors. It reads the input positions, so order does not matter. It also shrinks the shape; chain wrangles for more passes.
Run over: Points
```vex
int linked[] = neighbours(0, @ptnum);
if (len(linked) > 0) {
    vector total = 0;
    foreach (int nb; linked) {
        total += vector(point(0, "P", nb));
    }
    @P = lerp(@P, total / len(linked), chf("blend"));
}
```
Sliders: blend = 0.5
