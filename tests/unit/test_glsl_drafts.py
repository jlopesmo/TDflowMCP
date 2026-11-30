import hashlib
import json
import unittest

from tdflowmcp import glsl_drafts as G


class GLSLStaticTests(unittest.TestCase):
    def test_exact_stock_contracts_and_reference_examples(self):
        for recipe in G.recipes():
            with self.subTest(recipe=recipe["name"]):
                interface, digest = G.contract(recipe["name"])
                self.assertEqual((interface, digest), (recipe["interface"], recipe["interface_sha256"]))
                self.assertEqual(G.validate(recipe["source"], interface), [])
                raw = json.dumps(interface, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                self.assertEqual(hashlib.sha256(raw).hexdigest(), digest)
                self.assertEqual([i["index"] for i in interface["inputs"]], list(range(len(interface["inputs"]))))
                values, inputs = recipe["reference"]["uniforms"], recipe["reference"]["inputs"]
                if "uGain" in values:
                    expected = [min(1, max(0, c * values["uGain"] + values["uBias"])) for c in inputs[0][:3]] + inputs[0][3:]
                else:
                    expected = [a + (b - a) * values["uMix"] for a, b in zip(*inputs)]
                for a, b in zip(expected, recipe["reference"]["output"]):
                    self.assertAlmostEqual(a, b)

    def test_comments_coordinates_and_structural_diagnostics(self):
        recipe = G.RECIPES["two_input_crossfade"]
        source, interface = recipe["source"], recipe["interface"]
        fake = "// #version 460 and sTD2DInputs[9]\n/* ) } void main() */\n"
        self.assertEqual(G.validate(fake + source, interface), [])
        self.assertEqual(G.validate("\n #include hidden\n" + source, interface)[0], {
            "code": "DIRECTIVE", "message": G._MESSAGES["DIRECTIVE"], "line": 2, "column": 2})
        cases = (
            (source + "/*", "COMMENT"), (source[:-2], "DELIMITER"),
            (source.replace("uniform float uMix;", "uniform vec4 uMix;"), "DECLARATION"),
            (source.replace("sTD2DInputs[1]", "sTD2DInputs[i]"), "INPUT_INDEX"),
            (source.replace("sTD2DInputs[1]", "sTD3DInputs[0]"), "INPUT_KIND"),
            (source.replace("sTD2DInputs[1]", "sTD2DInputs[0]"), "INPUT_USAGE"),
            (source.replace("clamp(uMix", "clamp(0.0"), "UNIFORM_USAGE"),
            (source.replace("TDOutputSwizzle", "someOtherFunction"), "SWIZZLE"),
            (source.replace("1.0)));", "1.0)))"), "SWIZZLE"),
            (source + "\nvoid main(void) {}", "MAIN"),
        )
        for broken, code in cases:
            with self.subTest(code=code):
                self.assertIn(code, {d["code"] for d in G.validate(broken, interface)})

    def test_lint_is_bounded_and_does_not_resolve_shader_symbols(self):
        source = G.RECIPES["color_transform"]["source"]
        interface = G.RECIPES["color_transform"]["interface"]
        self.assertEqual(G.validate(source.replace("clamp(", "undefined_shader_function("), interface), [])
        violations = "void main() {" + "bad(sTD2DInputs[99]);\n" * 100 + "}"
        self.assertEqual(len(G.validate(violations, interface)), 12)
