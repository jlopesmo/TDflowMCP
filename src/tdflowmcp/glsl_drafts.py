"""Stock TouchDesigner pixel shader contracts and bounded source-only diagnostics."""
from bisect import bisect_right
from copy import deepcopy
import hashlib
import json
import re


FAMILY = "GLSL_TOP"
PROFILE = "tdflowmcp.glsl-top-static/1"
WARNING = "Offline GLSL review only. Native compilation and execution require a separate owner decision."
GUIDANCE = (
    "Use the default vertex stage and vUV.st, with 2D TOPs connected in the declared order. "
    "TouchDesigner provides sTD2DInputs. Declare the recipe uniforms and configure their values on the "
    "GLSL TOP Vectors page during a separately authorized native test. Use TDOutputSwizzle for RGBA output. "
    "TouchDesigner supplies the version directive."
)


def _input(name, index):
    return {"name": name, "index": index, "family": "TOP", "texture": "2D", "format": "RGBA"}


def _uniform(name, control, label, default, limits, description):
    return {"name": name, "type": "float", "control": control, "label": label, "default": default,
            "range": limits, "description": description}


RECIPES = {
    "color_transform": {
        "label": "Color gain and bias",
        "interface": {"inputs": [_input("image_in", 0)], "control_page": "Color Controls", "uniforms": [
            _uniform("uGain", "Gain", "RGB Gain", 1.0, [0.0, 2.0], "Multiply all three RGB channels."),
            _uniform("uBias", "Bias", "RGB Bias", 0.0, [-1.0, 1.0], "Add an offset to RGB after gain.")],
            "output": {"name": "image_out", "index": 0, "family": "TOP", "format": "RGBA",
                       "variable": "fragColor", "type": "vec4", "alpha": "preserve"}},
        "reference": {"inputs": [[0.2, 0.4, 0.6, 0.8]], "uniforms": {"uGain": 1.5, "uBias": -0.1},
                      "output": [0.2, 0.5, 0.8, 0.8]},
        "source": """layout(location = 0) out vec4 fragColor;
uniform float uGain;
uniform float uBias;

void main() {
    vec4 original = texture(sTD2DInputs[0], vUV.st);
    vec3 adjusted = clamp(original.rgb * uGain + vec3(uBias), 0.0, 1.0);
    fragColor = TDOutputSwizzle(vec4(adjusted, original.a));
}
""",
    },
    "two_input_crossfade": {
        "label": "Two-input crossfade",
        "interface": {"inputs": [_input("image_a_in", 0), _input("image_b_in", 1)],
                      "control_page": "Blend Controls", "uniforms": [
            _uniform("uMix", "Mix", "Image Mix", 0.5, [0.0, 1.0], "Blend from image A at zero to image B at one.")],
            "output": {"name": "image_out", "index": 0, "family": "TOP", "format": "RGBA",
                       "variable": "fragColor", "type": "vec4", "alpha": "interpolate"}},
        "reference": {"inputs": [[1.0, 0.0, 0.0, 1.0], [0.0, 0.0, 1.0, 0.5]], "uniforms": {"uMix": 0.25},
                      "output": [0.75, 0.0, 0.25, 0.875]},
        "source": """layout(location = 0) out vec4 fragColor;
uniform float uMix;

void main() {
    vec4 first = texture(sTD2DInputs[0], vUV.st);
    vec4 second = texture(sTD2DInputs[1], vUV.st);
    fragColor = TDOutputSwizzle(mix(first, second, clamp(uMix, 0.0, 1.0)));
}
""",
    },
}


def recipes():
    result = []
    for name, recipe in RECIPES.items():
        interface, digest = contract(name)
        result.append(dict(deepcopy(recipe), name=name, version=1, interface=interface, interface_sha256=digest))
    return result


def contract(name):
    result = dict(deepcopy(RECIPES[name]["interface"]), stage="pixel")
    canonical = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return result, hashlib.sha256(canonical).hexdigest()


# The offline profile recognizes GLSL tokens and selected declarations. It leaves shader typing,
# compilation and GPU validation to a separately authorized runtime.
_TOKEN = re.compile(r"(?P<skip>[ \t\n]+|//[^\n]*|/\*.*?\*/)|(?P<unclosed>/\*)|"
                    r"(?P<word>[A-Za-z_][A-Za-z0-9_]*|"
                    r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?[fFuU]?|"
                    r"[{}\[\]();,.=+*/%<>!&|^~?:\-])", re.DOTALL)
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_PAIRS = {")": "(", "]": "[", "}": "{"}
_OUTPUT = ["layout", "(", "location", "=", "0", ")", "out", "vec4", "fragColor", ";"]


def _tokens(source):
    """Return tokens and character offsets, or one location for a lexical failure."""
    words, positions = [], []
    pos = 0
    while pos < len(source):
        match = _TOKEN.match(source, pos)
        if match is None:
            rule = "DIRECTIVE" if source[pos] == "#" else "TOKEN"
            return words, positions, (rule, pos)
        if match.lastgroup == "unclosed":
            return words, positions, ("COMMENT", pos)
        if match.lastgroup == "word":
            words.append(match[0])
            positions.append(pos)
        pos = match.end()
    return words, positions, None


