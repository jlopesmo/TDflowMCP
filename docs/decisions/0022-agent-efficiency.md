# ADR-0022 — Grouped reads and reviewed operation plans

**Status:** Conditionally Accepted for gated development and disposable evaluation by the owner on 2026-11-28. The owner approved the bounded topology pilot for v1.9.0.dev3 from `c544ba9` on that date. Executable effects and release require separate decisions. [Milestone](../milestones/v1.9-agent-efficiency.md)

## Context

TDflowMCP v1.8.0 has scoped individual reads and a compact network view. Several known operators can still require separate named-parameter or identity reads. Code Mode combines orchestration in one script, while each facade call follows the ordinary policy and audit path. The owner approves the exact script before it runs. [Code Mode](0004-code-mode-strategy.md) · [Compact network inspection](0021-compact-network-inspection.md)

## Grouped-read prototype

Offer `tdflow_read_group` as a direct tool under ordinary read grants. The client chooses it for 1–12 ordered reads. Each entry names an exact absolute operator path and may request 1–8 exact parameter names. Identity reads return path, type and family. Look up each requested name exactly and use the existing serializer for matching parameters. Named results follow the request order with duplicate names collapsed. Keep the legacy read requests intact.

Use one ordinary engine call with every target in its durable audit intent and outcome. The outcome records the count of completed rows on success or a read-stage limit refusal, without storing their contents. Apply the current policy and protected-path rules to all requested paths before native target lookup. Resolve identities during planning and again after the intent is durable. Check token, current policy and suspension before dispatch and again before handing the serialized tool result to the MCP protocol. Transport may already be writing a response when authorization changes. A denied path, missing target, target replacement or limit failure withholds the entire group response. A missing named parameter yields the same omission as the individual parameter read. The tool is available through direct MCP calls.

Each native planning and read step has a cooperative 75 ms limit. The execution step includes target resolution and payload collection. Serialized rows are capped at 32 KiB, excluding protocol framing. Native calls can exceed a cooperative limit before they return. The prototype uses exact paths and avoids raw operator diagnostics, connectors and sibling discovery for identity rows. Keep timing and availability in the development security review. The v1.8.0 risk decision applies to ADR-0021's scope. [Security model](../architecture/security-model.md)

## Alternatives to compare

- Existing individual calls can keep each response and its audit receipt separate. A grouped form on each existing read tool could help homogeneous tasks but would split mixed requests and change established input shapes.
- Existing Code Mode projects arbitrary read facts within its approved script and scope. Keep its costs and exact approval visible when comparing it with a direct group.
- A request that invokes the full engine separately for every child can reduce transport round trips while preserving all child overhead. The grouped prototype measures the alternative of one read-only engine plan and audit pair for a bounded list of explicit read targets.

## Grouped mutation contract for disposable evaluation

| Concern | Approved development contract |
|---|---|
| Eligibility | Start with a bounded, ordered list of explicitly supported constant parameter updates whose inverse and native effects are verifiable in the fixture. Reuse the existing tool schema, permission checks, execution classification, named-parameter denylist, lease checks and undo adapter. Evaluate topology changes and approval-gated code effects separately. |
| Exact approval | Preview all canonical targets, typed before and after values, per-step effects and reasons. Bind an expiring, single-use decision to the ordered plan digest, actor, policy version, runtime and target identities, and relevant live preconditions. Reordering, expansion, changed grants and stale state require a fresh preview and decision. Use the existing per-effect approvals as the authority for eligibility. |
| Dispatch and partial failure | Check the complete plan before the first write, then reauthorize and verify relevant preconditions at each step. Persist the group intent and individual intents and outcomes in the existing durable audit store. Stop at the first failed step and report which steps completed, failed or remained pending. A lost or unverifiable outcome suspends agents and requires owner inspection. There is no automatic replay or presumption of rollback after a timeout or process interruption. |
| Grouped recovery | Reference the exact group audit sequence. Require durable completed-step records, verified inverse support, the same runtime where snapshots need it, current inverse grants and a matching native undo history. Check the entire recovery plan before changing state. Apply inverses in reverse order and record every inverse result. Conflict, unrelated interleaving or an unverifiable inverse follows the existing refusal or suspension path. Continue to support single-operation `tdflow_undo` and its exact sequence guard. |

