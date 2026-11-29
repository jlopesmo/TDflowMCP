"""Fixed, documented component interfaces for the reviewed template compiler."""
from tdflowmcp.engine import ToolFailure
from tdflowmcp.policy import INTERFACE_PORT_TYPES


INTERFACE_INPUT_COUNTS = {kind: int(kind.startswith("out")) for kind in INTERFACE_PORT_TYPES}
INTERFACE_INPUT_COUNTS.update(levelTOP=1, mathCHOP=1, transformSOP=1)
INTERFACE_DEFAULTS = {"levelTOP": {"opacity": 1.0}, "mathCHOP": {"gain": 1.0}, "transformSOP": {"tx": 0.0}}
INTERFACE_CONTROL_STATE = {"enabled": True, "start_section": False, "clamp_min": False, "clamp_max": False,
                           "hard_range": [0.0, 1.0]}
INTERFACE_RECIPES = {
    "top_image_interface": ("TOP", "image", "Image Controls", "Opacity", "Opacity", .5,
                            "Scale the opacity of the incoming image from transparent to full strength.", "levelTOP", "opacity"),
    "chop_signal_interface": ("CHOP", "signal", "Signal Controls", "Gain", "Signal Gain", .5,
                              "Multiply every incoming channel by this gain.", "mathCHOP", "gain"),
    "sop_geometry_interface": ("SOP", "geometry", "Geometry Controls", "Offsetx", "X Offset", .25,
                               "Translate the incoming geometry along X in project units.", "transformSOP", "tx"),
}


def interface_recipe(args):
    if args["version"] != 1:
        raise ToolFailure("TEMPLATE_VERSION", "Use component interface recipe version 1.")
    if "parameters" in args:
        raise ToolFailure("INVALID_ARGS", "Use the exposed controls to operate this interface after construction.")
    direction = args.get("direction", "horizontal")
    if direction not in ("horizontal", "vertical"):
        raise ToolFailure("INVALID_ARGS", "Use horizontal or vertical interface layout.")
    family, signal, page, control, label, default, description, kind, parameter = INTERFACE_RECIPES[args["recipe"]]
    inlet, outlet = signal + "_in", signal + "_out"
    return {
        "nodes": [{"name": inlet, "type": "in" + family},
                  {"name": "process", "type": kind, "values": {parameter: default}},
                  {"name": outlet, "type": "out" + family}],
        "wires": [(inlet, 0, "process", 0), ("process", 0, outlet, 0)],
        "inputs": [(inlet, inlet, 0, family)], "outputs": [(outlet, outlet, 0, family)],
        "controls": [], "direction": direction,
        "definition": {"page": page, "definitions": [{"name": control, "type": "float", "label": label,
                       "default": default, "range": [0, 1], "description": description}]},
        "expressions": {parameter: "parent().par." + control},
    }


def definition_state(definition):
    """Describe the exact result of adding this stock definition to a fresh component."""
    rows = {item["name"]: {"type": item["type"], "label": item["label"], "default": item["default"],
                            "value": item["default"], "range": item["range"], "description": item["description"]}
            for item in definition["definitions"]}
    return {"page": definition["page"], "order": list(rows), "parameters": rows}


def port_effect(kind):
    return "component_input" if kind.startswith("in") else "component_output"
