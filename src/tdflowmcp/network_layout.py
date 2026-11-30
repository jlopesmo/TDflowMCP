"""Deterministic layout and measurement for bounded, authorized network snapshots."""
from collections import defaultdict
from itertools import combinations

MAX_NODES = 24
MAX_EDGES = 128
MAX_COORDINATE = 1_000_000
MAX_SIZE = 4096
GAP = 80


def _reachable(start, neighbors):
    pending, found = [start], {start}
    while pending:
        node = pending.pop()
        new = neighbors[node] - found
        pending.extend(new)
        found.update(new)
    return found


def _components(neighbors):
    pending = set(neighbors)
    while pending:
        component = _reachable(min(pending), neighbors)
        yield sorted(component)
        pending.difference_update(component)


def _layers(component, incoming, outgoing):
    reachable = {node: _reachable(node, outgoing) for node in component}
    # A cycle is kept together in one layer. Its representative is independent of input order.
    representative = {node: min(other for other in reachable[node] if node in reachable[other])
                      for node in component}
    parents = {rep: set() for rep in representative.values()}
    for node, rep in representative.items():
        parents[rep].update(representative[src] for src in incoming[node] if representative[src] != rep)
    ranks = {}
    while parents:
        ready = sorted(rep for rep, deps in parents.items() if deps <= ranks.keys())
        for rep in ready:
            ranks[rep] = max((ranks[src] + 1 for src in parents.pop(rep)), default=0)
    layers = defaultdict(list)
    for node in component:
        layers[ranks[representative[node]]].append(node)
    return layers


def _overlap(left, right, gap=0):
    x, y, w, h = left
    a, b, c, d = right
    return x < a + c + gap and a < x + w + gap and y < b + d + gap and b < y + h + gap


def _box(node, position):
    return *position, node["width"], node["height"]


def _cross(a, b, c):
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _crosses(a, b, c, d):
    return _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0


def measure(nodes, wires, positions):
    boxes = {path: _box(node, positions[path]) for path, node in nodes.items()}
    centers = {path: (2 * x + w, 2 * y + h) for path, (x, y, w, h) in boxes.items()}
    edges = sorted({(a, b) for a, b in wires if a != b})
    crosses = sum(_crosses(centers[a], centers[b], centers[c], centers[d])
                  for (a, b), (c, d) in combinations(edges, 2) if len({a, b, c, d}) == 4)
    if not boxes:
        return {"overlap_pairs": 0, "wire_crossings": 0, "width": 0, "height": 0, "area": 0}
    width = max(x + w for x, _, w, _ in boxes.values()) - min(x for x, _, _, _ in boxes.values())
    height = max(y + h for _, y, _, h in boxes.values()) - min(y for _, y, _, _ in boxes.values())
    return {"overlap_pairs": sum(_overlap(a, b) for a, b in combinations(boxes.values(), 2)),
            "wire_crossings": crosses, "width": width, "height": height, "area": width * height}


def propose(nodes, wires, direction, anchors):
    """Use integer coordinates, absolute origin, stable paths and fixed anchor positions."""
    before = {path: (node["x"], node["y"]) for path, node in sorted(nodes.items())}
    after = {path: before[path] for path in sorted(anchors)}
    occupied = [_box(nodes[path], after[path]) for path in after]
    incoming = {path: set() for path in nodes}
    outgoing = {path: set() for path in nodes}
    for src, dst in wires:
        incoming[dst].add(src)
        outgoing[src].add(dst)
    neighborhood = {path: incoming[path] | outgoing[path] for path in nodes}
    vertical = direction == "vertical"
    wide = max((node["width"] for node in nodes.values()), default=0) + GAP
    tall = max((node["height"] for node in nodes.values()), default=0) + GAP
    flow_step, cross_step = (tall, wide) if vertical else (wide, tall)
    offset = 0
    for component in _components(neighborhood):
        layers = _layers(component, incoming, outgoing)
        cross_indices = {}
        reference = next((path for path in component if path in anchors), None)
        flow_origin, cross_origin = 0, offset
        if reference is not None:
            x, y = before[reference]
            rank = next(rank for rank, paths in layers.items() if reference in paths)
            flow_origin, cross_origin = (-y, x) if vertical else (x, -y)
            flow_origin -= rank * flow_step
        for rank, paths in sorted(layers.items()):
            flow = flow_origin + rank * flow_step

            def order(path):
                parents = [cross_indices[peer] for peer in incoming[path] if peer in cross_indices]
                return (sum(parents) / len(parents) if parents else 0, path)

            for index, path in enumerate(sorted(paths, key=order)):
                cross = cross_origin + index * cross_step
                if path in anchors:
                    cross_indices[path] = before[path][0] if vertical else -before[path][1]
                    continue
                while True:
                    pos = (cross, -flow) if vertical else (flow, -cross)
                    box = _box(nodes[path], pos)
                    if all(not _overlap(box, prior, GAP // 2) for prior in occupied):
                        break
                    cross += cross_step
                after[path] = pos
                occupied.append(box)
                cross_indices[path] = cross
        offset = max(offset, max(cross_indices.values()) + 2 * cross_step)
    return {"nodes": [{"path": path, "before": list(before[path]), "after": list(after[path]),
                       "size": [nodes[path]["width"], nodes[path]["height"]], "fixed": path in anchors}
                      for path in before],
            "before": measure(nodes, wires, before), "after": measure(nodes, wires, after),
            "moved": sum(before[path] != after[path] for path in before),
            "displacement": sum(abs(x - a) + abs(y - b) for path, (x, y) in before.items() for a, b in [after[path]])}
