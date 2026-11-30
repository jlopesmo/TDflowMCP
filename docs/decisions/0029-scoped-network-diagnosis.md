# ADR-0029 — Scoped network diagnosis

**Status:** Conditionally Accepted by the owner on 2026-11-29 for the v1.11 dev1 read-only increment and disposable evaluation. The exact package, scoped native effects, seeded-fault evidence and independent review gate evaluation. [Milestone](../milestones/v1.11-advanced-diagnostics.md)

## Contract

Extend `tdflow_describe_network` with the optional `diagnosis` object. Use existing exact-path inspection and native connector projection. Diagnose up to eight direct children of a readable COMP. Each target can specify up to four exact expected input connector pairs with a source in the same COMP. Treat that wiring as a caller expectation. Compare it with readable native connector data and report only assertions supported by the available observation.

| Category | Meaning |
|---|---|
| Confirmed | Current native metadata, such as a required input count, a complete observed connector with no expected wire, or presence of an explicitly expected wire. |
| Hypotheses | A readable upstream wiring fault that may explain a recorded error, or a potentially stale recorded error after changed wiring and the same observed cook. |
| Inconclusive | Unavailable targets, incomplete connector scope, unavailable source ports or insufficient cook evidence. |

Compare a caller-supplied previous observation with the current operator fingerprint, cook count, cook frame and complete wiring hash. A changed wiring hash with the same fingerprint and cook can support a staleness hypothesis when an error remains and current wiring checks succeed. The fingerprint is local to the adapter instance. An observation supplied by the caller is comparison input. Observe the next normal cook before determining whether the error has cleared. Each suggested repair is advisory and uses the normal owner and tool workflows. [Tool contract](../architecture/tool-surface.md#scoped-automated-diagnosis)

## Scope and evidence

Use the existing policy and guarded delivery checks. Return one result per target in request order. Missing, denied and out-of-scope targets have identical unavailable rows. An exact readable wire can establish presence. Negative or mismatch conclusions, connected counts and wiring hashes require read visibility across the bounded component and a complete connector projection. Apply the same absence rule to every target in a restricted component so that its answer does not distinguish empty wiring from a connection to a hidden peer. Report only presence of local error or warning status. Keep raw native error strings outside the consolidated response because they can reference unapproved paths. Curated use guidance is available only on the verified Windows 2025.32440 baseline.

Collect bounded native metadata on the TouchDesigner main thread. Read the native direct-child count before checking full visibility across up to 64 children. Larger components can still establish readable wire presence without enumerating the component. Use the existing connector row cap, a cooperative 75 ms inspection deadline and a 24 KiB structured result cap. Refuse combined inspection modes and Code Mode calls for this form. Persist only the existing tool audit records. Active profiling, GLSL execution, active visual testing and automated repairs remain separately gated. [Security model](../architecture/security-model.md#scoped-automated-diagnosis) · [Derivative operator members](https://derivative.ca/UserGuide/BaseCOMP_Class)
