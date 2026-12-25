"""Fewer crossed wires for Flow: a layered layout, and a count to judge it by.

``untangled`` lays a wired graph out in rows: each node sits just before what it
feeds, a row is ordered by the inputs it feeds, and a wire that passes a row gets a
lane between that row's nodes. ``tangle`` counts what an artist sees as a tangle:
pairs of wires that cross, and wires that pass behind a node they don't belong to.

Plain numbers, no ``hou``. Rects are lower-left corner and size, y up. Inside,
"flow" grows downstream and "cross" runs across it, so both directions are one
problem.
"""
from __future__ import annotations

from collections import defaultdict

from .node_placement import TILE

#: Above this many wires, counting would hold Houdini's main thread for too long.
MAX_WIRES = 120
_LANE = 0.5             # the room a passing wire gets in a row
_SWEEPS = 12
_STEPS = 11             # straight pieces a smooth wire is counted as; odd, so mirrored wires
                        # meet inside a piece and not where two join


# -- counting ---------------------------------------------------------------------

def _ports(sizes, connections, sideways):
    """(out, into): where a wire leaves and enters, from the lower-left corner.

    Most tiles have outputs below and inputs on top, spread over the tile and not
    the name beside it. *sideways* ones (materials, Copernicus) take wires on the
    left and give them on the right, input 0 highest."""
    count = defaultdict(int)
    for edge in connections:
        count[edge["to"]] = max(count[edge["to"]], edge.get("input", 0) + 1)

    def out(node):
        w, h = sizes[node]
        return (w, h / 2) if sideways else (min(w, TILE[0]) / 2, 0.0)

    def into(node, index):
        w, h = sizes[node]
        part = (index + 1) / (count[node] + 1)
        return (0.0, h * (1 - part)) if sideways else (min(w, TILE[0]) * part, h)
    return out, into


def _curve(a, b, sideways, smooth):
    if not smooth:
        return [a, b]
    pull = max(0.3, abs((b[0] - a[0]) if sideways else (b[1] - a[1])) / 2)
    c, d = (((a[0] + pull, a[1]), (b[0] - pull, b[1])) if sideways else
            ((a[0], a[1] - pull), (b[0], b[1] + pull)))
    points = []
    for step in range(_STEPS + 1):
        t = step / _STEPS
        k = ((1 - t) ** 3, 3 * t * (1 - t) ** 2, 3 * t * t * (1 - t), t ** 3)
        points.append(tuple(sum(f * p[i] for f, p in zip(k, (a, c, d, b))) for i in (0, 1)))
    return points


def _box(points):
    xs, ys = [p[0] for p in points], [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def _apart(a, b):
    return a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]


def _side(a, b, p):
    turn = (b[0] - a[0]) * (p[1] - a[1]) - (b[1] - a[1]) * (p[0] - a[0])
    return 0 if abs(turn) < 1e-9 else (1 if turn > 0 else -1)


def _cross(a, b, c, d):
    return _side(a, b, c) * _side(a, b, d) < 0 and _side(c, d, a) * _side(c, d, b) < 0


def _meet(one, two):
    """Whether two wires, as (piece, its box) lists, cross. Runs hundreds of thousands
    of times, so the boxes are compared in place."""
    for piece, (left, low, right, high) in one:
        for other, box in two:
            if (left < box[2] and box[0] < right and low < box[3] and box[1] < high
                    and _cross(*piece, *other)):
                return True
    return False


def _enters(a, b, rect):
    """Whether the piece from *a* to *b* passes inside *rect* (x0, y0, x1, y1)."""
    low, high = 0.0, 1.0
    for i in (0, 1):
        run, lo, hi = b[i] - a[i], rect[i] - a[i], rect[i + 2] - a[i]
        if abs(run) < 1e-12:
            if lo >= 0 or hi <= 0:
                return False
            continue
        near, far = sorted((lo / run, hi / run))
        low, high = max(low, near), min(high, far)
    return high - low > 1e-9


