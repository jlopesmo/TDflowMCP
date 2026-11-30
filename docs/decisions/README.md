# Decision records (ADRs)

Each ADR has a `**Status:**` line using one of these words:
- **Proposed**
- **Accepted**, recorded with owner and date. "Conditionally Accepted" means accepted, subject to the validation gates listed in the ADR. A failed gate reopens the ADR.
- **Superseded by ADR-XXXX**
- **Rejected**

Only Accepted ADRs bind implementation. Work that depends on a **Proposed** ADR may proceed on `dev` as an experiment, but must not merge to `main` until the ADR is accepted.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-product-scope.md) | Product scope, pillars and sequencing | Conditionally Accepted (owner 2026-11-22) |
| [0002](0002-in-process-mcp-host.md) | Host the MCP server inside TouchDesigner via an embedded loopback transport (stdlib Python HTTP by default; Web Server DAT optional); no separate Node server | Conditionally Accepted (owner 2026-11-22; revised after S6; component integration verified in Phase 1A) |
| [0003](0003-protocol-implementation.md) | Hand-rolled MCP protocol layer instead of the official Python SDK | Conditionally Accepted (owner 2026-11-22) |
| [0004](0004-code-mode-strategy.md) | Code Mode as an optional, policy-checked facade (not a sandbox) | Conditionally Accepted as direction (owner 2026-11-22; Phase 3) |
| [0005](0005-dashboard.md) | Governance dashboard (separate from setup) | Conditionally Accepted (owner 2026-11-22; Phase 2B) |
| [0006](0006-audit-store.md) | Audit/approvals in append-only, hash-chained SQLite outside the repo | Conditionally Accepted (owner 2026-11-22) |
| [0007](0007-source-first-build.md) | Source-first: text `src/` is truth, `.tox` is a built artifact; test strategy | Conditionally Accepted (owner 2026-11-22; gates S2, S3) |
| [0008](0008-upstream-reuse-policy.md) | Upstream reuse, licensing policy, historical bridge | Accepted (owner 2026-11-22) |
| [0009](0009-permission-model.md) | Deny-by-default CRUD+execute permissions on operator-path scopes with agent identity | Conditionally Accepted (owner 2026-11-22) |
| [0010](0010-setup-assistant-and-component-parameters.md) | Setup Assistant, essential parameters, compatibility checks, troubleshooting | Conditionally Accepted (owner 2026-11-22; Phase 1A gates) |
| [0011](0011-agent-integration-and-skills.md) | Agent integration, Skills, "Tell Your Coding Agent" | Conditionally Accepted (owner 2026-11-22) |
| [0012](0012-session-continuity.md) | Session logs, task checkpoints, verified handoffs | Conditionally Accepted (owner 2026-11-22; session logs verified in 1B) |
| [0013](0013-project-memory-model.md) | Shared project-memory model and optional `tdflowProject` COMP | Conditionally Accepted (owner 2026-11-22; raw-tool hard deny verified in 1B) |
| [0014](0014-candidate-development-mode.md) | Candidate Development Mode (A/B self-development) | Conditionally Accepted (stage 1 only; stage 2 is research, gated by S8) |
| [0015](0015-consent-based-client-connection.md) | Consent-based coding-agent connection and OS-protected credentials (amends 0011 decision 3) | Conditionally Accepted (owner D22, 2026-11-24) |
| [0016](0016-capabilities-page-and-permission-editing.md) | Capabilities page, permission editing and agent self-report (amends 0005, 0009) | Conditionally Accepted (owner D25, 2026-11-25) |
| [0017](0017-codex-one-click-connection.md) | One-click OpenAI Codex connection through `http_headers_helper` (extends 0015) | Accepted (owner D28, GitHub Issue #3, 2026-11-25; for the tested Windows and Codex interfaces) |
| [0018](0018-script-operator-lifecycle.md) | Script operator lifecycle and activation boundary | Proposed, activation deferred |
| [0019](0019-network-visual-inspection.md) | Network visual inspection | Proposed |
| [0020](0020-offline-script-drafts.md) | Offline Script source workspace and exact owner review | Conditionally Accepted, Issue #26 |
| [0021](0021-compact-network-inspection.md) | Compact network inspection, scoped search and dependency candidates | Accepted (owner, 2026-11-28) for v1.8.0 local evaluation, Issue #29 |
| [0022](0022-agent-efficiency.md) | Grouped reads and reviewed operation plans | Accepted by owner on 2026-11-28 for the frozen v1.9.0 scope and residual risks |
| [0023](0023-versioned-stock-templates.md) | Versioned stock component templates | Conditionally Accepted by owner on 2026-11-28 for disposable development and evaluation |
| [0024](0024-reviewed-network-organization.md) | Scoped layout previews and reviewed position changes | Conditionally Accepted by owner on 2026-11-29 for gated development and disposable evaluation |
| [0025](0025-bounded-procedural-patterns.md) | Bounded procedural building patterns | Conditionally Accepted by owner on 2026-11-29 for gated development and disposable evaluation |
| [0026](0026-reviewed-component-interfaces.md) | Reviewed stock component interfaces and passive interface inspection | Conditionally Accepted by owner on 2026-11-29 for gated development and disposable evaluation |
| [0027](0027-source-only-glsl-drafts.md) | Source-only pixel shader drafts and exact recipe interface review | Accepted by owner on 2026-11-29 for the verified source-only workflow |
| [0028](0028-disposable-native-glsl-evaluation.md) | Separate disposable native GLSL compilation and execution evaluation | Proposed, deferred to v1.11 on 2026-11-29 |
| [0029](0029-scoped-network-diagnosis.md) | Passive scoped network diagnosis and evidence classification | Conditionally Accepted by owner on 2026-11-29 for dev1 development and disposable evaluation |

The requirements behind ADRs 0010–0013 are owner-approved. The designs of 0010–0013 are Conditionally Accepted (0011 on 2026-11-22, for Phase 1C).

Template: copy an existing ADR and keep its Context / Decision / Alternatives / Consequences / Validation gates sections.
