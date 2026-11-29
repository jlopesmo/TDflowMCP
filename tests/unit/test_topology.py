from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tdflowmcp import approvals
from tdflowmcp.engine import Engine, Resolution, ToolFailure
from tdflowmcp.grouped_mutation import BUILD, UNDO_TOPOLOGY
from tdflowmcp.identity import Identity
from tdflowmcp.policy import Policy, Target
from tdflowmcp.store import AuditUnavailable, Store
from tdflowmcp.tools import core_registry
from tdflowmcp.topology import CONFIG_DEFAULTS, FACTORY_FLAGS, compile_plan


PARENT = "/project1/demo"
PLAN = {"parent": PARENT, "nodes": [{"name": "plate", "type": "constantTOP"},
                                   {"name": "grade", "type": "levelTOP", "values": {"opacity": .375}}],
        "wires": [{"src": "plate", "dst": "grade", "src_index": 0, "dst_index": 0}]}


class GraphAdapter:
    defaults = CONFIG_DEFAULTS

    def __init__(self):
        self.topology = self
        self.state = {"parent": PARENT, "parent_id": 10, "parent_flags": dict(FACTORY_FLAGS), "parent_comment": "",
                      "nodes": {}, "wires": []}
        self.stack = []
        self.lookups = 0
        self.inverse_order = []

    def path_facts(self, _path):
        return "", ""

    def group_stack(self):
        return list(self.stack)

    def snapshot(self, parent):
        assert parent == PARENT
        self.lookups += 1
        return deepcopy(self.state)

    def matches(self, expected, stack):
        return self.state == expected and self.stack == stack

    def resolve(self, step):
        targets = []
        if step["kind"] == "create":
            targets.append(Target("create", step["path"], op_type=step["type"]))
        elif step["kind"] == "configure":
            targets.extend(Target("update", step["path"], change="param", param=name) for name in step["values"])
        else:
            targets.append(Target("update", step["dst"], change="wire"))
        return None, step, Resolution(targets)

    def execute(self, _tool, step, _resolution, label, _readable):
        kind = step["kind"]
        audit = {}
        if kind == "create":
            self.state["nodes"][step["path"]] = {"id": 100 + len(self.stack), "type": step["type"],
                "values": dict(self.defaults.get(step["type"], {})),
                "position": [step["x"], step["y"]], "comment": "", "flags": dict(FACTORY_FLAGS)}
        elif kind == "configure":
            node_values = self.state["nodes"][step["path"]]["values"]
            audit.update(path=step["path"], prev={name: {"value": node_values[name], "mode": "CONSTANT"}
                                                 for name in step["values"]})
            node_values.update(step["values"])
        else:
            self.state["wires"].append([step[key] for key in ("src", "src_index", "dst", "dst_index")])
            self.state["wires"].sort()
        self.stack.insert(0, label)
        if kind == "configure":
            kind = "set_params"
        return {"_audit": dict(audit, kind=kind, stack=list(self.stack), reversible="td_undo")}

    def undo(self, record, _snapshot):
        detail = record["detail"]
        assert self.matches(detail["topology_after"], detail["stack"])
        self.state = deepcopy(detail["topology_before"])
        self.stack.pop(0)
        self.inverse_order.append(record["seq"])
        return {"undone": True, "verified": self.stack == detail["group_before_stack"]}


class TopologyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name) / "audit")).open()
        self.addCleanup(self.store.close)
        self.identity = Identity(self.store)
        self.agent, token = self.identity.create_agent("Disposable topology", "operator", [PARENT + "/**"])
        self.token = self.identity.authenticate(token)
        policy = Policy("/project1")
        policy.approvals = True
        self.adapter = GraphAdapter()
        self.suspended = False
        self.engine = Engine(self.store, self.identity, policy, core_registry(), self.adapter,
                             (BUILD, UNDO_TOPOLOGY, "tdflow_undo"), lambda: self.suspended)

    def call(self, name=BUILD, args=PLAN):
        return self.engine.call(self.token, name, args)["structuredContent"]

    def approve(self, args=PLAN):
        response = self.call(args=args)
        self.assertEqual(response["code"], "APPROVAL_REQUIRED")
        row = self.store.approval_get(response["approval_id"])
        review, sha = approvals.checked_review(row)
        self.assertEqual(review["parent_id"], self.adapter.state["parent_id"])
        self.assertEqual(review["steps"], compile_plan(args))
        self.assertTrue(self.store.approval_decide(row["id"], "approved", shown_review_sha=sha)["ok"])
        return row["id"]

    def recovery(self, applied):
        return self.call(UNDO_TOPOLOGY, {"group_audit_seq": applied["group_audit_seq"]})

    def test_exact_plan_durable_children_and_inverse(self):
        approval = self.approve()
        applied = self.call()
        self.assertTrue(applied["verified"])
        seqs = applied["completed_audit_sequences"]
        self.assertEqual(len(seqs), 4)
        self.assertEqual(self.adapter.state["wires"], [[PARENT + "/plate", 0, PARENT + "/grade", 0]])
        self.assertEqual(self.call("tdflow_undo", {"expected_audit_seq": seqs[-1]})["code"], "UNDO_CONFLICT")
        rows = [self.store.events("seq=?", (seq,))[0] for seq in seqs]
        self.assertEqual([row["tool"] for row in rows], ["tdflow_create_operator", "tdflow_create_operator",
                                                        "tdflow_set_parameters", "tdflow_connect"])
        self.assertTrue(all(row["approval_id"] == approval for row in rows))
        self.assertEqual([json.loads(row["detail"])["step"] for row in rows], [1, 2, 3, 4])
        self.assertTrue(self.recovery(applied)["verified"])
        self.assertEqual(self.adapter.inverse_order, list(reversed(seqs)))
        self.assertEqual(self.adapter.state["nodes"], {})
        self.assertIn(self.call()["code"], ("APPROVAL_REQUIRED", "APPROVAL_INVALID"))

    def test_out_of_scope_denied_before_snapshot(self):
        other = dict(PLAN, parent="/project1/other")
        self.assertEqual(self.call(args=other)["code"], "DENIED")
        self.assertEqual(self.adapter.lookups, 0)

    def test_invalid_operations_never_reach_adapter(self):
        invalid_name = dict(PLAN, nodes=[{"name": "plate\n", "type": "constantTOP"}])
        self.assertEqual(self.call(args=invalid_name)["code"], "INVALID_ARGS")
        for plan in (
            dict(PLAN, nodes=[{"name": "run", "type": "scriptTOP"}]),
            dict(PLAN, nodes=[{"name": "data", "type": "tableDAT", "values": {"file": .25}}]),
            dict(PLAN, wires=[dict(PLAN["wires"][0], dst_index=1)]),
            dict(PLAN, wires=[dict(PLAN["wires"][0], src="grade", dst="plate")]),
            dict(PLAN, wires=PLAN["wires"] * 2),
        ):
            with self.subTest(plan=plan):
                self.assertEqual(self.call(args=plan)["code"], "GROUP_INELIGIBLE")
        self.assertEqual(self.adapter.lookups, 0)

    def test_stale_owner_review_refuses_before_writing(self):
        self.approve()
        self.adapter.state["parent_id"] += 1
        self.assertEqual(self.call()["code"], "APPROVAL_TARGETS_CHANGED")
        self.assertEqual(self.adapter.state["nodes"], {})

    def test_pre_dispatch_failure_has_recoverable_prefix(self):
        self.approve()
        resolve = self.adapter.resolve

        def stop(step):
            if step["kind"] == "wire":
                raise ToolFailure("FIXTURE_STOP", "Stop before native wiring")
            return resolve(step)

        with patch.object(self.adapter, "resolve", side_effect=stop):
            applied = self.call()
        self.assertEqual((applied["status"], applied["error_code"], applied["failed_step"]), ("partial", "FIXTURE_STOP", 4))
        self.assertEqual(self.adapter.state["wires"], [])
        self.assertTrue(self.recovery(applied)["verified"])

    def test_inconsistent_observation_suspends_and_quarantines(self):
        self.approve()
        execute = self.adapter.execute

        def unverified(*args):
            result = execute(*args)
            self.adapter.state["wires"].append(["unexpected", 0, PARENT + "/plate", 0])
            return result

        with patch.object(self.adapter, "execute", side_effect=unverified):
            self.assertEqual(self.call()["code"], "OUTCOME_UNKNOWN")
        self.assertTrue(self.engine.audit_failed)
        self.engine.audit_failed = False
        self.assertEqual(self.call()["code"], "GROUP_OUTCOME_UNKNOWN")

    def test_unavailable_native_preconditions_are_a_known_stop(self):
        self.approve()
        with patch.object(self.adapter, "resolve", side_effect=RuntimeError("native lookup failed")):
            result = self.call()
        self.assertEqual((result["status"], result["error_code"]), ("stopped", "PRECONDITION_CHANGED"))
        self.assertFalse(self.engine.audit_failed)
        self.assertEqual(self.adapter.state["nodes"], {})

    def test_missing_durable_child_outcome_quarantines(self):
        self.approve()
        append = self.store.append

        def fail(kind, **fields):
            if kind == "outcome" and fields.get("tool") == "tdflow_create_operator":
                raise AuditUnavailable("injected")
            return append(kind, **fields)

        with patch.object(self.store, "append", side_effect=fail):
            self.assertEqual(self.call()["code"], "OUTCOME_UNRECORDED")
        self.assertTrue(self.engine.audit_failed)
        self.assertEqual(len(self.adapter.state["nodes"]), 1)

    def test_live_conflict_stops_before_every_inverse(self):
        self.approve()
        applied = self.call()
        self.adapter.state["nodes"][PARENT + "/plate"]["comment"] = "Owner edit"
        self.assertEqual(self.recovery(applied)["code"], "UNDO_CONFLICT")
        self.assertEqual(self.adapter.inverse_order, [])

    def test_unverified_inverse_quarantines(self):
        self.approve()
        applied = self.call()
        with patch.object(self.adapter, "undo", return_value={"undone": True, "verified": False}):
            self.assertEqual(self.recovery(applied)["code"], "UNDO_UNVERIFIED")
        self.assertTrue(self.engine.audit_failed)

    def test_known_partial_recovery_resumes_without_repeating_inverse(self):
        self.approve()
        applied = self.call()
        original = self.adapter.undo

        def stop(record, snapshot):
            if record["detail"]["group_step"]["kind"] == "configure":
                raise ToolFailure("FIXTURE_STOP", "Stop before restoring the parameter")
            return original(record, snapshot)

        with patch.object(self.adapter, "undo", side_effect=stop):
            partial = self.recovery(applied)
        seqs = applied["completed_audit_sequences"]
        self.assertEqual((partial["status"], partial["unrestored_edit_sequences"]), ("partial", list(reversed(seqs[:-1]))))
        self.assertTrue(self.recovery(applied)["verified"])
        self.assertEqual(self.adapter.inverse_order, list(reversed(seqs)))

    def test_handler_delivery_rechecks_guarded_authorization(self):
        check = self.engine.delivery_check(self.token, BUILD, PLAN)
        self.assertIsNone(check())
        self.suspended = True
        self.assertEqual(check(), (503, "SUSPENDED"))
        self.suspended = False
        self.identity.revoke(self.token)
        self.assertEqual(check(), (401, "UNAUTHENTICATED"))
        self.assertIsNone(self.engine.delivery_check(self.token, "tdflow_get_operator", {}))
