"""Bounded declarative stock recipes for the existing template compiler."""
from tdflowmcp.engine import ToolFailure
from tdflowmcp.topology import CONFIG_DEFAULTS

PATTERNS = frozenset({"top_split_recombine", "sop_transform_chain"})
PATTERN_INPUT_COUNTS = {"baseCOMP": 0, "constantTOP": 0, "levelTOP": 1, "overTOP": 2, "nullTOP": 1,
                        "gridSOP": 0, "transformSOP": 1, "nullSOP": 1}
PATTERN_DEFAULTS = dict(CONFIG_DEFAULTS, transformSOP={"tx": 0.0})
PATTERN_SIZE = (130, 90)
PATTERN_MAX_NODES = 7
PATTERN_MAX_WIRES = 8
PATTERN_MAX_INNER_OPERATIONS = 19


def _scalar(value):
    return type(value) in (int, float) and 0 <= value <= 1


def _top(parameters):
    opacities = parameters.get("branch_opacities", [.5, .25])
    if (set(parameters) - {"branch_opacities"} or not isinstance(opacities, list)
            or not 2 <= len(opacities) <= 3 or any(not _scalar(value) for value in opacities)):
        raise ToolFailure("INVALID_ARGS", "TOP patterns take two or three branch opacities from 0 to 1.")
    nodes = [{"name": "source", "type": "constantTOP", "values": {"colorr": .25, "colorg": .5, "colorb": .75}}]
    controls = [("red", "source", "colorr"), ("green", "source", "colorg"), ("blue", "source", "colorb")]
    wires = []
    for index, opacity in enumerate(opacities, 1):
        branch = f"branch{index}"
        nodes.append({"name": branch, "type": "levelTOP", "values": {"opacity": float(opacity)}})
        controls.append((branch + "_opacity", branch, "opacity"))
        wires.append(("source", 0, branch, 0))
    previous = "branch1"
    for index in range(2, len(opacities) + 1):
        merge = f"merge{index}"
        nodes.append({"name": merge, "type": "overTOP"})
        wires.extend(((previous, 0, merge, 0), (f"branch{index}", 0, merge, 1)))
        previous = merge
    nodes.append({"name": "output", "type": "nullTOP"})
    wires.append((previous, 0, "output", 0))
    return {"nodes": nodes, "wires": wires, "controls": controls, "outputs": [("color", "output", 0, "TOP")],
            "parameters": {"branch_opacities": list(map(float, opacities))}}


def _sop(parameters):
    stages = parameters.get("stages", 2)
    translate_x = parameters.get("translate_x", .25)
    if (set(parameters) - {"stages", "translate_x"} or type(stages) is not int or not 1 <= stages <= 4
            or not _scalar(translate_x)):
        raise ToolFailure("INVALID_ARGS", "SOP patterns take one to four stages and a per-stage X translation from 0 to 1.")
    nodes = [{"name": "source", "type": "gridSOP"}]
    controls, wires = [], []
    previous = "source"
    for index in range(1, stages + 1):
        stage = f"stage{index}"
        nodes.append({"name": stage, "type": "transformSOP", "values": {"tx": float(translate_x)}})
        controls.append((stage + "_translate_x", stage, "tx"))
        wires.append((previous, 0, stage, 0))
        previous = stage
    nodes.append({"name": "output", "type": "nullSOP"})
    wires.append((previous, 0, "output", 0))
    return {"nodes": nodes, "wires": wires, "controls": controls, "outputs": [("geometry", "output", 0, "SOP")],
            "parameters": {"stages": stages, "translate_x": float(translate_x)}}


def pattern_recipe(args):
    version = args["version"]
    if version not in (1, 2):
        raise ToolFailure("TEMPLATE_VERSION", "Use stock pattern version 1 or configurable version 2.")
    if version == 1 and ("parameters" in args or "direction" in args):
        raise ToolFailure("INVALID_ARGS", "Fixed pattern version 1 uses its stock parameters and horizontal layout.")
    parameters = args.get("parameters", {})
    recipe = (_top if args["recipe"] == "top_split_recombine" else _sop)(parameters)
    if len(recipe["nodes"]) > PATTERN_MAX_NODES or len(recipe["wires"]) > PATTERN_MAX_WIRES:
        raise ToolFailure("GROUP_LIMIT", "The stock pattern exceeds the disposable graph bounds.")
    return dict(recipe, direction=args.get("direction", "horizontal"))
