# ADR-0022 — Grouped reads and reviewed operation plans

**Status:** Proposed. The owner authorized the v1.9 read-only development and benchmark increment on 2026-11-28. A grouped mutation contract requires separate owner approval. [Milestone](../milestones/v1.9-agent-efficiency.md)

## Context

TDflowMCP v1.8.0 has scoped individual reads and a compact network view. Several known operators can still require separate named-parameter or identity reads. Code Mode combines orchestration in one script, while each facade call follows the ordinary policy and audit path. The owner approves the exact script before it runs. [Code Mode](0004-code-mode-strategy.md) · [Compact network inspection](0021-compact-network-inspection.md)

## Grouped-read prototype

Add an opt-in `tdflow_read_group` with 1–12 ordered reads. Each entry names an exact absolute operator path and may request 1–8 exact parameter names. Identity reads return path, type and family. Look up each requested name exactly and use the existing serializer for matching parameters. Named results follow the request order with duplicate names collapsed. Keep the legacy read requests intact.

Use one ordinary engine call with every target in its durable audit intent and outcome. The outcome records the count of completed rows on success or a read-stage limit refusal, without storing their contents. Apply the current policy and protected-path rules to all requested paths before native target lookup. Resolve identities during planning and again after the intent is durable. Check token, current policy and suspension before dispatch and again before handing the serialized tool result to the MCP protocol. Transport may already be writing a response when authorization changes. A denied path, missing target, target replacement or limit failure withholds the entire group response. A missing named parameter yields the same omission as the individual parameter read. The tool is available through direct MCP calls.

Each native planning and read step has a cooperative 75 ms limit. The execution step includes target resolution and payload collection. Serialized rows are capped at 32 KiB, excluding protocol framing. Native calls can exceed a cooperative limit before they return. The prototype uses exact paths and avoids raw operator diagnostics, connectors and sibling discovery for identity rows. Keep timing and availability in the development security review. The v1.8.0 risk decision applies to ADR-0021's scope. [Security model](../architecture/security-model.md)

## Alternatives to compare

- Existing individual calls can keep each response and its audit receipt separate. A grouped form on each existing read tool could help homogeneous tasks but would split mixed requests and change established input shapes.
- Existing Code Mode projects arbitrary read facts within its approved script and scope. Keep its costs and exact approval visible when comparing it with a direct group.
- A request that invokes the full engine separately for every child can reduce transport round trips while preserving all child overhead. The grouped prototype measures the alternative of one read-only engine plan and audit pair for a bounded list of explicit read targets.

## Proposed grouped mutation contract for owner review

| Concern | Proposed contract |
|---|---|
| Eligibility | Start with a bounded, ordered list of explicitly supported constant parameter updates whose inverse and native effects are verifiable in the fixture. Reuse the existing tool schema, permission checks, execution classification, named-parameter denylist, lease checks and undo adapter. Evaluate topology changes and approval-gated code effects separately. |
| Exact approval | Preview all canonical targets, typed before and after values, per-step effects and reasons. Bind an expiring, single-use decision to the ordered plan digest, actor, policy version, runtime and target identities, and relevant live preconditions. Reordering, expansion, changed grants and stale state require a fresh preview and decision. Use the existing per-effect approvals as the authority for eligibility. |
| Dispatch and partial failure | Check the complete plan before the first write, then reauthorize and verify relevant preconditions at each step. Persist the group intent and individual intents and outcomes in the existing durable audit store. Stop at the first failed step and report which steps completed, failed or remained pending. A lost or unverifiable outcome suspends agents and requires owner inspection. There is no automatic replay or presumption of rollback after a timeout or process interruption. |
| Grouped recovery | Reference the exact group audit sequence. Require durable completed-step records, verified inverse support, the same runtime where snapshots need it, current inverse grants and a matching native undo history. Check the entire recovery plan before changing state. Apply inverses in reverse order and record every inverse result. Conflict, unrelated interleaving or an unverifiable inverse follows the existing refusal or suspension path. Continue to support single-operation `tdflow_undo` and its exact sequence guard. |

Approve the supported write types, consolidated preview contract and partial-failure semantics before enabling any grouped mutation. Require disposable native evidence for changed plans, lease conflicts, stale approvals, revocation, suspension, interrupted execution, audit failure and rollback conflicts. [Permission model](0009-permission-model.md) · [Durability](0006-audit-store.md) · [Exact recovery](../milestones/v1.4-workflow-recovery.md#recovery-development)

Group recovery would verify the restored operator state. Any callback, file, network or other effect beyond that verified state needs its own eligibility and recovery decision before entering a group.
