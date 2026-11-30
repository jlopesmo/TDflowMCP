import unittest

from tdflowmcp.engine import ToolFailure
from tdflowmcp.interfaces import INTERFACE_RECIPES, definition_state
from tdflowmcp.policy import Agent, Grant, Policy, Target
from tdflowmcp.templates import TemplateGroup, compile_template


PARENT = "/project1/interface_pilot"


def request(recipe, **kwargs):
    return {"parent": PARENT, "name": "effect", "version": 1, "recipe": recipe, **kwargs}


class InterfacePlanTests(unittest.TestCase):
    def test_reviewed_plans_keep_executable_link_outside_dispatch(self):
        for recipe, fields in INTERFACE_RECIPES.items():
            family, signal, page, control, _, default, _, _, parameter = fields
            with self.subTest(recipe=recipe):
                steps, preview = compile_template(request(recipe, direction="vertical"))
                path = PARENT + "/effect"
                self.assertEqual(len(steps), 7)
                self.assertEqual(preview["inputs"], [{"name": signal + "_in", "path": path + "/" + signal + "_in",
                                                      "index": 0, "family": family}])
                self.assertEqual(preview["outputs"][0]["index"], 0)
                self.assertEqual(steps[0]["definition"]["page"], page)
                self.assertEqual(definition_state(steps[0]["definition"])["parameters"][control]["value"], default)
                self.assertEqual(preview["control_setup"]["arguments"]["expressions"], {parameter: "parent().par." + control})
                self.assertTrue(preview["control_setup"]["requires_separate_approval"])
                self.assertFalse(any("expressions" in step for step in steps))
                self.assertEqual([s["y"] for s in steps[1:4]], [0, -170, -340])

    def test_rejects_unapproved_versions_and_custom_generation(self):
        for extra, error in (({"version": 2}, "TEMPLATE_VERSION"), ({"parameters": {}}, "INVALID_ARGS"),
                             ({"direction": "diagonal"}, "INVALID_ARGS")):
            with self.assertRaises(ToolFailure) as caught:
                compile_template(request("top_image_interface", **extra))
            self.assertEqual(caught.exception.code, error)

    def test_effects_name_parent_ports_and_custom_control_in_both_directions(self):
        steps, _ = compile_template(request("top_image_interface"))
        group = object.__new__(TemplateGroup)
        for inverse in (False, True):
            definitions = group._effects(steps[0], inverse=inverse)
            self.assertIn(("update", "stock_custom_parameters", "Opacity"), [(t.action, t.change, t.param) for t in definitions])
            for step, effect in ((steps[1], "component_input"), (steps[3], "component_output"),
                                 (steps[-1], "component_output")):
                self.assertIn(("update", step["parent"], effect),
                              [(t.action, t.path, t.change) for t in group._effects(step, inverse=inverse)])

    def test_stock_definition_retains_the_execute_grant(self):
        target = Target("update", PARENT + "/effect", change="stock_custom_parameters", param="Opacity")
        policy = Policy("/project1")
        scope = PARENT + "/**"
        editor = Agent("a", "editor", "operator", grants=[Grant(scope, frozenset({"read", "update"}))])
        self.assertFalse(policy.evaluate(editor, [target]).allow)
        editor.grants.append(Grant(scope, frozenset({"execute"})))
        self.assertTrue(policy.evaluate(editor, [target]).allow)

    def test_only_managed_port_create_effect_bypasses_the_ordinary_type_allowlist(self):
        steps, _ = compile_template(request("top_image_interface"))
        managed = object.__new__(TemplateGroup)._create_effect(steps[1])
        self.assertEqual(managed.change, "component_input")
        ordinary = Target("create", steps[1]["path"], op_type="inTOP", exists=False)
        builder = Agent("a", "builder", "builder", grants=[Grant(PARENT + "/**", frozenset({"create"}))])
        policy = Policy("/project1")
        self.assertFalse(policy.evaluate(builder, [ordinary]).allow)
        self.assertTrue(policy.evaluate(builder, [managed]).allow)
