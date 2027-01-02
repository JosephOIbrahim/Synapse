# VEX how-to: attributes
Creating attributes, reading them from elsewhere, fallbacks and groups.

## Make my own attribute and choose its type
The letter before @ sets the type: f@ float, i@ integer, v@ vector, s@ string, p@ quaternion. A custom name with no letter is treated as a float, so vectors and text get damaged.
Run over: Points
```vex
f@height = @P.y;
i@label = @ptnum;
v@home = @P;
s@kind = "tile";
```

## Read a value from the next point along
@name only reads the current element. Use point(input, "name", number) for any other point, and keep the number in range.
Run over: Points
```vex
int nxt = min(@ptnum + 1, @numpt - 1);
vector q = point(0, "P", nxt);
f@gap = distance(@P, q);
```

## Bring a primitive's value down to its points
A point does not carry primitive attributes. Find a primitive that uses the point, then read it with prim().
Run over: Points
```vex
int owners[] = pointprims(0, @ptnum);
i@from_prim = -1;
if (len(owners) > 0) {
    i@from_prim = prim(0, "piece", owners[0]);
}
```

## Use a fallback when an attribute may be missing
A missing attribute reads as 0, which can shrink things to nothing. Check for it first.
Run over: Points
```vex
float w = 1.0;
if (haspointattrib(0, "weight")) {
    w = point(0, "weight", @ptnum);
}
f@pscale = w * chf("base");
```
Sliders: base = 0.1

## Save one value for the whole geometry
A detail attribute holds a single value. With "max", every point offers its height and the largest stays. It is applied after the wrangle finishes, so read it in the next node with detail(0, "top_y").
Run over: Points
```vex
setdetailattrib(0, "top_y", @P.y, "max");
```

## Put points into a group and use it
i@group_name = 1 adds the element to a group, 0 leaves it out. You can read it back right away.
Run over: Points
```vex
i@group_upper = @P.y > chf("cut");
if (i@group_upper) {
    v@Cd = {1, 0.4, 0};
}
```
Sliders: cut = 0.3
