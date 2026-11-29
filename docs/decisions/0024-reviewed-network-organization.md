# ADR-0024 — Scoped layout previews and reviewed position changes

**Status:** Conditionally Accepted for gated development and disposable evaluation by the owner on 2026-11-29. Native effect, exact recovery, independent review, and packaged acceptance gate the evaluation. [Creative Workflows milestone](../milestones/v1.10-creative-workflows.md)

## Preview

Use direct children and native wire port indexes from scoped graph inspection. The component-wide form projects readable children. The selection form uses explicitly named readable direct children and anchors. Both forms organize the projected graph with up to 24 nodes and 128 wires. The server refuses a preview when the bounded snapshot cannot be completed.

Horizontal flow advances to the right and vertical flow advances down. Layer the directed graph by longest upstream distance after treating each cycle as one vertex. Within layers, the order follows upstream placement and breaks ties by exact path. The engine separates weakly connected networks along the cross axis. The first anchor by path determines the origin of its connected network. Every anchor remains a fixed obstacle. Anchor conflicts can constrain spacing and wire order. An unanchored graph uses a canonical origin for repeatable placement.

Return before and after coordinates, measured tile overlaps, proper crossings between straight center-to-center segments, bounding-box dimensions and area, and total Manhattan displacement. The projection supplies neighbors, obstacles, and metrics. A scoped preview can overlap a node outside the projection.

## Write and inverse

On Windows with TouchDesigner 2025.32440, the process owner opts in for one Base COMP using `TDFLOW_LAYOUT_EVALUATION` and the `tdflowlayout` tag. The native adapter proves the enrolled identity, stock component and surrounding project. It requires read authorization for every direct child before inspecting native eligibility. The write and inverse accept a bounded flat stock graph with verified built-in parameter state and internal wires. Update grants cover the changed nodes. Protected operators and their ancestors retain hard write denies.

The caller sends the original preview arguments and the current `preview_sha256`. The exact owner approval binds the visible graph, operator identities, runtime, grants, positions and native history. After recording the intent, the server rechecks the plan and complete authorized target list. It writes `nodeX` and `nodeY` in a single native undo block. It verifies the expected state, including the native identities, wire indexes, width, height and eligible non-position state. The native verification digest stays in the audit record. The approval preview uses the scoped projection.

For a selection, eligible state changes outside the projection can occur before dispatch as long as the reviewed projection, complete authorized membership and native history still match. The verification baseline is the full eligible state captured immediately before dispatch. The inverse checks the complete resulting state, including nodes outside the selection.

Recovery uses the exact group audit sequence and current read and inverse update grants. The verified native after state and history must still match. Exact recovery restores original coordinates and confirms the before state and prior stack. Uncertain dispatch or recovery invokes the grouped suspension and journal quarantine. Existing cooperative native and HTTP delivery limits apply. [Security model](../architecture/security-model.md) · [Grouped mutation decision](0022-agent-efficiency.md) · [TouchDesigner Undo class](https://docs.derivative.ca/Undo_Class)
