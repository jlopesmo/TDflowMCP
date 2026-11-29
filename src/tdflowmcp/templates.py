"""Versioned stock recipes for one independently enrolled disposable component."""
from dataclasses import replace

from tdflowmcp.engine import ToolFailure
from tdflowmcp.grouped_mutation import INSTANTIATE
from tdflowmcp.interfaces import (INTERFACE_CONTROL_STATE, INTERFACE_DEFAULTS, INTERFACE_INPUT_COUNTS, INTERFACE_PORT_TYPES,
                                  INTERFACE_RECIPES, definition_state, interface_recipe, port_effect)
from tdflowmcp.network_layout import propose
from tdflowmcp.patterns import PATTERNS, PATTERN_DEFAULTS, PATTERN_INPUT_COUNTS, PATTERN_MAX_INNER_OPERATIONS, PATTERN_SIZE, pattern_recipe
from tdflowmcp.policy import Target
from tdflowmcp.topology import CONFIG_DEFAULTS, TopologyGroup, compile_plan

TEMPLATE_INPUT_COUNTS = {"baseCOMP": 0, "constantTOP": 0, "levelTOP": 1, "nullTOP": 1,
                         "constantCHOP": 0, "mathCHOP": 1, "nullCHOP": 1}
TEMPLATE_DEFAULTS = dict(CONFIG_DEFAULTS, constantCHOP={"const0value": 0.0}, mathCHOP={"gain": 1.0})

# Version keys are part of the public contract. Keep prior recipes unchanged when adding a version.
RECIPES = {
    ("top_color_treatment", 1): {
        "nodes": [
            {"name": "source", "type": "constantTOP", "values": {"colorr": .25, "colorg": .5, "colorb": .75}},
            {"name": "treatment", "type": "levelTOP", "values": {"opacity": .5}},
            {"name": "output", "type": "nullTOP"},
        ],
        "wires": [("source", 0, "treatment", 0), ("treatment", 0, "output", 0)],
        "controls": [("red", "source", "colorr"), ("green", "source", "colorg"), ("blue", "source", "colorb"),
                     ("opacity", "treatment", "opacity")],
        "outputs": [("color", "output", 0, "TOP")],
    },
    ("chop_signal_control", 1): {
        "nodes": [
            {"name": "source", "type": "constantCHOP", "values": {"const0value": .75}},
            {"name": "control", "type": "mathCHOP", "values": {"gain": .5}},
            {"name": "output", "type": "nullCHOP"},
        ],
        "wires": [("source", 0, "control", 0), ("control", 0, "output", 0)],
        "controls": [("signal", "source", "const0value"), ("gain", "control", "gain")],
        "outputs": [("signal", "output", 0, "CHOP")],
    },
}


def _recipe_profile(recipe):
    if recipe in INTERFACE_RECIPES:
        return "interface"
    return "pattern" if recipe in PATTERNS else "template"


DEFAULTS = {"interface": INTERFACE_DEFAULTS, "pattern": PATTERN_DEFAULTS, "template": TEMPLATE_DEFAULTS}
INPUT_COUNTS = {"interface": INTERFACE_INPUT_COUNTS, "pattern": PATTERN_INPUT_COUNTS, "template": TEMPLATE_INPUT_COUNTS}


