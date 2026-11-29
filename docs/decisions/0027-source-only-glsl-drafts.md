# ADR-0027 — Source-only GLSL drafts

**Status:** Conditionally Accepted by the owner on 2026-11-29 for source-only development and disposable evaluation. Packaged review, native inactivity evidence, both real clients and independent reviews gate the evaluation. [Creative Workflows](../milestones/v1.10-creative-workflows.md#dev5-source-only-glsl-authoring)

The source-only evaluation gates passed on Windows TouchDesigner 2025.32440. [Observed evidence](../icm/validation-index.md#v1100dev5-source-only-glsl)

## Contract

Use the existing offline draft tools with `family: GLSL_TOP`. Version 1 covers two TouchDesigner pixel shader recipes with the default vertex stage, ordered 2D TOP inputs and one RGBA output at location zero.

| Recipe | Inputs | Component controls and shader uniforms | Stock behavior |
|---|---|---|---|
| `color_transform` | `image_in` at 0 | Color Controls · `Gain` → `uGain`, default 1 in `[0, 2]` · `Bias` → `uBias`, default 0 in `[-1, 1]` | Scale and offset RGB with clamping. Preserve alpha. |
| `two_input_crossfade` | `image_a_in` at 0, `image_b_in` at 1 | Blend Controls · `Mix` → `uMix`, default 0.5 in `[0, 1]` | Crossfade both RGBA inputs. |

Output `image_out` uses `fragColor` with `TDOutputSwizzle`. Recipe guidance includes an exact source example and an analytically specified reference pixel. Review the contract against a prospective component using the existing passive interface inspection. Port and control definitions remain descriptive in the draft. [TouchDesigner shader guide](https://derivative.ca/UserGuide/Write_a_GLSL_TOP)

The bounded static profile checks tokenization, delimiters, declarations, a pixel entry point, uniform references, literal input indexes and the output swizzle form. Keep preprocessor directives, separate vertex stages and other global declarations outside this profile. Shader typing, driver behavior, compilation and visual output remain unverified. Diagnostics show a fixed rule code and location where available. A failed static check blocks submission and retains the source for revision.

## Storage, exact review and handoff

Reuse the existing private project database, draft grants, revision checks, audit and project recovery from ADR-0020. A GLSL record seals its immutable interface when created. A revision updates only the source and clears its review. The dashboard shows exact source, diff and interface. An owner decision or export requires the exact draft ID, revision, source SHA-256 and interface SHA-256. Verify the interface digest with Python `json.dumps(interface, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")`. This preserves JSON float spellings such as `1.0`. An approved source copy and versioned checksum manifest remain plain text. The project audit records identity, state and revision without copying the source or either checksum.

Compilation, attachment, execution, deployment and artifact generation are outside the source-only route. The proposed native evaluation requires a separate decision. [ADR-0020](0020-offline-script-drafts.md) · [Native evaluation proposal](0028-disposable-native-glsl-evaluation.md)
