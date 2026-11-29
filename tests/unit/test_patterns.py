from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tdflowmcp import approvals
from tdflowmcp.engine import Engine, ToolFailure
from tdflowmcp.grouped_mutation import INSTANTIATE, UNDO_TEMPLATE
from tdflowmcp.identity import Identity
from tdflowmcp.patterns import PATTERN_DEFAULTS
from tdflowmcp.policy import Policy
from tdflowmcp.store import Store
from tdflowmcp.templates import compile_template
from tdflowmcp.tools import core_registry
from tests.unit.test_templates import TemplateAdapter
from tests.unit.test_topology import PARENT


TOP = {"parent": PARENT, "name": "pattern", "recipe": "top_split_recombine", "version": 1}
SOP = dict(TOP, recipe="sop_transform_chain")


class PatternCompilerTests(unittest.TestCase):
    def test_fixed_default_and_configurable_default_have_same_exact_graph(self):
        for args in (TOP, SOP):
            with self.subTest(recipe=args["recipe"]):
                fixed, review = compile_template(args)
                compiled, configurable = compile_template(dict(args, version=2))
                self.assertEqual(fixed, compiled)
                self.assertEqual(review["parameters"], configurable["parameters"])
                self.assertEqual(review["layout"]["overlap_pairs"], 0)
                self.assertEqual(len(review["outputs"]), 1)

    def test_three_branches_bind_all_wires_opacities_and_positions(self):
        args = dict(TOP, version=2, direction="vertical", parameters={"branch_opacities": [.5, .25, .75]})
        steps, preview = compile_template(args)
        create = {step["path"].rsplit("/", 1)[-1]: step for step in steps if step["kind"] == "create"}
        self.assertEqual(len(steps), 20)
        self.assertEqual({create[f"branch{i}"]["y"] for i in range(1, 4)}, {-170})
        self.assertEqual(len({create[f"branch{i}"]["x"] for i in range(1, 4)}), 3)
        self.assertEqual(preview["parameters"], args["parameters"])
        self.assertEqual(preview["outputs"], [{"name": "color", "path": PARENT + "/pattern/output", "index": 0, "family": "TOP"}])
        merges = [(step["src"].rsplit("/", 1)[-1], step["dst"].rsplit("/", 1)[-1], step["dst_index"])
                  for step in steps if step["kind"] == "wire" and "/merge" in step["dst"]]
        self.assertEqual(merges, [("branch1", "merge2", 0), ("branch2", "merge2", 1),
                                  ("merge2", "merge3", 0), ("branch3", "merge3", 1)])

    def test_repeat_bounds_and_factory_values(self):
        steps, review = compile_template(dict(SOP, version=2, parameters={"stages": 4, "translate_x": .5}))
        self.assertEqual(len(steps), 16)
        controls = [row["value"] for row in review["controls"]]
        self.assertEqual(controls, [.5] * 4)
        writes, preview = compile_template(dict(SOP, version=2, parameters={"stages": 1, "translate_x": 0}))
        self.assertFalse(any(step["kind"] == "configure" for step in writes))
        self.assertEqual(preview["controls"][0]["value"], 0.0)
        for invalid in (dict(TOP, direction="vertical"), dict(TOP, version=2, parameters={"stages": 2}),
                        dict(TOP, version=2, parameters={"branch_opacities": [0, .25, .5, 1]}),
                        dict(SOP, version=2, parameters={"stages": 5}),
                        dict(SOP, version=2, parameters={"translate_x": "me.time.rate"})):
            with self.subTest(args=invalid), self.assertRaises(ToolFailure) as caught:
                compile_template(invalid)
            self.assertEqual(caught.exception.code, "INVALID_ARGS")


class PatternAdapter(TemplateAdapter):
    defaults = PATTERN_DEFAULTS
    profile = "pattern"


class PatternGroupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(str(Path(tmp.name) / "audit")).open()
        self.addCleanup(self.store.close)
        identity = Identity(self.store)
        _, token = identity.create_agent("Pattern evaluation", "builder", [PARENT + "/**"])
        self.token = identity.authenticate(token)
        policy = Policy("/project1")
        policy.approvals = True
        self.adapter = PatternAdapter()
        self.engine = Engine(self.store, identity, policy, core_registry(), self.adapter,
                             (INSTANTIATE, UNDO_TEMPLATE), lambda: False)

    def call(self, name, args):
        return self.engine.call(self.token, name, args)["structuredContent"]

    def test_pattern_and_template_enrollment_are_distinct(self):
        with patch.object(self.adapter, "profile", "template"):
            self.assertEqual(self.call(INSTANTIATE, dict(TOP, parent="/project1/outside"))["code"], "DENIED")
            self.assertEqual(self.call(INSTANTIATE, TOP)["code"], "GROUP_INELIGIBLE")
        legacy = dict(TOP, recipe="top_color_treatment")
        self.assertEqual(self.call(INSTANTIATE, legacy)["code"], "GROUP_INELIGIBLE")
        self.assertEqual(self.adapter.lookups, 0)

    def test_configurable_plan_binds_review_and_reuses_exact_recovery(self):
        args = dict(SOP, version=2, parameters={"stages": 4, "translate_x": .5})
        steps, expected = compile_template(args)
        pending = self.call(INSTANTIATE, args)
        self.assertEqual(pending["code"], "APPROVAL_REQUIRED")
        review, sha = approvals.checked_review(self.store.approval_get(pending["approval_id"]))
        self.assertEqual(review["steps"], steps)
        self.assertEqual(review["parameters"], expected["parameters"])
        self.assertTrue(self.store.approval_decide(pending["approval_id"], "approved", shown_review_sha=sha)["ok"])
        different = dict(args, parameters={"stages": 3, "translate_x": .5})
        self.assertEqual(self.call(INSTANTIATE, different)["code"], "APPROVAL_REQUIRED")
        self.assertFalse(self.adapter.state["nodes"])
        result = self.call(INSTANTIATE, args)
        self.assertTrue(result["verified"])
        self.assertEqual(result["instance"]["outputs"], expected["outputs"])
        self.assertEqual(len(result["completed_audit_sequences"]), 16)
        undone = self.call(UNDO_TEMPLATE, {"group_audit_seq": result["group_audit_seq"]})
        self.assertTrue(undone["verified"])
        self.assertEqual(self.adapter.inverse_order, list(reversed(result["completed_audit_sequences"])))
        self.assertFalse(self.adapter.state["nodes"])
