# ADR-0023 Versioned stock component templates

**Status:** Conditionally Accepted for development and disposable evaluation by the owner on 2026-11-28. Native and independent validation are required for the evaluation artifact. [Creative Workflows milestone](../milestones/v1.10-creative-workflows.md)

## Scope

Offer project-authored stock recipe `top_color_treatment` version `1` and `chop_signal_control` version `1`. Each creates one fresh Base COMP, three stock operators, two sets of constants and two exact wires. The recipes start from internal sources and identify their named controls and the internal output at connector `0`. Component-level ports and custom controls remain a separate interface increment.

Recipe data lives with the packaged source. A recipe's identifier and integer version select a fixed definition. A new definition receives a new version. The wire request accepts the recipe identity, exact parent and new instance name. The owner preview resolves the recipe to every operator path and type, factory-state assumptions, parameter before and after values, positions and connector indexes. It includes the internal output and named controls and is bound to the request, target facts, parent identity, runtime, permissions and native history.

## Enforcement and recovery

On Windows with TouchDesigner 2025.32440, the process owner selects one initially empty Base COMP under `/project1` with `TDFLOW_TEMPLATE_EVALUATION` and the `tdflowtemplate` tag. The installed component, ambient stock graph, enrolled parent identity and factory state are checked. Read and forward and inverse grants are checked across the entire plan, and the adapter resolves each step through the existing ordinary create, set and connect handlers. Plans with any executable effect cannot dispatch. Versioned recipes use the existing operator creation allowlist and the existing approval gate.

Every native dispatch has a durable child intent, verified state transition and durable outcome. The successful receipt identifies the resulting component, its internal output and its controls. Recovery requires the exact group sequence, current inverse grants, the same runtime and the matching native state and undo history. Known completed steps are restored in reverse order. An unverified dispatch or inverse follows the existing suspension and audit quarantine behavior. The cooperative native deadline and in-flight HTTP delivery limitations in ADR-0022 apply. [Security model](../architecture/security-model.md#disposable-stock-templates)

External recipes, imports, callbacks, Script operators and custom or executable expressions require separate decisions. Position-only layout, procedural pattern expansion, component interface design and GLSL authoring each retain their milestone gates.
