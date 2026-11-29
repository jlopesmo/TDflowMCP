import unittest

from tdflowmcp.network_layout import measure, propose


def node(x, y):
    return {"x": x, "y": y, "width": 100, "height": 80}


def positions(plan):
    return {row["path"]: tuple(row["after"]) for row in plan["nodes"]}


class NetworkLayoutTests(unittest.TestCase):
    def test_chain_aligns_in_both_directions_without_overlap(self):
        nodes = {path: node(5, 5) for path in ("out", "middle", "in")}
        edges = [("in", "middle"), ("middle", "out")]
        for direction in ("horizontal", "vertical"):
            with self.subTest(direction=direction):
                plan = propose(nodes, edges, direction, set())
                result = positions(plan)
                self.assertEqual(plan["before"]["overlap_pairs"], 3)
                self.assertEqual(plan["after"]["overlap_pairs"], 0)
                if direction == "horizontal":
                    self.assertEqual(result, {"in": (0, 0), "middle": (180, 0), "out": (360, 0)})
                else:
                    self.assertEqual(result, {"in": (0, 0), "middle": (0, -160), "out": (0, -320)})

    def test_split_and_merge_reduce_crossings_and_footprint(self):
        nodes = {"source": node(0, 0), "a": node(300, 0), "b": node(300, 800),
                 "c": node(600, 800), "d": node(600, 0), "output": node(1000, 0)}
        edges = [("source", "a"), ("source", "b"), ("a", "c"), ("b", "d"), ("c", "output"), ("d", "output")]
        plan = propose(nodes, edges, "horizontal", set())
        self.assertEqual(plan["before"]["wire_crossings"], 1)
        self.assertEqual(plan["after"]["wire_crossings"], 0)
        self.assertLess(plan["after"]["area"], plan["before"]["area"])
        self.assertEqual(plan["after"]["overlap_pairs"], 0)

    def test_cycles_disconnected_components_and_anchors_are_stable(self):
        nodes = {"a": node(130, 330), "b": node(20, 20), "c": node(30, 30), "d": node(330, 330),
                 "isolated": node(40, 40), "self": node(40, 40)}
        edges = [("a", "b"), ("b", "c"), ("c", "a"), ("b", "d"), ("self", "self")]
        anchors = {"a", "d"}
        for direction in ("horizontal", "vertical"):
            with self.subTest(direction=direction):
                plan = propose(nodes, edges, direction, anchors)
                result = positions(plan)
                self.assertEqual(result["a"], (130, 330))
                self.assertEqual(result["d"], (330, 330))
                self.assertEqual(plan["after"]["overlap_pairs"], 0)
                self.assertEqual(plan, propose(dict(reversed(list(nodes.items()))), list(reversed(edges)), direction, anchors))
                rerun = propose({path: node(*xy) for path, xy in result.items()}, edges, direction, anchors)
                self.assertEqual(rerun["moved"], 0)
                self.assertEqual(rerun["displacement"], 0)

    def test_empty_and_shared_endpoints_have_predictable_metrics(self):
        self.assertFalse(propose({}, [], "horizontal", set())["nodes"])
        nodes = {"source": node(0, 0), "a": node(200, 0), "b": node(200, 100)}
        wires = [("source", "a"), ("source", "b"), ("source", "b")]
        self.assertEqual(measure(nodes, wires, {path: (n["x"], n["y"]) for path, n in nodes.items()})["wire_crossings"], 0)
