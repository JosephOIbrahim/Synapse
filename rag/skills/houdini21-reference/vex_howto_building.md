# VEX how-to: building
Creating and deleting points and primitives. New points do not show up in npoints() or loops until the wrangle ends.

## Build a single square face
Make four points, an empty polygon, then add vertices in order. This order faces up; reverse it to flip the face.
Run over: Detail (only once)
```vex
float s = chf("size") * 0.5;
int a = addpoint(0, set(-s, 0, -s));
int b = addpoint(0, set(s, 0, -s));
int c = addpoint(0, set(s, 0, s));
int d = addpoint(0, set(-s, 0, s));
int face = addprim(0, "poly");
addvertex(0, face, a);
addvertex(0, face, b);
addvertex(0, face, c);
addvertex(0, face, d);
```
Sliders: size = 2

## Grow a line up from every point
Run over points so each one adds its own tip. Running this over Detail would give you just one line.
Run over: Points
```vex
vector top = @P + set(0, chf("height"), 0);
int tip = addpoint(0, top);
addprim(0, "polyline", @ptnum, tip);
```
Sliders: height = 0.5

## Connect all points into one curve
One polyline gets every point in number order. Run it once; over Points you would get one copy per point.
Run over: Detail (only once)
```vex
int path = addprim(0, "polyline");
for (int k = 0; k < npoints(0); k++) {
    addvertex(0, path, k);
}
```

## Draw a trail behind each point
Step backward along a motion vector and add a point at each step. If your points have velocity, use v@v * @TimeInc in place of the slider.
Run over: Points
```vex
int trail = addprim(0, "polyline", @ptnum);
vector pos = @P;
for (int k = 0; k < chi("steps"); k++) {
    pos -= chv("motion");
    int pt = addpoint(0, pos);
    addvertex(0, trail, pt);
}
```
Sliders: steps = 4, motion = {0.2, 0, 0}

## Delete points below a height
removepoint() marks the point; it disappears when the wrangle finishes.
Run over: Points
```vex
if (@P.y < chf("cut")) removepoint(0, @ptnum);
```
Sliders: cut = 1

## Delete a random share of faces
The last argument 1 also removes points no other face uses; 0 leaves them floating.
Run over: Primitives
```vex
if (rand(@primnum + 5.5) < chf("share")) {
    removeprim(0, @primnum, 1);
}
```
Sliders: share = 0.4
