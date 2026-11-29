# ADR-0025 — Bounded procedural building patterns

**Status:** Conditionally Accepted by the owner on 2026-11-29 for gated development and disposable evaluation. Native output, exact recovery, independent review and packaged acceptance gate the evaluation. [Creative Workflows milestone](../milestones/v1.10-creative-workflows.md)

## Recipe contract

Use the existing `tdflow_instantiate_template` and `tdflow_undo_template` tools. The recipe identifier, version and bounded data select a declarative graph. Use the existing template compiler, topology dispatch and grouped recovery. Each instance is a fresh Base COMP with an internal source, named built-in controls and an internal output at connector 0.

| Recipe | Fixed version 1 | Configurable version 2 |
|---|---|---|
| `top_split_recombine` | One Constant TOP, two Level TOP branches at opacity `0.5` and `0.25`, one Over TOP, one Null TOP | `branch_opacities` holds two or three numbers from `0` to `1`. The server folds the branches in order with Over TOP input 0 receiving the preceding result and input 1 receiving the next branch. |
| `sop_transform_chain` | One Grid SOP, two Transform SOP stages at `tx=0.25`, one Null SOP | `stages` is an integer from `1` to `4`. `translate_x` is a per-stage constant from `0` to `1`. The source geometry passes through connector 0 in order. |

Version 2 defaults reproduce the fixed version 1 graph. Version 2 also accepts horizontal or vertical placement. The layout engine places the declared graph using the measured 130×90 stock tiles. The compiler puts those coordinates into the create steps so one owner review covers graph, settings, wires and placement. Version 1 fixes horizontal placement.

## Native eligibility and recovery

On Windows with TouchDesigner 2025.32440, the process owner enrolls one initially empty Base COMP through `TDFLOW_PATTERN_EVALUATION` and the `tdflowpattern` tag. A pattern profile has at most one instance, seven internal operators, eight wires and 20 total operations. It verifies the same runtime, enrolled identity, ambient stock project, factory dimensions, constant modes and exact internal graph before dispatch and recovery. Read and forward and inverse grants must pass. The `tx` change is restricted to the observed built-in Transform SOP control.

The owner approves the exact expanded plan after the server checks authorizations. Each child gets a durable intent and a verified native before and after state. A known prefix can be restored in reverse order using the exact group receipt. The existing grouped suspension and quarantine rules handle unconfirmed dispatch or inverse. The original stock template enrollment has its own profile. Executable effects, caller-authored graphs, production enrollment and component interfaces retain separate approval gates. [Template decision](0023-versioned-stock-templates.md) · [Layout decision](0024-reviewed-network-organization.md) · [Security model](../architecture/security-model.md#disposable-procedural-patterns)

The clean dev3 binary met the disposable evaluation gates on Windows TouchDesigner 2025.32440. [Validation record](../icm/validation-index.md#v1100dev3-procedural-patterns)
