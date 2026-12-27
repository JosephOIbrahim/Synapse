"""VEX the modeling setups put into their wrangles. Compiled and cooked in Houdini 22.0.508."""

#: Detail wrangle: one open profile line, axis to axis. ``int PART`` picks glass (0) or liquid (1).
VESSEL_PROFILE = r"""// Vessel profile. Attribute Wrangle, Run Over = Detail, no input. One OPEN polyline in the
// XY half plane (x = radius, y = up), from the axis outwards and back to the axis.
// GLASS_PROFILE uses PART 0, LIQUID_PROFILE uses PART 1; nothing else differs.

// +1 where the line turns left (belly, heel), -1 where it turns right (foot of a bottle's neck).
float turn_side(vector c[]; int i)
{
    vector a = c[i] - c[i-1];
    vector b = c[i+1] - c[i];
    return a.x * b.y - a.y * b.x > 0.0 ? 1.0 : -1.0;
}

// Lower each radius until its arc uses no more than 0.45 of the shorter straight beside it.
void limit_arcs(vector c[]; float rad[])
{
    for (int i = 1; i < len(c) - 1; i++)
    {
        vector a = normalize(c[i] - c[i-1]);
        vector b = normalize(c[i+1] - c[i]);
        float half = 0.5 * acos(clamp(dot(a, b), -1.0, 1.0));
        float room = 0.45 * min(distance(c[i], c[i-1]), distance(c[i+1], c[i]));
        rad[i] = min(rad[i], room / max(tan(half), 1e-6));
    }
}

// Corner i becomes an arc of radius rad[i], at most 7.5 degrees a step.
// Two arcs on one straight can never meet (0.49 of it each).
void rounded(vector c[]; float rad[]; vector out[])
{
    int n = len(c);
    append(out, c[0]);
    for (int i = 1; i < n - 1; i++)
    {
        vector a = normalize(c[i] - c[i-1]);
        vector b = normalize(c[i+1] - c[i]);
        float turn = acos(clamp(dot(a, b), -1.0, 1.0));
        float room = 0.49 * min(distance(c[i], c[i-1]), distance(c[i+1], c[i]));
        float r = min(rad[i], room / max(tan(turn * 0.5), 1e-6));
        if (turn < 0.01 || r <= 0.0) { append(out, c[i]); continue; }
        float side = turn_side(c, i);
        vector start = c[i] - a * (r * tan(turn * 0.5));
        vector inward = set(-a.y * side, a.x * side, 0.0);
        vector mid = start + inward * r;
        int steps = max(2, int(ceil(turn / radians(7.5))));
        for (int k = 0; k <= steps; k++)
        {
            float w = turn * float(k) / float(steps);
            append(out, mid - inward * (r * cos(w)) + a * (r * sin(w)));
        }
    }
    append(out, c[n-1]);
}

// The wall lines moved inwards by d, the floor line moved up to y = f. Arc radii follow.
void inset(vector c[]; float rad[]; float d; float f; vector oc[]; float orad[])
{
    int n = len(c);
    append(oc, set(0.0, f, 0.0));
    append(orad, 0.0);
    vector pp = set(0.0, f, 0.0);
    vector pd = set(1.0, 0.0, 0.0);
    for (int i = 1; i < n - 1; i++)
    {
        vector dir = normalize(c[i+1] - c[i]);
        vector p = c[i] + set(-dir.y, dir.x, 0.0) * d;
        float den = pd.x * dir.y - pd.y * dir.x;
        float s = ((p.x - pp.x) * dir.y - (p.y - pp.y) * dir.x) / den;
        append(oc, pp + pd * s);
        append(orad, max(den > 0.0 ? rad[i] - d : rad[i] + d, 0.0));
        pp = p;
        pd = dir;
    }
    vector last = normalize(c[n-1] - c[n-2]);
    append(oc, c[n-1] + set(-last.y, last.x, 0.0) * d);
    append(orad, 0.0);
}

int PART = 0;                                  // 0 glass, 1 liquid: the only line that differs
int   shape = chi("../CONTROLS/shape");       // 0 glass, 1 bottle, 2 bowl
float H = chf("../CONTROLS/height");
float R = chf("../CONTROLS/width") * 0.5;
float neck = chf("../CONTROLS/neck") * 0.5;
float fill = clamp(chf("../CONTROLS/fill"), 0.10, 0.92);
float mouth = shape == 1 ? min(neck, 0.8 * R) : R;
float t = min(chf("../CONTROLS/wall"), min(0.3 * mouth, 0.1 * H));
float b = clamp(chf("../CONTROLS/base"), t, 0.25 * H);
float over = 0.1 * t;                          // liquid goes this far into the glass

vector c[];
float rad[];
append(c, set(0.0, 0.0, 0.0));
append(rad, 0.0);
if (shape == 1)
{
    append(c, set(R, 0.0, 0.0));               append(rad, max(0.12 * R, 2.0 * t));
    append(c, set(R, 0.60 * H, 0.0));          append(rad, 0.9 * R);
    append(c, set(mouth, 0.76 * H, 0.0));      append(rad, 0.9 * R);
}
else if (shape == 2)
{
    append(c, set(0.42 * R, 0.0, 0.0));        append(rad, 0.35 * R);
    append(c, set(0.86 * R, 0.36 * H, 0.0));   append(rad, 1.5 * R);
}
else
{
    append(c, set(0.86 * R, 0.0, 0.0));        append(rad, max(0.10 * R, 2.0 * t));
}
// The lip is a half circle of radius t/2 whose top is at H and whose side is at the full width.
int nc = len(c);
vector lipmid = set(mouth - 0.5 * t, H - 0.5 * t, 0.0);
vector end = lipmid + set(0.5 * t, 0.0, 0.0);
for (int i = 0; i < 8; i++)
{
    vector up = normalize(end - c[nc-1]);
    end = lipmid + set(up.y, -up.x, 0.0) * (0.5 * t);
}
append(c, end);
append(rad, 0.0);

vector ic[];
float irad[];
inset(c, rad, t, b, ic, irad);
// A thick wall would leave the floor corner sharp: give it at least one wall of radius.
irad[1] = max(irad[1], t);
limit_arcs(c, rad);
limit_arcs(ic, irad);
// The wall is never thinner than t at a corner when the two radii differ by t at most.
for (int i = 1; i < nc; i++)
{
    if (turn_side(c, i) > 0.0) rad[i] = min(rad[i], irad[i] + t);
    else irad[i] = min(irad[i], rad[i] + t);
}

vector path[];
if (PART == 0)
{
    vector outer[];
    rounded(c, rad, outer);
    if (shape == 1)                            // the ring under a bottle's mouth
    {
        vector top = outer[len(outer)-1];
        removeindex(outer, len(outer) - 1);
        for (int k = 0; k <= 12; k++)
        {
            float u = float(k) / 12.0;
            float s = sin(u * radians(180.0));
            append(outer, set(mouth + 0.8 * t * s * s, H * lerp(0.90, 0.95, u), 0.0));
        }
        append(outer, top);
    }
    vector inner[];
    rounded(ic, irad, inner);
    for (int i = 0; i < len(outer); i++) append(path, outer[i]);
    vector side = normalize(end - lipmid);
    vector over_top = set(-side.y, side.x, 0.0);
    for (int k = 1; k < 12; k++)
    {
        float w = radians(180.0) * float(k) / 12.0;
        append(path, lipmid + (side * cos(w) + over_top * sin(w)) * (0.5 * t));
    }
    for (int i = len(inner) - 1; i >= 0; i--) append(path, inner[i]);
}
else
{
    vector lc[];
    float lrad[];
    // Same corners as the inside of the glass, moved "over" into the wall and the floor.
    inset(c, rad, t - over, b - over, lc, lrad);
    for (int i = 1; i < nc; i++) lrad[i] = max(irad[i] + turn_side(ic, i) * over, 0.0);
    vector body[];
    rounded(lc, lrad, body);
    float level = b + fill * (H - b);
    int i = 0;
    while (i < len(body))
    {
        vector at = body[i];
        if (at.y >= level) break;
        append(path, at);
        i++;
    }
    vector lo = body[i-1];
    vector hi = body[i];
    float edge = lerp(lo.x, hi.x, (level - lo.y) / (hi.y - lo.y));
    // Surface tension: the edge stands above the middle. fill is measured at the edge.
    float mw = 0.12 * edge;
    float mh = min(0.3 * mw, 0.2 * fill * (H - b));
    for (int k = 0; k <= 6; k++)
    {
        float u = 1.0 - float(k) / 6.0;
        append(path, set(edge - mw * (1.0 - u), level - mh * (1.0 - u * u), 0.0));
    }
    append(path, set(0.0, level - mh, 0.0));
}

// Drop repeats, split long straights so rows stay even, then draw it.
float longest = H / 16.0;
int pts[];
vector before = path[0];
append(pts, addpoint(0, before));
for (int i = 1; i < len(path); i++)
{
    float gap = distance(before, path[i]);
    if (gap < 1e-5 * H) continue;
    int parts = max(1, int(ceil(gap / longest)));
    for (int k = 1; k <= parts; k++)
        append(pts, addpoint(0, lerp(before, path[i], float(k) / float(parts))));
    before = path[i];
}
addprim(0, "polyline", pts);
setdetailattrib(0, "used_wall", t);
setdetailattrib(0, "used_base", b);
setdetailattrib(0, "used_overlap", over);
"""


#: Groups the points of faces whose every edge is under a share of the bevel. Run over primitives.
TINY_FACES = """\
int pts[] = primpoints(0, @primnum);
float longest = 0;
for (int i = 0; i < len(pts); i++) {
    vector a = point(0, "P", pts[i]);
    vector b = point(0, "P", pts[(i + 1) %% len(pts)]);
    longest = max(longest, distance(a, b));
}
if (longest < %g * chf("../CONTROLS/bevel_size"))
    for (int i = 0; i < len(pts); i++) setpointgroup(0, "tiny", pts[i], 1);
"""
