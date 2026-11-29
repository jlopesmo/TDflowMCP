from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tdflowmcp import approvals, capabilities
from tdflowmcp.engine import Engine, ToolFailure
from tdflowmcp.grouped_mutation import INSTANTIATE, UNDO_TEMPLATE, UNDO_TOPOLOGY
from tdflowmcp.identity import Identity
from tdflowmcp.policy import Policy
from tdflowmcp.store import Store
from tdflowmcp.templates import RECIPES, TEMPLATE_DEFAULTS, TemplateGroup, compile_template
from tdflowmcp.tools import core_registry
from tests.unit.test_topology import GraphAdapter, PARENT


TOP = {"parent": PARENT, "name": "instance", "recipe": "top_color_treatment", "version": 1}
CHOP = dict(TOP, recipe="chop_signal_control")


class TemplateAdapter(GraphAdapter):
    defaults = TEMPLATE_DEFAULTS
    profile = "template"

    def __init__(self):
        super().__init__()
        self.templates = self
        self.state["template"] = True

    def template_native(self, parent):
        return self

    def snapshot(self, parent, paths):
        state = super().snapshot(parent)
        if set(state["nodes"]) != set(paths):
            raise ToolFailure("GROUP_INELIGIBLE", "Unexpected operators")
        return state


class TemplateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name) / "audit")).open()
        self.addCleanup(self.store.close)
        self.identity = Identity(self.store)
        _, token = self.identity.create_agent("Template evaluation", "builder", [PARENT + "/**"])
        self.token = self.identity.authenticate(token)
        self.policy = Policy("/project1")
        self.policy.approvals = True
        self.adapter = TemplateAdapter()
        self.engine = Engine(self.store, self.identity, self.policy, core_registry(), self.adapter,
                             (INSTANTIATE, UNDO_TEMPLATE, UNDO_TOPOLOGY, "tdflow_undo"), lambda: False)

    def call(self, name=INSTANTIATE, args=TOP, token=None):
        return self.engine.call(token or self.token, name, args)["structuredContent"]

    def approve(self, args):
        pending = self.call(args=args)
        self.assertEqual(pending["code"], "APPROVAL_REQUIRED")
        row = self.store.approval_get(pending["approval_id"])
        review, sha = approvals.checked_review(row)
        steps, proposed = compile_template(args)
        self.assertEqual(review["steps"], steps)
        self.assertEqual(review["parent_id"], self.adapter.state["parent_id"])
        for key, value in proposed.items():
            self.assertEqual(review[key], value)
        self.assertEqual(self.adapter.state["nodes"], {})
        self.assertTrue(self.store.approval_decide(row["id"], "approved", shown_review_sha=sha)["ok"])
        return row["id"]

    def test_versioned_exact_plan_round_trip_for_each_recipe(self):
        for args in (TOP, CHOP):
            with self.subTest(recipe=args["recipe"]):
                approval = self.approve(args)
                result = self.call(args=args)
                self.assertTrue(result["verified"])
                instance = result["instance"]
                self.assertEqual(instance["recipe"], args["recipe"])
                self.assertEqual(instance["inputs"], [])
                self.assertEqual(instance["id"], self.adapter.state["nodes"][instance["path"]]["id"])
                for control in instance["controls"]:
                    self.assertEqual(self.adapter.state["nodes"][control["path"]]["values"][control["parameter"]],
                                     control["value"])
                seqs = result["completed_audit_sequences"]
                self.assertEqual(len(seqs), 8)
                for seq in seqs:
                    self.assertEqual(self.store.events("seq=?", (seq,))[0]["approval_id"], approval)
                undo = {"group_audit_seq": result["group_audit_seq"]}
                self.assertEqual(self.call(UNDO_TOPOLOGY, undo)["code"], "UNDO_CONFLICT")
                self.assertTrue(self.call(UNDO_TEMPLATE, undo)["verified"])
                self.assertEqual(self.adapter.inverse_order[-8:], list(reversed(seqs)))
                self.assertEqual(self.adapter.state["nodes"], {})

    def test_modified_recipe_refuses_stale_review(self):
        self.approve(TOP)
        key = TOP["recipe"], TOP["version"]
        updated = deepcopy(RECIPES[key])
        updated["nodes"][0]["values"]["colorr"] = .375
        with patch.dict(RECIPES, {key: updated}):
            self.assertEqual(self.call()["code"], "APPROVAL_TARGETS_CHANGED")
        self.assertEqual(self.adapter.state["nodes"], {})

    def test_invalid_recipe_or_insufficient_scope_never_peeks(self):
        self.assertEqual(self.call(args=dict(TOP, version=2))["code"], "TEMPLATE_VERSION")
        self.assertEqual(self.call(args=dict(TOP, recipe="scriptTOP"))["code"], "INVALID_ARGS")
        self.assertEqual(self.call(args=dict(TOP, parent="/project1/outside"))["code"], "DENIED")
        _, token = self.identity.create_agent("Read only", "observer", [PARENT + "/**"])
        self.assertEqual(self.call(token=self.identity.authenticate(token))["code"], "DENIED")
        self.assertEqual(self.adapter.lookups, 0)

    def test_occupied_target_refuses_without_approval(self):
        self.adapter.state["nodes"][PARENT + "/instance"] = {}
        self.assertEqual(self.call()["code"], "GROUP_INELIGIBLE")
        self.assertEqual(self.adapter.state["nodes"], {PARENT + "/instance": {}})

    def test_known_partial_recovers_completed_prefix(self):
        self.approve(CHOP)
        resolve = self.adapter.resolve

        def stop(step):
            if step["kind"] == "wire":
                raise ToolFailure("FIXTURE_STOP", "Stop before wiring")
            return resolve(step)

        with patch.object(self.adapter, "resolve", side_effect=stop):
            result = self.call(args=CHOP)
        self.assertEqual((result["status"], result["failed_step"], result["error_code"]), ("partial", 7, "FIXTURE_STOP"))
        self.assertNotIn("instance", result)
        self.assertTrue(self.call(UNDO_TEMPLATE, {"group_audit_seq": result["group_audit_seq"]})["verified"])
        self.assertEqual(self.adapter.inverse_order, list(reversed(result["completed_audit_sequences"])))

    def test_hidden_without_launch_opt_in_and_final_delivery_check(self):
        hidden = {row.id for row in capabilities._visible_catalog({"active": ()})}
        visible = {row.id for row in capabilities._visible_catalog({"active": (INSTANTIATE, UNDO_TEMPLATE)})}
        self.assertFalse({"instantiate_template", "undo_template"} & hidden)
        self.assertTrue({"instantiate_template", "undo_template"} <= visible)
        delivery = self.engine.delivery_check(self.token, INSTANTIATE, TOP)
        self.assertIsNone(delivery())
        self.identity.revoke(self.token)
        self.assertEqual(delivery(), (401, "UNAUTHENTICATED"))

    def test_verification_error_closes_group_and_quarantines(self):
        self.approve(TOP)
        with patch.object(TemplateGroup, "_verification", side_effect=RuntimeError("could not construct receipt")):
            result = self.call()
        self.assertEqual(result["code"], "OUTCOME_UNKNOWN")
        record = self.store.events("seq=?", (result["audit_seq"],))[0]
        self.assertEqual((record["tool"], record["kind"], record["outcome"]), (INSTANTIATE, "outcome", "unknown"))
        detail = json.loads(record["detail"])
        self.assertEqual((detail["remaining"], detail["failed_step"], len(detail["completed"])), (0, None, 8))
        self.assertTrue(self.engine.audit_failed)
        self.engine.audit_failed = False
        self.assertEqual(self.call()["code"], "GROUP_OUTCOME_UNKNOWN")