def compile_template(args):
    key = args["recipe"], args["version"]
    profile = _recipe_profile(key[0])
    pattern, interface = profile == "pattern", profile == "interface"
    recipe = (pattern_recipe(args) if pattern else interface_recipe(args) if interface else RECIPES.get(key))
    if recipe is None:
        raise ToolFailure("TEMPLATE_VERSION", "Use a supported recipe and its exact version.")
    if profile == "template" and ("parameters" in args or "direction" in args):
        raise ToolFailure("INVALID_ARGS", "This stock template uses its versioned defaults.")
    parent, name = args["parent"], args["name"]
    instance = parent + "/" + name
    steps = compile_plan({"parent": parent, "nodes": [{"name": name, "type": "baseCOMP"}]})
    values = {node["name"]: node.get("values", {}) for node in recipe["nodes"]}
    defaults = DEFAULTS[profile]
    nodes = recipe["nodes"]
    if pattern:
        nodes = [dict(node, values={parameter: value for parameter, value in values[node["name"]].items()
                                    if value != defaults[node["type"]][parameter]}) for node in nodes]
    inner = compile_plan({"parent": instance, "nodes": nodes,
                          "wires": [dict(src=src, src_index=si, dst=dst, dst_index=di)
                                    for src, si, dst, di in recipe["wires"]]},
                         input_counts=INPUT_COUNTS[profile],
                         config_defaults=defaults, max_operations=PATTERN_MAX_INNER_OPERATIONS if pattern else 12)
    preview = {"scope": "empty disposable template evaluation network", "recipe": key[0], "version": key[1],
                   "instance_path": instance, "inputs": [],
                   "outputs": [dict(name=label, path=instance + "/" + node, index=index, family=family)
                               for label, node, index, family in recipe["outputs"]],
                   "controls": [dict(name=label, path=instance + "/" + node, parameter=parameter,
                                     value=values[node][parameter]) for label, node, parameter in recipe["controls"]]}
    if pattern or interface:
        width, height = PATTERN_SIZE
        boxes = {node["name"]: dict(x=0, y=0, width=width, height=height) for node in nodes}
        wires = [(src, dst) for src, _, dst, _ in recipe["wires"]]
        layout = propose(boxes, wires, recipe["direction"], set())
        positions = {instance + "/" + row["path"]: row["after"] for row in layout["nodes"]}
        for step in inner:
            if step["kind"] == "create":
                step["x"], step["y"] = positions[step["path"]]
        preview.update(scope=f"empty disposable {profile} evaluation network", direction=recipe["direction"],
                       layout=layout["after"])
    if pattern:
        preview["parameters"] = recipe["parameters"]
    if interface:
        definition = recipe["definition"]
        steps[0].update(definition=definition, control_state=INTERFACE_CONTROL_STATE)
        preview.update(inputs=[dict(name=label, path=instance + "/" + node, index=index, family=family)
                               for label, node, index, family in recipe["inputs"]],
                       controls=[dict(control, page=definition["page"]) for control in definition["definitions"]],
                       control_setup={"tool": "tdflow_set_parameters", "requires_separate_approval": True,
                                      "arguments": {"path": instance + "/process", "expressions": recipe["expressions"]}})
        outputs = {row["path"] for row in preview["outputs"]}
        for step in inner:
            if step.get("dst") in outputs:
                step["component_output"] = True
    return steps + inner, preview


class TemplateGroup(TopologyGroup):
    write_tool = INSTANTIATE
    _profile = None
    approval_reason = "disposable template instantiation requires review of the exact version, controls and ordered plan"

    @property
    def defaults(self):
        return DEFAULTS.get(self._profile, TEMPLATE_DEFAULTS)

    def _native_for(self, parent):
        return self.adapter.template_native(parent)

    def _snapshot(self, parent, paths=()):
        native = self._native_for(parent)
        # Group planning authorizes the plan before resolving the enrolled profile.
        if native.profile != self._profile:
            raise ToolFailure("GROUP_INELIGIBLE", "Use the enrolled disposable component for this recipe family.")
        return native.snapshot(parent, paths)

    def _compile(self, args):
        steps, preview = compile_template(args)
        self._profile = _recipe_profile(args["recipe"])
        return steps, preview

    def _create_effect(self, step):
        target = super()._create_effect(step)
        return replace(target, change=port_effect(target.op_type)) if target.op_type in INTERFACE_PORT_TYPES else target

    def _effects(self, step, *, inverse=False):
        targets = super()._effects(step, inverse=inverse)
        if step.get("definition"):
            path = step["path"]
            targets.extend(Target("update", path, change="stock_custom_parameters", param=row["name"])
                           for row in step["definition"]["definitions"])
        kind = step.get("type")
        if kind in INTERFACE_PORT_TYPES:
            targets.append(Target("update", step["parent"], change=port_effect(kind)))
        if step.get("component_output"):
            targets.append(Target("update", step["parent"], change="component_output"))
        return targets

    def _expected_after(self, before, after, step):
        state = super()._expected_after(before, after, step)
        if self._profile != "interface":
            return state
        if "definition" in step:
            state["definition"] = definition_state(step["definition"])
            state["control_state"] = step["control_state"]
        kind = step.get("type")
        if kind in INTERFACE_PORT_TYPES:
            direction = "inputs" if kind.startswith("in") else "outputs"
            state[direction] = [{"index": 0, "path": step["path"], "type": kind}]
        return state

    def _verification(self, preview, state):
        path = preview["instance_path"]
        return {"path": path, "id": state["nodes"][path]["id"],
                **{key: preview[key] for key in ("recipe", "version", "inputs", "outputs", "controls",
                                                 "parameters", "direction", "layout", "control_setup") if key in preview}}
