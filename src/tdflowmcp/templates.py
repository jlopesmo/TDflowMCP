"""Versioned stock recipes for one independently enrolled disposable component."""
from tdflowmcp.engine import ToolFailure
from tdflowmcp.grouped_mutation import INSTANTIATE
from tdflowmcp.network_layout import propose
from tdflowmcp.patterns import PATTERNS, PATTERN_DEFAULTS, PATTERN_INPUT_COUNTS, PATTERN_MAX_INNER_OPERATIONS, PATTERN_SIZE, pattern_recipe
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


def compile_template(args):
    key = args["recipe"], args["version"]
    pattern = key[0] in PATTERNS
    recipe = pattern_recipe(args) if pattern else RECIPES.get(key)
    if recipe is None:
        raise ToolFailure("TEMPLATE_VERSION", "Use a supported recipe and its exact version.")
    if not pattern and ("parameters" in args or "direction" in args):
        raise ToolFailure("INVALID_ARGS", "This stock template uses its versioned defaults.")
    parent, name = args["parent"], args["name"]
    instance = parent + "/" + name
    steps = compile_plan({"parent": parent, "nodes": [{"name": name, "type": "baseCOMP"}]})
    values = {node["name"]: node.get("values", {}) for node in recipe["nodes"]}
    defaults = PATTERN_DEFAULTS if pattern else TEMPLATE_DEFAULTS
    nodes = recipe["nodes"]
    if pattern:
        nodes = [dict(node, values={parameter: value for parameter, value in values[node["name"]].items()
                                    if value != defaults[node["type"]][parameter]}) for node in nodes]
    inner = compile_plan({"parent": instance, "nodes": nodes,
                          "wires": [dict(src=src, src_index=si, dst=dst, dst_index=di)
                                    for src, si, dst, di in recipe["wires"]]},
                         input_counts=PATTERN_INPUT_COUNTS if pattern else TEMPLATE_INPUT_COUNTS,
                         config_defaults=defaults, max_operations=PATTERN_MAX_INNER_OPERATIONS if pattern else 12)
    preview = {"scope": "empty disposable template evaluation network", "recipe": key[0], "version": key[1],
                   "instance_path": instance, "inputs": [],
                   "outputs": [dict(name=label, path=instance + "/" + node, index=index, family=family)
                               for label, node, index, family in recipe["outputs"]],
                   "controls": [dict(name=label, path=instance + "/" + node, parameter=parameter,
                                     value=values[node][parameter]) for label, node, parameter in recipe["controls"]]}
    if pattern:
        width, height = PATTERN_SIZE
        boxes = {node["name"]: dict(x=0, y=0, width=width, height=height) for node in nodes}
        wires = [(src, dst) for src, _, dst, _ in recipe["wires"]]
        layout = propose(boxes, wires, recipe["direction"], set())
        positions = {instance + "/" + row["path"]: row["after"] for row in layout["nodes"]}
        for step in inner:
            if step["kind"] == "create":
                step["x"], step["y"] = positions[step["path"]]
        preview.update(scope="empty disposable pattern evaluation network", parameters=recipe["parameters"],
                       direction=recipe["direction"], layout=layout["after"])
    return steps + inner, preview


class TemplateGroup(TopologyGroup):
    write_tool = INSTANTIATE
    _pattern_recipe = None
    approval_reason = "disposable template instantiation requires review of the exact version, controls and ordered plan"

    @property
    def defaults(self):
        return PATTERN_DEFAULTS if self._pattern_recipe else TEMPLATE_DEFAULTS

    def _native_for(self, parent):
        return self.adapter.template_native(parent)

    def _snapshot(self, parent, paths=()):
        native = self._native_for(parent)
        # Group planning authorizes the plan before resolving the enrolled profile.
        if native.pattern != self._pattern_recipe:
            raise ToolFailure("GROUP_INELIGIBLE", "Use the enrolled disposable component for this recipe family.")
        return native.snapshot(parent, paths)

    def _compile(self, args):
        steps, preview = compile_template(args)
        self._pattern_recipe = args["recipe"] in PATTERNS
        return steps, preview

    def _verification(self, preview, state):
        path = preview["instance_path"]
        return {"path": path, "id": state["nodes"][path]["id"],
                **{key: preview[key] for key in ("recipe", "version", "inputs", "outputs", "controls",
                                                 "parameters", "direction", "layout") if key in preview}}