def tangle(corners, sizes, connections, *, sideways=False, smooth=True) -> tuple:
    """(pairs of wires that cross, wires passing behind another node)."""
    out, into = _ports(sizes, connections, sideways)
    wires = []
    for edge in connections:
        a, b = edge["from"], edge["to"]
        (ox, oy), (ix, iy) = out(a), into(b, edge.get("input", 0))
        points = _curve((corners[a][0] + ox, corners[a][1] + oy),
                        (corners[b][0] + ix, corners[b][1] + iy), sideways, smooth)
        wires.append((_box(points), [(piece, _box(piece)) for piece in zip(points, points[1:])], (a, b)))
    pad = 1e-6      # touching an edge is not passing behind
    rects = {n: (x + pad, y + pad, x + sizes[n][0] - pad, y + sizes[n][1] - pad)
             for n, (x, y) in corners.items()}
    behind = sum(1 for box, pieces, ends in wires for n, rect in rects.items()
                 if n not in ends and box[0] <= rect[2] and rect[0] <= box[2]
                 and box[1] <= rect[3] and rect[1] <= box[3]
                 and any(_enters(a, b, rect) for (a, b), _ in pieces))
    wires.sort(key=lambda wire: wire[0][0])
    crossed = 0
    for i, (box, pieces, ends) in enumerate(wires):
        for other, theirs, their_ends in wires[i + 1:]:
            if other[0] >= box[2]:
                break
            if ends[0] == their_ends[0] or _apart(box, other):
                continue        # wires that leave one output together don't cross
            crossed += _meet(pieces, theirs)
    return crossed, behind


# -- the layout -------------------------------------------------------------------

def _rows(order, parents, children, late):
    """{node: row}. *late* puts each node just before the first one it feeds."""
    row = {}
    for node in order:
        row[node] = max((row[p] + 1 for p in parents[node]), default=0)
    if late:
        for node in reversed(order):
            if children[node]:
                row[node] = min(row[c] for c in children[node]) - 1
    return row


def _depth_first(order, parents, children):
    """Nodes as the inputs name them, read back from each end of the graph."""
    seen, found = set(), []
    for end in [n for n in order if not children[n]]:
        stack = [end]
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            found.append(node)
            stack += reversed(parents[node])
    return found


def _crossings(rows, links):
    """Crossings between neighbouring rows, by order and port."""
    place = {n: i for row in rows for i, n in enumerate(row)}
    total = 0
    for row in rows[:-1]:
        ends = sorted((place[n], a, place[m], b) for n in row for m, a, b in links[n])
        for i, one in enumerate(ends):
            total += sum(1 for two in ends[i + 1:] if two[:2] > one[:2] and two[2:] < one[2:])
    return total


def _swap_gain(one, two, around):
    """How many crossings go when *two* moves in front of *one*, its neighbour."""
    gain = 0
    for place, links in around:
        ones = [(place[m], b) for m, _a, b in links[one]]
        for other in ((place[m], b) for m, _a, b in links[two]):
            gain += sum((mine > other) - (mine < other) for mine in ones)
    return gain


def _order_rows(rows, down, up):
    """Rows reordered for the fewest crossings a few sweeps find."""
    best, fewest = [list(r) for r in rows], _crossings(rows, down)
    for sweep in range(_SWEEPS):
        if not fewest:
            break
        downward = sweep % 2 == 0
        near = up if downward else down
        for i in (range(1, len(rows)) if downward else range(len(rows) - 2, -1, -1)):
            place = {n: k for k, n in enumerate(rows[i - 1 if downward else i + 1])}
            middle = {}
            for k, node in enumerate(rows[i]):
                at = [place[m] + b for m, _a, b in near[node]]
                middle[node] = sum(at) / len(at) if at else k
            rows[i].sort(key=middle.get)
        for i, row in enumerate(rows):      # neighbours that would rather swap
            around = [({n: k for k, n in enumerate(rows[j])}, links)
                      for j, links in ((i - 1, up), (i + 1, down)) if 0 <= j < len(rows)]
            for k in range(len(row) - 1):
                if _swap_gain(row[k], row[k + 1], around) > 0:
                    row[k], row[k + 1] = row[k + 1], row[k]
        count = _crossings(rows, down)
        if count < fewest:
            best, fewest = [list(r) for r in rows], count
    return best