Require disposable native and fault-injection evidence for changed plans, lease conflicts, stale approvals, revocation, suspension, interrupted execution, audit failure and rollback conflicts. [Permission model](0009-permission-model.md) · [Durability](0006-audit-store.md) · [Exact recovery](../milestones/v1.4-workflow-recovery.md#recovery-development)

The implementation starts with built-in constant-mode `colorr`, `colorg`, `colorb` and `alpha` values on owner-marked, unwired Constant TOPs. It uses existing read and named update authorization. The process owner names the exact targets for a disposable launch. The server binds these paths to runtime operator IDs and requires a small plain project graph. Every group needs one reviewed decision even when the equivalent individual operations require none. Every inverse verifies the restored value and native history. The gate covers the direct scalar effect in that fixture. Existing project observers can react to parameter changes without a wire. Callback, file, network or other effects need separate eligibility and recovery evidence before any wider rollout. [Derivative Parameter Execute DAT](https://docs.derivative.ca/Parameter_Execute_DAT)

Groups share the single-operation undo lock. Native dispatches use separate named undo blocks so TD never holds one across asynchronous audit work. Each grouped child uses a unique audit-sequence label, verified against the expected top and complete bounded visible history. A known partial prefix can be recovered in one direct call. A retry after a known partial recovery uses the exact write sequence and skips inverses with verified durable outcomes. Ordinary undo still handles ordinary edits. A lost outcome suspends the running engine. Later grouped requests reject an unresolved parent or child in the durable journal. Use a fresh disposable fixture after owner inspection of an unresolved group. [Derivative Undo Class](https://docs.derivative.ca/Undo_Class)

The implementation checks a cooperative deadline during native planning and before each mutation or inverse. A native call that is already executing can run past the deadline. Authorization changes after the final dispatch check can arrive while a previously authorized native step is running. The handler rechecks authorization before returning a compact progress receipt, and revocation can arrive while the transport is writing it. These limits remain open for any later release decision.

## Bounded grouped topology pilot

The dev3 evaluation starts with one owner-enrolled empty Base COMP in a disposable Windows TouchDesigner 2025.32440 process. The exact review binds its live identity, the ordered canonical paths and types, the before and after values for built-in constants, the exact empty port destinations, the runtime, current authority and native undo history. The plan creates its own nodes, then configures constants, then wires upstream sources to new sinks. Apply ordinary create, named update and wire policy to each effect and require the inverse grants before the plan can run. Keep Script operators, DAT wiring and editable or unverified executable effects outside the plan. Permit additional stock recipes only with native evidence.

The topology snapshot verifies type, identity, approved parameter state and both sides of every indexed wire inside the enrolled network. Stop at the first failed operation and keep the completed prefix. Recovery preflights every remaining inverse, confirms the current topology and native history, and verifies each inverse in reverse order. An uncertain result follows the same durable quarantine as scalar groups. The approval covers construction inside the enrolled network and excludes replacing owner nodes, connections or inputs.

## Release acceptance request

**Decision pending.** The owner froze the v1.9.0 feature scope at `79c81e3`. The candidate keeps scoped grouped reads in ordinary sessions and confines grouped scalar and topology writes and their grouped inverses to the existing disposable Windows 2025.32440 gates. The proposed final acceptance covers that contract and the following residuals. The existing development approval remains in effect during release review.

| Residual | Boundary and owner handling |
|---|---|
| Native planning and dispatch | Deadlines are cooperative. The main thread can finish native work it already claimed after the handler's deadline, revocation or suspension. Stop subsequent work at a checkpoint. An unverified outcome triggers quarantine and requires audit and project inspection. |
| HTTP response delivery | The handler rechecks identity, policy, suspension and runtime before sending headers for guarded successes. It holds no authorization lock during socket I/O. A later change can race with an in-flight response. Withholding delivery does not change the durable execution outcome. |
| Owner recovery and scope | Recover a known prefix through the exact group audit sequence and current native state. A lost or uncertain outcome requires owner inspection and a fresh disposable fixture for further evaluation. Production enrollment, additional recipes and grouped executable effects require separate approval and evidence. |

Final release approval also needs a decision on the release procedure's newer-build verification gate, plus explicit authorization for merge, annotated tag and publication. [Release candidate evidence](../icm/validation-index.md#v190-release-candidate) · [Release procedure](../operations/verification-and-release.md#4-release-proposed)
