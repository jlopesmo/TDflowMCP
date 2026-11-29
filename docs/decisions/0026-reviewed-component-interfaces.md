# ADR-0026 — Reviewed component interfaces

**Status:** Conditionally Accepted by the owner on 2026-11-29 for gated development and disposable evaluation. Native connector and control behavior, exact recovery, independent review and packaged acceptance gate the evaluation. [Creative Workflows milestone](../milestones/v1.10-creative-workflows.md#dev4-improved-component-interfaces)

## Interface contract

The existing template tool compiles a named input, a stock processing operator and a named output inside a fresh Base COMP. Reuse the v1.2 custom definition functions to add a scalar control page while creating the empty component. Use measured stock operator dimensions with the existing horizontal and vertical layout planner. Review the complete structure and definition before dispatch.

| Recipe | Native ports (index 0) | Page and control | Internal effect |
|---|---|---|---|
| `top_image_interface` | `image_in`, `image_out` | Image Controls · `Opacity` · default `0.5` | Level TOP opacity |
| `chop_signal_interface` | `signal_in`, `signal_out` | Signal Controls · `Gain` · default `0.5` | Math CHOP gain |
| `sop_geometry_interface` | `geometry_in`, `geometry_out` | Geometry Controls · `Offsetx` · default `0.25` | Transform SOP X translation |

Version 1 uses the documented defaults. Each control has a label, description and slider range from `0` to `1`. The stock processing operator starts at the same constant. The result supplies an exact follow-up `tdflow_set_parameters` request to connect the custom control through the existing scoped `execute` grant and separate expression approval. Use the public control after that decision. The owner makes caller-side connections in TouchDesigner.

`tdflow_get_operator` with `interface: true` reports native named ports and custom pages. It inspects readable direct `parent().par.Name` links as source metadata and omits other dynamic constructs and inaccessible targets. It does not cook the graph or evaluate expressions for documentation. [Tool contract](../architecture/tool-surface.md#component-interfaces)

## Eligibility and recovery

Use an empty Base COMP tagged `tdflowinterface` in a disposable Windows TouchDesigner 2025.32440 project. Enrollment uses `TDFLOW_INTERFACE_EVALUATION` and refuses conflicts with other grouped profiles. Additional managed port types are allowed only through the reviewed interface construction path, with explicit parent updates for port changes and the existing Out TOP boundary. Construction writes only constant definitions in a newly created childless stock Base COMP and retains the scoped execute grant required by custom definition authoring. Existing custom definition editing retains the v1.2 approval and snapshot requirements.

Audit and compare the exact mapped port indexes, operator identities, constant definitions, connector topology, positions and native history. External connections or a changed definition prevent group recovery. Restore later control edits and the link first through their ordinary receipts, then undo the construction with its group receipt. Executable expressions, callback behavior, GLSL and production enrollment retain separate gates. [Security model](../architecture/security-model.md#disposable-component-interfaces)

The clean dev4 binary met the disposable evaluation gates on Windows TouchDesigner 2025.32440. [Validation record](../icm/validation-index.md#v1100dev4-component-interfaces)