def _settle(row, wanted, room):
    """Cross positions nearest *wanted* that keep the order and the room between
    neighbours: least squares, by pooling neighbours that would collide."""
    offset, blocks = 0.0, []
    for i, node in enumerate(row):
        offset += room(row[i - 1], node) if i else 0.0
        blocks.append([wanted[node][0] - offset, wanted[node][1], [(node, offset)]])
        while len(blocks) > 1 and blocks[-2][0] >= blocks[-1][0] - 1e-12:
            at, weight, members = blocks.pop()
            last = blocks[-1]
            last[0] = (last[0] * last[1] + at * weight) / (last[1] + weight)
            last[1] += weight
            last[2] += members
    return {node: at + gap for at, _w, members in blocks for node, gap in members}


def untangled(order, connections, sizes, direction, *, spacing, margin, sideways=False,
              late=True, last_input_first=False):
    """{node: lower-left (x, y)}. *order* is upstream first; every node in it has a wire.

    *last_input_first* reads a node's inputs the other way round, which suits a merge
    laid out left to right while its inputs sit on top."""
    horizontal = direction == "horizontal"
    across, along = (1, 0) if horizontal else (0, 1)
    row_step, cross_step = (spacing[1], spacing[0]) if horizontal else spacing
    out, into = _ports(sizes, connections, sideways)

    def reach(node, port):      # a port, measured across the flow from the node's low side
        return sizes[node][1] - port[1] if horizontal else port[0]

    parents, children = defaultdict(list), defaultdict(list)
    for edge in sorted(connections, key=lambda e: (e["to"], e.get("input", 0))):
        parents[edge["to"]].append(edge["from"])
        children[edge["from"]].append(edge["to"])
    row_of = _rows(order, parents, children, late)
    first = min(row_of.values())
    rows = [[] for _ in range(max(row_of.values()) - first + 1)]
    down, up = defaultdict(list), defaultdict(list)     # node -> (next node, port here, port there)
    reaches = {}                                        # (node, next node) -> (reach here, reach there)
    inputs = defaultdict(int)
    for edge in connections:
        inputs[edge["to"]] = max(inputs[edge["to"]], edge.get("input", 0))
    lanes = defaultdict(list)                           # node -> the lanes of its long wires
    for edge in connections:
        a, b, index = edge["from"], edge["to"], edge.get("input", 0)
        part = (index + 1) / (inputs[b] + 2) - 0.5
        if last_input_first:
            part = -part
        last, passed = a, range(row_of[a] + 1, row_of[b])
        for level in [*passed, None]:
            node = b if level is None else (a, b, index, level)
            there = part if level is None else 0.0
            down[last].append((node, 0.0, there))
            up[node].append((last, there, 0.0))
            reaches[last, node] = (reach(a, out(a)) if last == a else 0.0,
                                   reach(b, into(b, index)) if level is None else 0.0)
            if level is not None:
                lanes[a].append(node)
            last = node
    if last_input_first:
        parents = {n: found[::-1] for n, found in parents.items()}
    for node in _depth_first(order, defaultdict(list, parents), children):
        rows[row_of[node] - first].append(node)
        for lane in lanes[node]:
            rows[lane[3] - first].append(lane)
    rows = _order_rows(rows, down, up)

    wide = {n: sizes[n][across] if n in sizes else 0.0 for row in rows for n in row}

    def room(a, b):
        if a in sizes and b in sizes:
            return max(cross_step, wide[a] + margin[across])
        return wide[a] + _LANE

    at = {}
    for row in rows:
        at.update(_settle(row, {n: (0.0, 1.0) for n in row}, room))
    for sweep in range(4 * _SWEEPS):
        downward = sweep % 2 == 0
        for row in (rows if downward else reversed(rows)):
            wanted = {}
            for node in row:
                pulls = [at[m] + reaches[m, node][0] - reaches[m, node][1] for m, _a, _b in up[node]]
                pushes = [at[m] + reaches[node, m][1] - reaches[node, m][0] for m, _a, _b in down[node]]
                use = (pulls or pushes) if downward else (pushes or pulls)
                wanted[node] = (sum(use) / len(use), 1.0 if node in sizes else 4.0)
            at.update(_settle(row, wanted, room))

    corners, edge_at = {}, 0.0
    for row in rows:
        real = [n for n in row if n in sizes]
        extent = max(sizes[n][along] for n in real)
        for node in real:
            corners[node] = ((edge_at, -at[node] - sizes[node][1]) if horizontal else
                             (at[node], -edge_at - sizes[node][1]))
        edge_at += max(row_step, extent + margin[along])
    return corners


