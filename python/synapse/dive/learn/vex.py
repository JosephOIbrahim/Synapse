"""The two wrangles that evaluate a model inside Houdini.

The same sum as ``fit.Model.predict``, line for line. NOT YET COMPILED: no VEX compiler is
available where this was written (ASSUMPTIONS L01). ``network.prove`` compares the built
preview with the real branch on the PC before an artist is offered it.
"""
from __future__ import annotations

#: kernel number stored in the model file
KINDS = {"poly": 0, "gauss": 1, "inverse": 2, "cubic": 3, "plate": 4}

_SOLVE = """// How strongly each stored shape is used at the current slider values.
int d = detail(0, "d");
int n = detail(0, "n");
int k = detail(0, "k");
int terms = detail(0, "terms");
int kind = detail(0, "kind");
float gamma = detail(0, "gamma");
float centres[] = detail(0, "centres");
float weights[] = detail(0, "weights");
float powers[] = detail(0, "powers");
float poly[] = detail(0, "poly");
float lo[] = detail(0, "lo");
float hi[] = detail(0, "hi");

float x[] = array({channels});
float z[];
resize(z, d);
int outside = 0;
for (int j = 0; j < d; j++) {{
    float slack = 1e-6 * (hi[j] - lo[j]) + 2e-7 * max(abs(lo[j]), abs(hi[j]));
    if (x[j] < lo[j] - slack || x[j] > hi[j] + slack) outside = 1;
    z[j] = 2.0 * (x[j] - lo[j]) / (hi[j] - lo[j]) - 1.0;
}}

float w[];
resize(w, k);
for (int c = 0; c < k; c++) w[c] = 0.0;
for (int t = 0; t < terms; t++) {{
    float term = 1.0;
    for (int j = 0; j < d; j++)
        for (int p = 0; p < int(powers[t * d + j]); p++) term *= z[j];
    for (int c = 0; c < k; c++) w[c] += term * poly[t * k + c];
}}
if (kind > 0) {{
    for (int i = 0; i < n; i++) {{
        float r2 = 0.0;
        for (int j = 0; j < d; j++) {{
            float gap = z[j] - centres[i * d + j];
            r2 += gap * gap;
        }}
        float phi = 0.0;
        if (kind == 1) phi = exp(-gamma * r2);
        else if (kind == 2) phi = 1.0 / sqrt(1.0 + gamma * r2);
        else if (kind == 3) phi = r2 * sqrt(r2);
        else if (r2 > 0.0) phi = 0.5 * r2 * log(r2);
        for (int c = 0; c < k; c++) w[c] += phi * weights[i * k + c];
    }}
}}
f[]@synapse_w = w;
i@synapse_outside = outside;
"""

APPLY = """// Rest shape, plus the average move, plus each stored shape by its strength.
if (npoints(0) != npoints(1)) error("The rest shape and the model file do not match.");
float w[] = detail(2, "synapse_w", 0);
vector move = point(1, "mean", @ptnum);
for (int c = 0; c < len(w); c++) {
    vector shape = point(1, "b" + itoa(c), @ptnum);
    move += w[c] * shape;
}
@P += move;
"""


def solve_code(slider_names) -> str:
    """``slider_names`` are the preview's own slider parameters, one level up."""
    return _SOLVE.format(channels=", ".join(f'ch("../{n}")' for n in slider_names))
