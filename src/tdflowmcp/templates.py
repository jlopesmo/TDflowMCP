"""Versioned stock recipes for one independently enrolled disposable component."""
from tdflowmcp.engine import ToolFailure
from tdflowmcp.grouped_mutation import INSTANTIATE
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
    recipe = RECIPES.get(key)
    if recipe is None:
        raise ToolFailure("TEMPLATE_VERSION", "Use a supported recipe and its exact version.")
    parent, name = args["parent"], args["name"]
    instance = parent + "/" + name
    steps = compile_plan({"parent": parent, "nodes": [{"name": name, "type": "baseCOMP"}]})
    steps += compile_plan({"parent": instance, "nodes": recipe["nodes"],
                           "wires": [dict(src=src, src_index=si, dst=dst, dst_index=di)
                                     for src, si, dst, di in recipe["wires"]]},
                          input_counts=TEMPLATE_INPUT_COUNTS, config_defaults=TEMPLATE_DEFAULTS)
    values = {node["name"]: node.get("values", {}) for node in recipe["nodes"]}
    return steps, {"scope": "empty disposable template evaluation network", "recipe": key[0], "version": key[1],
                   "instance_path": instance, "inputs": [],
                   "outputs": [dict(name=label, path=instance + "/" + node, index=index, family=family)
                               for label, node, index, family in recipe["outputs"]],
                   "controls": [dict(name=label, path=instance + "/" + node, parameter=parameter,
                                     value=values[node][parameter]) for label, node, parameter in recipe["controls"]]}


class TemplateGroup(TopologyGroup):
    write_tool = INSTANTIATE
    defaults = TEMPLATE_DEFAULTS
    approval_reason = "disposable template instantiation requires review of the exact version, controls and ordered plan"

    @property
    def native(self):
        return self.adapter.templates

    def _snapshot(self, parent, paths=()):
        return self.native.snapshot(parent, paths)

    def _compile(self, args):
        return compile_template(args)

    def _verification(self, preview, state):
        path = preview["instance_path"]
        return {"path": path, "id": state["nodes"][path]["id"],
                **{key: preview[key] for key in ("recipe", "version", "inputs", "outputs", "controls")}}