def stepped(order, connections, sizes, *, spacing, margin):
    """{node: lower-left (x, y)}, left to right in steps, or None where a wire would run
    back to the left. A node with several inputs sits a full row below them all, the last
    input highest and furthest right. Any less, and Houdini takes the lowest wire down, up
    and down again, across the wires above it.

    For tiles with inputs on top and outputs below: each wire drops clear of the inputs
    under it, where a plain column of inputs sends it behind them."""
    out, _into = _ports(sizes, connections, False)
    parents = defaultdict(list)
    for edge in sorted(connections, key=lambda e: (e["to"], e.get("input", 0))):
        if edge["from"] not in parents[edge["to"]]:
            parents[edge["to"]].append(edge["from"])

    def left(block): return min(x for x, _ in block.values())
    def right(block): return max(x + sizes[n][0] for n, (x, _) in block.items())
    def low(block): return min(y for _, y in block.values())
    def top(block): return max(y + sizes[n][1] for n, (_, y) in block.items())
    def moved(block, dx, dy): return {n: (x + dx, y + dy) for n, (x, y) in block.items()}

    blocks = {}                 # last node -> what is laid out behind it so far
    for node in order:
        free = [p for p in parents[node] if p in blocks]
        block = {}
        for parent in free:     # going up, each output clear of all below it
            above = blocks.pop(parent)
            if block:
                clear = right(block) + margin[0] / 2 - above[parent][0] - out(parent)[0]
                above = moved(above, max(0.0, clear), top(block) + margin[1] - low(above))
            block.update(above)
        if block:
            fed = {p: block[p] for p in parents[node] if p in block}
            x = max(right(fed) + margin[0], max(at[0] for at in fed.values()) + spacing[1])
            y = (block[free[0]][1] - sizes[node][1] if len(parents[node]) == 1 else
                 low(block) - max(spacing[0], sizes[node][1] + margin[1]))
            block[node] = (x, y)
        else:
            block[node] = (0.0, 0.0)
        blocks[node] = block
    whole = {}
    for block in blocks.values():
        down = low(whole) - margin[1] - top(block) if whole else 0.0
        whole.update(moved(block, -left(block), down))
    forward = all(whole[e["from"]][0] < whole[e["to"]][0] for e in connections)
    return whole if forward else None


# -- the best of a few --------------------------------------------------------------

def cost(corners, sizes, connections, sideways=False) -> int:
    """What `tangle` counts, for smooth and for straight wires. A wire behind a node
    counts double: it reads as a wire of that node."""
    counts = [tangle(corners, sizes, connections, sideways=sideways, smooth=s) for s in (True, False)]
    return sum(crossed + 2 * behind for crossed, behind in counts)


def _fits(node, to, corners, sizes, direction, gap):
    """Whether *node* can slide along its row to *to* without coming near another node."""
    across = 1 if direction == "horizontal" else 0
    along = 1 - across
    low, size = corners[node][along], sizes[node]
    return not any(
        n != node and at[along] < low + size[along] and low < at[along] + sizes[n][along]
        and to < at[across] + sizes[n][across] + gap and at[across] < to + size[across] + gap
        for n, at in corners.items())


