from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tdflowmcp import approvals
from tdflowmcp.engine import Engine
from tdflowmcp.grouped_mutation import APPLY_LAYOUT, UNDO_LAYOUT
from tdflowmcp.identity import Identity
from tdflowmcp.network_layout import measure, propose
from tdflowmcp.policy import Policy
from tdflowmcp.store import Store
from tdflowmcp.tools import core_registry
from tests.unit.test_topology import GraphAdapter, PARENT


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


MOVED = PARENT + "/moved"
PLAN = {"nodes": [{"path": MOVED, "before": [10, 20], "after": [0, 0]}], "preview_sha256": "f" * 64}
WRITE = {"path": PARENT, "direction": "horizontal", "nodes": [MOVED], "expected_sha256": PLAN["preview_sha256"]}


class LayoutAdapter(GraphAdapter):
    def __init__(self):
        super().__init__()
        self.layout = self
        self.membership = [PARENT, MOVED]

    def layout_scope(self, path, readable):
        return list(self.membership)

    def layout_view(self, args, readable):
        return PLAN

    def apply(self, before, moves, label, stack):
        return {"layout_path": PARENT, "layout_before": "a" * 64, "layout_after": "b" * 64,
                "layout_moved_paths": [MOVED], "stack": [label, *stack]}


class LayoutGroupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.store = Store(str(Path(temporary.name) / "audit")).open()
        self.addCleanup(self.store.close)
        identity = Identity(self.store)
        _, token = identity.create_agent("Disposable layout", "builder", [PARENT + "/**"])
        self.token = identity.authenticate(token)
        policy = Policy("/project1")
        policy.approvals = True
        self.adapter = LayoutAdapter()
        self.engine = Engine(self.store, identity, policy, core_registry(), self.adapter,
                             (APPLY_LAYOUT, UNDO_LAYOUT), lambda: False)

    def call(self, tool, args):
        return self.engine.call(self.token, tool, args)["structuredContent"]

    def approve(self):
        request = self.call(APPLY_LAYOUT, WRITE)
        self.assertEqual(request["code"], "APPROVAL_REQUIRED")
        row = self.store.approval_get(request["approval_id"])
        _, sha = approvals.checked_review(row)
        self.assertTrue(self.store.approval_decide(row["id"], "approved", shown_review_sha=sha)["ok"])

    def test_unselected_membership_change_after_intent_refuses_dispatch(self):
        self.approve()
        append = self.store.append

        def owner_edit(kind, **fields):
            seq = append(kind, **fields)
            if kind == "intent" and (fields.get("detail") or {}).get("group_step"):
                self.adapter.membership.append(PARENT + "/unselected")
            return seq

        with patch.object(self.store, "append", side_effect=owner_edit), patch.object(self.adapter, "apply") as apply:
            result = self.call(APPLY_LAYOUT, WRITE)
        self.assertEqual((result["status"], result["error_code"]), ("stopped", "PRECONDITION_CHANGED"))
        apply.assert_not_called()

    def test_incomplete_durable_inverse_refuses_native_undo(self):
        self.approve()
        apply = self.adapter.apply

        def incomplete(*args):
            result = apply(*args)
            del result["layout_before"]
            return result

        with patch.object(self.adapter, "apply", side_effect=incomplete):
            result = self.call(APPLY_LAYOUT, WRITE)
        with patch.object(self.adapter, "undo") as undo:
            recovered = self.call(UNDO_LAYOUT, {"group_audit_seq": result["group_audit_seq"]})
        self.assertEqual(recovered["code"], "UNDO_CONFLICT")
        undo.assert_not_called()