def _pairs(words):
    stack, closing = [], {}
    for index, value in enumerate(words):
        if value in ("(", "[", "{"):
            stack.append(index)
            if len(stack) > 64:
                return {}, index
        elif value in _PAIRS:
            if not stack or words[stack[-1]] != _PAIRS[value]:
                return {}, index
            closing[stack.pop()] = index
    return closing, stack[-1] if stack else None


def _declarations(words, closing):
    uniforms, mains = [], []
    outputs = 0
    cursor = 0
    while cursor < len(words):
        part = words[cursor:cursor + len(_OUTPUT)]
        if part[:len(_OUTPUT)] == _OUTPUT:
            outputs += 1
            cursor += len(_OUTPUT)
        elif (part[:2] == ["uniform", "float"] and len(part) >= 4 and _IDENTIFIER.fullmatch(part[2])
              and part[3] == ";"):
            uniforms.append(part[2])
            cursor += 4
        elif part[:3] == ["void", "main", "("]:
            end = closing[cursor + 2]
            if words[cursor + 3:end] not in ([], ["void"]) or words[end + 1:end + 2] != ["{"]:
                return uniforms, mains, outputs, cursor
            mains.append((end + 2, closing[end + 1]))
            cursor = closing[end + 1] + 1
        else:
            return uniforms, mains, outputs, cursor
    return uniforms, mains, outputs, None


_MESSAGES = {
    "TOKEN": "Use supported GLSL source tokens.",
    "COMMENT": "Close the block comment.",
    "DIRECTIVE": "Omit preprocessor directives in this recipe profile. TouchDesigner supplies the version.",
    "DELIMITER": "Balance delimiters and keep nesting within 64 levels.",
    "DECLARATION": "Use only the recipe uniforms, the location-zero RGBA output and the pixel main declaration at top level.",
    "OUTPUT": "Declare one layout(location = 0) out vec4 fragColor.",
    "MAIN": "Define one void main() pixel entry point.",
    "UNIFORMS": "Declare each recipe float uniform exactly once, with no extra uniforms.",
    "INPUT_INDEX": "Use a literal sTD2DInputs index defined by the recipe interface.",
    "INPUT_KIND": "Use only the injected 2D samplers defined by this recipe.",
    "INPUT_USAGE": "Reference every declared 2D input in main.",
    "UNIFORM_USAGE": "Reference every declared recipe uniform in main.",
    "SWIZZLE": "Assign fragColor using TDOutputSwizzle with a nonempty argument and a closing semicolon.",
}


def validate(source, interface):
    """Check the versioned recipe structure without interpreting or compiling source."""
    words, positions, failure = _tokens(source)
    newlines = [-1, *(match.start() for match in re.finditer("\n", source))]
    diagnostics = []

    def report(rule, token=None, *, offset=None):
        if len(diagnostics) >= 12:
            return
        row = {"code": rule, "message": _MESSAGES[rule]}
        if token is not None:
            offset = positions[token]
        if offset is not None:
            line = bisect_right(newlines, offset - 1)
            row.update(line=line, column=offset - newlines[line - 1])
        diagnostics.append(row)

    if failure:
        report(failure[0], offset=failure[1])
        return diagnostics
    closing, bad = _pairs(words)
    if bad is not None:
        report("DELIMITER", bad)
        return diagnostics
    uniforms, mains, outputs, bad = _declarations(words, closing)
    if bad is not None:
        report("DECLARATION", bad)
    expected_uniforms = {row["name"] for row in interface["uniforms"]}
    if set(uniforms) != expected_uniforms or len(uniforms) != len(expected_uniforms):
        report("UNIFORMS")
    if outputs != 1:
        report("OUTPUT")
    if len(mains) != 1:
        report("MAIN")
        return diagnostics
    start, end = mains[0]
    allowed = {str(row["index"]) for row in interface["inputs"]}
    used = set()
    writes = 0
    for index in range(start, end):
        word = words[index]
        if word == "sTD2DInputs":
            ref = words[index + 1:index + 4]
            if len(ref) != 3 or ref[0] != "[" or ref[2] != "]" or ref[1] not in allowed:
                report("INPUT_INDEX", index)
            else:
                used.add(ref[1])
        elif word.startswith("sTD") and word.endswith("Inputs"):
            report("INPUT_KIND", index)
        elif words[index:index + 4] == ["fragColor", "=", "TDOutputSwizzle", "("]:
            close = closing[index + 3]
            if close > index + 4 and words[close + 1:close + 2] == [";"]:
                writes += 1
    if used != allowed:
        report("INPUT_USAGE")
    if not expected_uniforms.issubset(words[start:end]):
        report("UNIFORM_USAGE")
    if writes != 1 or words[start:end].count("fragColor") != 1:
        report("SWIZZLE")
    return diagnostics