def _nudged(corners, sizes, connections, direction, gap, sideways, tries):
    """*corners* with single nodes slid along their own row, while that lowers the cost."""
    across = 1 if direction == "horizontal" else 0
    corners, least = dict(corners), cost(corners, sizes, connections, sideways)
    better = True
    while better and least and tries > 0:
        better = False
        for node in sorted(corners):
            home, w = corners[node], sizes[node]
            for step in (1, -1, 2, -2, 3, -3, 4, -4, 6, -6):
                to = home[across] + step * (w[across] + gap) / 2
                if not _fits(node, to, corners, sizes, direction, gap):
                    continue
                tries -= 1
                if tries < 0:
                    return corners, least
                corners[node] = (home[0], to) if across else (to, home[1])
                now = cost(corners, sizes, connections, sideways)
                if now < least:
                    least, home, better = now, corners[node], True
                corners[node] = home
            if not least:
                break
    return corners, least


def _straightened(corners, least, sizes, connections, direction, gap, sideways, tries):
    """*corners* with nodes slid in line with a neighbour, where that shortens the
    sideways run of its wires and the cost stays at *least* or lower."""
    across = 1 if direction == "horizontal" else 0
    out, into = _ports(sizes, connections, sideways)
    corners, wires = dict(corners), defaultdict(list)
    for edge in connections:
        a, b = edge["from"], edge["to"]
        lean = out(a)[across] - into(b, edge.get("input", 0))[across]
        wires[b].append((a, lean))
        wires[a].append((b, -lean))

    def run(node, at):
        return sum(abs(corners[m][across] + lean - at) for m, lean in wires[node])

    for node in sorted(corners) * 2:
        home = corners[node]
        spots = sorted((run(node, to), to) for to in
                       {round(corners[m][across] + lean, 6) for m, lean in wires[node]})
        for length, to in spots:
            if length > run(node, home[across]) - 1e-3:
                break
            if not _fits(node, to, corners, sizes, direction, gap):
                continue
            tries -= 1
            if tries < 0:
                return corners
            corners[node] = (home[0], to) if across else (to, home[1])
            now = cost(corners, sizes, connections, sideways)
            if now <= least:
                least = now
                break
            corners[node] = home
    return corners


def least_tangled(today, order, connections, sizes, direction, *, spacing, margin, sideways=False,
                  total=None):
    """*today*'s corners, or a layout with a lower cost when one is found.

    The answer depends only on the graph and the sizes, so a second Flow moves
    nothing. The tries are bounded by a count, never by a clock, for the same reason;
    *total* is the wires of the whole network, whose parts share the tries."""
    least = cost(today, sizes, connections, sideways)
    if not least:
        return today
    best, tries = today, 72000 // (
        (len(connections) + 10) * ((total or len(connections)) + 10))
    gap = margin[1 if direction == "horizontal" else 0]
    layouts = [untangled(order, connections, sizes, direction, spacing=spacing, margin=margin,
                         sideways=sideways, late=late, last_input_first=other)
               for other in ((False, True) if direction == "horizontal" else (False,))
               for late in (True, False)]
    steps = None
    if direction == "horizontal" and not sideways:
        steps = stepped(order, connections, sizes, spacing=spacing, margin=margin)
        layouts.append(steps)
    in_steps = False
    layouts = sorted(filter(None, layouts), key=lambda c: cost(c, sizes, connections, sideways))
    for layout in layouts:
        found, now = _nudged(layout, sizes, connections, direction, gap, sideways, tries)
        if now < least:
            best, least, in_steps = found, now, layout is steps
        if not least:
            break
    if best is today or in_steps:       # straightening would lift a merge back up to its inputs
        return best
    return _straightened(best, least, sizes, connections, direction, gap, sideways, tries)
