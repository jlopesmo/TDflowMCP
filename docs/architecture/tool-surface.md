# MCP tool surface

**Status:** the 14 core tools plus `tdflow_session_note` and `tdflow_session_list` are **implemented in Phase 1B** (tool-surface version `1`). They are registered in [`src/tdflowmcp/tools.py`](../../src/tdflowmcp/tools.py), executed by [`src/td_adapter/tdops.py`](../../src/td_adapter/tdops.py), and verified in TouchDesigner 2025.32440 by the Phase 1B acceptance suite. They follow the Conditionally Accepted [ADR-0009](../decisions/0009-permission-model.md). **Phase 2A increment 1 adds four memory tools** (`tdflow_task_list`, `tdflow_task_checkpoint`, `tdflow_handoff_create`, `tdflow_handoff_resume`; additive, so the version stays `1`), verified by the in-TD memory suite. Other later-phase tools remain proposals. Names use the `tdflow_` prefix so they don't collide with other TD MCP servers a client may have loaded. Every tool declares its required actions and target resolver, using the [action classification](security-model.md#33-action-classification-of-tool-effects-security-critical).

## Phase 1B core tools (14)

| Tool | Actions | Annotations | Purpose |
|---|---|---|---|
| `tdflow_whoami` | none | readOnly | Agent identity, role, effective scopes, `server_version`, `tool_surface_version`, `expected_skill_version` (`1.0` since 1C, `1.2` since 2A increment 3; the bundled Skills compare it), limits, `memory.repository_write` (increment 3), `capabilities` (D25: the `tdflow_capabilities` tool name and the dashboard's Capabilities page address) |
| `tdflow_capabilities` | none | readOnly | **D25 ([ADR-0016](../decisions/0016-capabilities-page-and-permission-editing.md))**: the caller's **own** effective capabilities, grouped: `your_capabilities` (`available`, `approval`) and `not_available_to_you` (`denied` with the reason, `not_implemented`, `protected`), a statement that this is not TDflowMCP's feature list, and `dashboard` (how the user opens the Capabilities page: Open Dashboard in TouchDesigner; the address for reference, no credential). Always listed, also without scopes; audited like every call |
| `tdflow_project_info` | none (fixed summary) | readOnly | TD build, project name, top-level COMP names under the host root **filtered to those the agent can read**, FPS, cook state |
| `tdflow_list_operators` | read `path/*` | readOnly | Children with type, family, readable `inputs` and node position `x`/`y` (dogfood 1), paginated; protected subtrees filtered |
| `tdflow_get_operator` | read `path` | readOnly | Type, flags, inputs/outputs, errors/warnings, position and cook count. Optional `connectors: true` reports exact port indexes, readable peers and any readable Out operator exposed by a COMP. A partial row must not be treated as an empty port. |
| `tdflow_get_parameters` | read `path` | readOnly | Constant values, modes, expression and bind source, defaults; optional `page` and `names` (≤ 50) filters; paginated. Dynamic modes return `value: null`. Use runtime diagnostics and verify the operator output after a cook. |
| `tdflow_set_parameters` | update `path`; **+ execute** for Python expressions, dynamic-to-constant transitions, reference parameters and Execute DAT settings; **+ read** for recognized literal expression references | idempotent | Set constants or Python expressions. Validates syntax and recognizes simple standalone `op()` calls with a literal absolute or relative path. Resolves those references without evaluating the expression. Returns previous modes, written expression source and validated operator paths. The parameter denylist still applies. Pulses are unavailable. |
| `tdflow_create_operator` | create `parent/*`; **+ execute** for executable/network op types | | Create by type and name; optional position. Without `x` and `y` the operator is placed to the right of the rightmost node (2A increment 3); the answer returns `x` and `y` |
| `tdflow_delete_operator` | delete `path/**` | destructive | Delete. Global rules may require approval, which means deny in Phase 1 |
| `tdflow_connect` | update `dst`, read `src` | | Wire operators by connector index |
| `tdflow_disconnect` | update `dst`, read `src` | | Remove a wire |
| `tdflow_get_dat_text` | read `path` | readOnly | Size-capped authored Table, Text or Execute DAT text with exact `source_sha256`. `proposed_text` checks Python syntax and returns a unified diff for up to 16,000 characters and 500 lines on each side. Computed, wired and file-linked DATs are refused before reading their output. |
| `tdflow_set_dat_text` | update `path`; **+ execute** unless the Table or Text DAT is tagged `tdflowdata` by the user | | Replace local source in a Table or Text DAT or in one of the six supported Execute DATs. Use `language: "python"` for Text DAT modules. Execute DAT sources are checked as Python and edits require constant `active=false`. Optional `expected_sha256` matches the current exact `source_sha256` from `tdflow_get_dat_text`. Undo uses a durable snapshot. |
| `tdflow_get_errors` | read `path/**` | readOnly | Errors and warnings under a scope (filtered), plus `never_cooked` operators whose errors are unknown (with total and truncation flags; this tool does not cook anything) |
| `tdflow_undo` | inverse actions on the audited targets and current parameter grants | | Undo the agent's own newest reversible change. Optional `expected_audit_seq` binds recovery to the prior mutation's returned `audit_seq`. A mismatch gives `UNDO_CONFLICT`. Native undo checks the TD stack and checkpoint undo requires the full audited effect record. DAT and custom control snapshots require the same running component and recorded live state. The result reports `verified`. |

`tdflow_approval_status` (**Phase 2B, implemented**): read-only state of one of the caller's own approval requests. Never executes anything; an approved call runs when the agent repeats it identically. Errors added in 2B: `APPROVAL_REQUIRED` (nothing ran; a request is waiting), `APPROVAL_PENDING`, `APPROVAL_DENIED`, `APPROVAL_TARGETS_CHANGED`, `APPROVAL_POLICY_CHANGED`, `APPROVAL_MISMATCH`, `APPROVAL_INVALID`, `APPROVAL_QUEUE_FULL`, `APPROVAL_REFUSED`. `tdflow_set_parameters` sets `expressions` after approval.

The v1.1 authoring workflow reports `PYTHON_SYNTAX` with location where available, `REFERENCE_NOT_FOUND` for missing literal operator references, `DAT_TEXT_CHANGED` when a source hash is stale, and `CALLBACK_ACTIVE` when editing requires deactivation first. `DAT_SOURCE_UNAVAILABLE` directs the caller to authored source or the owner's TouchDesigner view. Activation and trigger changes show the current callback source to the owner. Script CHOP, SOP and TOP creation remains unavailable. See the [v1.1 record](../milestones/v1.1-developer-capabilities.md) for verification status.

## v1.3 diagnostics

For the v1.3 diagnostic workflow, `tdflow_describe_network` accepts optional `diagnostics: true`. The response includes prioritized observations, bounded readable upstream leads, and ranked last CPU cook samples with sample count and last absolute cook frame where available. A 60 fps budget is a comparison reference. The workflow reads stored expression or bind text separately when examining control relationships.

`tdflow_compare_tops` requires `read` on both exact TOP paths. Both outputs must be owner-locked, outside bypass, and on the same verified Windows/TouchDesigner 2025.32440 runtime as capture. A texture is limited to 262,144 pixels. Different dimensions return dimensions alone. Same-size samples report aggregate aligned RGB deltas and near-black fractions using a 1/255 threshold. Alpha, compositing, color conversion, and source attribution are outside this measurement. Comparison shares capture's one-call-per-second budget and attaches no image. [Diagnostic milestone](../milestones/v1.3-visual-diagnostics.md)

`tdflow_capture_network` requires `read` on an exact COMP and filters its direct children by their own read decisions. It returns a 960×640 schematic PNG and structured `nodes` and `edges`. Marker IDs identify rows within the response. Solid arrows are wires. Dotted leaders associate displaced labels with their actual positions. Wire rows give the source and target IDs and exact connector indexes. Y increases upward in the returned TouchDesigner coordinates. The diagram is limited to 64 shown nodes and 128 wires. `partial` reports an output limit on readable facts. `NETWORK_VISUAL_LIMIT` refuses an oversized inspection without counts. The independent diagram budget allows one request per second per component on Windows with TouchDesigner 2025.32440. [Network visual milestone](../milestones/v1.6-network-vision.md)

### Scoped automated diagnosis

Use `tdflow_describe_network` with `diagnosis: {targets: [...]}` when the operator paths are known. Each target names an exact direct child of the supplied COMP. Include up to eight targets and up to four optional `expected_inputs` per target. Each expected connection has `input`, `source` and `output` fields. The source is an exact direct child of the same COMP. Use this form through direct MCP, separately from `compact` and `diagnostics: true`.

Each result uses `confirmed` for observed metadata and connector facts, `hypotheses` for possible stale or upstream causes, and `inconclusive` for missing evidence. An unavailable target has a positional result without a path. Expected sources require a readable, available output connector. Confirmation of an absent or different wire requires a fully readable component of up to 64 direct children and a complete connector view. A restricted component can still confirm the presence of an authorized exact wire.

The `observation` provides an operator fingerprint, cook count and cook frame, plus a wiring hash when the projection is complete. Pass the prior observation as `previous` after a wiring change. Assessing stale status requires a complete wiring hash and a known cook. The current wire state may be confirmed independently of a possible stale error. Validate the error on the next normal cook. The optional `operator_use` is passive curated guidance from the verified runtime catalog. [ADR-0029](../decisions/0029-scoped-network-diagnosis.md)

## v1.2 component authoring

- `tdflow_list_operator_types` reads a scoped COMP and lists installed, product-supported creation types. The catalog filters by name, family or a short curated purpose. It identifies types that need approval. Per-call grants and destination checks still determine creation. Optional `guidance: true` includes coverage, verified platform and build, and selected names, labels, styles and uses for covered types. `tdflow_get_parameters` gives actual parameter metadata and state on an instance.
- Dev2 guidance covers 33 types with 85 selected parameter entries across TOP, CHOP, SOP, DAT and COMP. On the verified runtime, a query with `guidance: true` also matches curated purpose and parameter text. The plain response uses the existing catalog search.
- `tdflow_edit_custom_parameters` defines or updates a bounded set of scalar controls on one custom Base or Container COMP page. Types are float, integer, toggle, static menu, string and pulse. Supports labels, defaults, numeric slider ranges and order. Existing constant values are preserved. Requires `read`, `update`, `execute` and exact approval. `tdflow_undo` restores the verified prior definitions and order. Use separately approved expressions to attach internal behavior. The owner pulses buttons. Existing dynamic definitions, rename and removal with dependencies are outside this path.
  The resulting page can contain up to 80 controls. A grant's parameter denylist applies to named definitions and all controls participating in a sort. An edit that leaves display order intact checks its named definitions. Undo checks the same names against current grants.
- `tdflow_create_operator` can add the first `outTOP` within a Base COMP. It requires scoped `update` on the parent as well as `create` on the new path. The owner can use its native connector in the enclosing network. `COMP_OUTPUT_IN_USE` protects against rewiring or deleting the Out TOP while that output has external consumers.

[Baseline and acceptance evidence](../milestones/v1.2-component-authoring.md)

`tdflow_execute_script` (**Phase 3, implemented**, Code Mode, [ADR-0004](../decisions/0004-code-mode-strategy.md)): **off until the user turns it on** on the dashboard (not listed, `CODE_MODE_OFF`). Arguments `scope` (a COMP path) and `code` (at most 20 000 characters). Classified as **execute on `scope`**, so it needs the operator role and always the user's approval of the exact text (A1; the approval binds the script's SHA-256). The script runs on the HTTP handler thread, never on TouchDesigner's main thread, with restricted builtins. Refused before a request is made: `import`, `try`/`with`, classes, generators, lambdas, attributes starting with `_`, assignment to attributes, and names such as `exec`, `eval`, `open`, `getattr`, `type`. Its only access is the `tdflow` facade: `tdflow.<tool>(**args)` for the path-scoped operator tools (list, get, parameters, create, delete, connect, disconnect, DAT text, errors, describe network; not undo, memory, project or script tools), each a normal engine call under the agent's identity (scopes, hard denies, kill switch, intent and outcome per call). The engine checks per call that path-like arguments lie inside `scope` (`SCOPE_OUTSIDE_SCRIPT`, audited as a denial); calls that need approval on their own are refused (`APPROVAL_REQUIRED_IN_SCRIPT`); scripts cannot start scripts. Budgets: 200 facade calls, 20 s, checked between calls and by a line tracer that also stops the script when agents are suspended (`BUDGET_EXCEEDED`; a single long builtin call is not interruptible). Returns `result`, `output` (print), `calls`, `log` (per call: tool, ok, code, `audit_seq`), `script_sha256`. Not undoable as a whole; the changes it made are ordinary audited changes. **Not a sandbox**: the approval text says approved code has full access to TouchDesigner. The tool is additive, so `tool_surface_version` stays `1` (Skill 1.4 describes it).

`tdflow_describe_network` (**Phase 4, implemented**; dogfood 1 finding 5): read on `path/*` (a COMP; results filtered to what the caller can read). One network level in one call: per operator type, family, inputs, flags, errors and warnings, TouchDesigner's own `cook_count` and last `cook_ms`; `edges`, `by_family`, `with_errors`, `never_cooked`; and heuristic `hints` (`slow_cook`, `frame_budget`, `large_texture`, `error`, `dead_end`), each with its reason. The `large_texture` hint reads resolution only on an eligible owner-locked TOP on Windows with TouchDesigner 2025.32440. At most 300 operators (`truncated`). Tool-surface version stays `1`.

### Compact network inspection

v1.8.0 adds a `compact` object to direct `tdflow_describe_network` calls. Start with `{"depth": 2}` for the next two readable levels. Use `query` to match terms against names, types and catalog guidance. `purpose_search` reports whether the verified Windows 2025.32440 catalog was used. Use `state: "error"` or `"warning"` for non-COMP operators with recorded status. Compact and detailed diagnostics are separate request forms.

The response gives matching path and type rows in path order. `total` counts readable matches. Follow `next_offset` with the same options and refresh if the graph or scope changes. Depth is 1–4, the default page is 40 rows and pages can request up to 80 rows. With `dependencies: true`, an edge is `[source, target, output_index, input_index]`. Both operators must be on the page. The wire limit is reported by `edges_truncated`. Use connector inspection for exact details beyond the page.

In dev2, `compact.paths` accepts up to 80 exact descendants within the requested depth. The root and each ancestor must be readable. Repeated paths collapse, and missing, denied and outside paths are omitted. Filters and pagination apply to the readable selection. Exact-path inspection skips sibling discovery. Native connector inspection can still reach its time budget.

An omitted path gives no evidence about its existence. Check your read scopes before requesting more detail. For broad pages, keep `limit` at or below 80 and follow `next_offset`.

Use `parameters: [{"path": "/project1/fx/level1", "names": ["opacity"]}]` for selected parameters on the page. Results label expression, bind or export mode, literal candidates and unresolved cases. Static candidates describe a stored reference. Use a named parameter read to see the applicable current state. [ADR-0021](../decisions/0021-compact-network-inspection.md)

### Grouped reads

The v1.9 development prototype adds `tdflow_read_group` for known operators. Send `{"reads": [{"path": "/project1/fx"}, {"path": "/project1/fx/level1", "names": ["opacity"]}]}` in a direct MCP call. A group contains 1–12 reads. Without `names`, an entry returns `path`, `type` and `family`. With 1–8 exact names it returns `path` and the existing parameter metadata in `parameters`. Results and matching parameter names follow request order. Repeated names within one entry collapse, and missing names are omitted.

The request checks every target. A denied or missing operator, a changed target or policy, or a work or size limit withholds the entire result. Use individual tools for detailed topology, connectors, diagnostic text or parameter pages. [ADR-0022](../decisions/0022-agent-efficiency.md)

For expression, bind and export modes, parameter rows contain stored state and `value: null`. The grouped read leaves evaluation to TouchDesigner. The 32 KiB cap applies to row data before MCP wraps it in text and structured content.

### Reviewed scalar groups

For a separate disposable TouchDesigner 2025.32440 process on Windows, set `TDFLOW_GROUP_EVALUATION` to a comma-separated list of up to 12 exact paths below `/project1`, such as `/project1/fx/palette1,/project1/fx/palette2`. Add the `tdflowgroup` tag to each unwired Constant TOP before enabling MCP. The server enrolls the exact operator identity. The grouped tools are absent from ordinary launches.

Use a fresh disposable project with a plain project root, Base COMPs, Constant TOPs and Null TOPs. The server checks up to 64 project operators, rejects extra root networks and checks the stock local and packaged-component footprints. Harmless constant root layout settings and empty root panel targets can differ from defaults. The full group needs room in the 50-entry native history.

Send `tdflow_set_parameter_group` a direct `steps` array with 1–12 distinct `{"path": "/project1/fx/palette1", "name": "colorr", "value": 0.25}` entries. Eligible controls are built-in `colorr`, `colorg`, `colorb` and `alpha` in constant mode. Values must be finite and between 0 and 1. Read and named update grants are required on each target. The owner sees the ordered before and after values on the approval dashboard. Repeat the identical request after approval.

The result reports `status`, `group_audit_seq`, `completed_audit_sequences`, `failed_step` (one-based), `error_code` and the number of remaining steps. A group stops at the first failure. Refer to the write's `group_audit_seq` for `tdflow_undo_group` when the write completed or has a known completed prefix. Recovery checks the runtime, native history, current grants and exact scalar state before restoring any value. If recovery stops with a known result, it lists `unrestored_edit_sequences` and can resume the verified remainder using the original write sequence. Unknown outcomes suspend agents and require owner inspection. [ADR-0022](../decisions/0022-agent-efficiency.md)

Planning checks a cooperative 75 ms budget. Each write or recovery group stops starting new native steps after its six-second dispatch budget. `GROUP_LIMIT` reports a budget stop. Work already inside a native call may finish after either budget.

### Reviewed disposable topology

For dev3 evaluation on Windows with TouchDesigner 2025.32440, launch a fresh disposable process with `TDFLOW_TOPOLOGY_EVALUATION` set to one exact Base COMP path directly under `/project1`. Before enabling MCP, add the `tdflowtopology` tag to that empty COMP. The server enrolls its native identity. This opt-in adds two direct MCP tools.

- `tdflow_build_topology` takes the exact `parent`, an ordered `nodes` list of up to six `{name, type, values?}` objects, and an optional `wires` list of `{src, dst, src_index, dst_index}` objects. Endpoints name newly planned siblings. List sources before their receivers. The plan has at most 12 operations including configurations. Each receiver port starts empty. The owner reviews the complete plan, including node position and constant before and after values. Repeat the exact request after approval.
- `tdflow_undo_topology` takes the write's `group_audit_seq`. It checks the durable completed prefix, the current indexed graph and the exact native history, then verifies each inverse in reverse order. Keep the write sequence to resume recovery after a known partial stop. `verified: true` means the native snapshot matched the completed plan or recovery. An unknown outcome requires owner inspection.

The pilot recipes are Constant, Level, Null and Over TOPs, Constant and Null CHOPs, Grid and Null SOPs, an empty Table DAT and an empty Base COMP. Configurable values are Constant TOP color and alpha and Level TOP opacity. DAT and COMP entries are creation-only. Existing executable-effect approvals govern work outside these recipes. [ADR-0022](../decisions/0022-agent-efficiency.md#bounded-grouped-topology-pilot)

**Experiments and save (Phase 3 increment 2, implemented; [record](../research/2026-11-23-phase-3-experiments.md)):**

| Tool | Classification | Purpose |
|---|---|---|
| `tdflow_experiment_create` | read on every source operator; create per copied operator; **+ execute** for executable types, expressions, binds, exports and reference parameters carried into the copy (approval binds a hash of that code); G3 for set denylisted parameters | Copy a COMP next to itself to try changes. A cook-disabled `inert: true` checkpoint requires an isolated, bounded constant TOP network. |
| `tdflow_experiment_promote` | delete of the original (A2 above 50 operators) + update of the experiment + wiring per downstream operator. For inert recovery add read on both trees, delete on each replaced node, and update on changed parameters and inputs. | Replace the original only with matching lineage in the running project. Verified checkpoint recovery requires an unchanged cook-disabled copy and matching operator shape. |
| `tdflow_experiment_discard` | delete of the experiment | Delete an experiment (only experiments); undoable |
| `tdflow_save_project` | execute on the project root; always approval | Save the project like TouchDesigner's own save; not reversible |

**Phase 4 (implemented; [record](../research/2026-11-23-phase-4-extensions.md)):**

| Tool | Classification | Purpose |
|---|---|---|
| `tdflow_capture_top` | read `path` | An owner-locked TOP's cached image as MCP image content (PNG/JPEG, ≤ 1920×1080, one per second). Image bytes are absent from audit and structured results. `TOP_LOCK_REQUIRED` covers unlocked or bypassed outputs, including inherited bypass. `TOP_READ_UNVERIFIED` covers runtimes outside Windows with TouchDesigner 2025.32440. |
| `tdflow_capture_network` | read exact COMP `path` and filter each direct child | A rendered PNG plus authorized positions and native wire indexes. Bounded to one component level. `NETWORK_VISUAL_UNVERIFIED` covers other runtime combinations. |
| `tdflow_lease_scope` | update `scope` (not the project root) | Reserve a scope: other agents' changes and undos inside or above it get `LEASED` (L2); release, expiry, a dashboard release, or the holder losing its token or permission end it; renewal for at most an hour |

## Continuity and memory tools

| Tool | Phase | Actions | Purpose |
|---|---|---|---|
| `tdflow_session_note` | 1B | none (own session) | Append an agent note to the current session log |
| `tdflow_session_list` | 1B | none (own sessions) | The agent's recent sessions; admins see all in the dashboard |
| `tdflow_task_list` | **2A, implemented** | read; tasks whose scopes you can read | Tasks in the `tdflowProject` (latest revision, record type, status, author, and `ledger`: only `accepted` rows are known to the audit log) and whether memory is writable (`memory.state`: `ok` / `needs_claim` with the reasons) |
| `tdflow_task_checkpoint` | **2A, implemented** | role with update + read on `scopes` | `task_id`, `title`, `status` (`in_progress`/`blocked`/`done`), `summary`, `next_steps`, `scopes` (1–10 paths), `based_on_rev`. The server attaches the audited changes since the task's previous record and a fingerprint of the scopes |
| `tdflow_handoff_create` | **2A, implemented** | role with update + read on `scopes` | `task_id`, `summary`, `claims` (≤ 50: `changed`/`created`/`deleted`/`unchanged`/`exists`/`absent`/`value`/`input`/`note`), optional `scopes` (default: the task's), optional `status` (increment 3: updates the task's agent-reported status), `based_on_rev`. Each claim comes back `verified`, `contradicted` or `unverified`, with evidence |
| `tdflow_handoff_resume` | **2A, implemented** | read; the task's scopes | Latest handoff and checkpoint (author-labelled, untrusted text), audited changes since, fingerprint comparison (`changed_outside_tdflowmcp`, `unexplained`), the revision to continue from. Increment 3: `fingerprint.parameter_changes` names the parameters that differ per changed operator (`known: false` when the earlier record holds no detail; `other_change` for wiring, flags or DAT text). When the task's latest record is not `accepted` by the audit log, nothing is compared (`fingerprint.comparison: "unavailable"`) |
| `tdflow_memory_get` / `tdflow_memory_list` / `tdflow_memory_put` | 2A, later increment | (proposed) | Project ICM, decisions and tasks as records with `based_on_rev` |

**Repository mode (2A increment 3).** The four memory tools work unchanged when the user moved project memory to a folder of the project; answers carry `memory.authority` (`embedded` or `repo`) and, for `repo`, `memory.folder` (relative, never an absolute path). Writing then needs the capability `memory:repo:write` (`DENIED`, rule `M8` without it); `tdflow_whoami` reports `memory.repository_write`. New error: `MEMORY_LINK_MISMATCH` (the linked folder belongs to another project; rule `M7`). An unlinked, missing or stale folder answers `MEMORY_UNAVAILABLE` (rule `M7`) with the precise reason in the message. `MEMORY_MODE_UNSUPPORTED` is no longer returned.

Errors added in 2A: `MEMORY_UNAVAILABLE` (no, an uninitialised, or more than one `tdflowProject`; M2), `MEMORY_READ_ONLY` (records do not match the audit ledger; the user must Claim Project Memory; M5), `MEMORY_CONFLICT` (stale `based_on_rev`, or a write between plan and execute), `MEMORY_NOT_FOUND`, `MEMORY_FULL`. Memory writes are not undoable (records are append-only). The four tools are additive, so `tool_surface_version` stays `1` (Skill 1.1 describes them).

## Later phases (candidates)

- **Phase 2B:** `tdflow_get_custom_parameters`, `tdflow_edit_custom_parameters` (capabilities from the original bridge; deleting a page or parameter counts as `delete`), `tdflow_search_operators`, `tdflow_get_docs` (offline operator and Python reference), `tdflow_cook_performance`, `tdflow_report` (session summary), `tdflow_approval_status`.
- **Phase 3:** `tdflow_snapshot_create/restore`, `tdflow_search_api`/`tdflow_describe_api` (progressive disclosure), `tdflow_execute_python` (raw, disabled by default), `tdflow_get_call_output` (stdout/stderr of the agent's own script calls; no global redirect).
- **Phase 4+ extensions (candidates):** `tdflow_x_trace_cook` (debugging). Implemented instead of the `tdflow_x_` names: `tdflow_capture_top`, `tdflow_describe_network` (hints), `tdflow_lease_scope`.

## Disposable stock templates

`tdflow_instantiate_template` takes `parent`, `name`, `recipe` and exact integer `version`. The supported recipes are `top_color_treatment` and `chop_signal_control`, both at version `1`. The initial call requests owner approval for the full ordered plan. The owner sees the new Base COMP and child paths, constant defaults, named controls, internal output and exact connector indexes. Repeat the identical request after approval. A verified success returns the instance path, native identity, output and controls together with the grouped audit sequence. Unknown recipe versions return `TEMPLATE_VERSION`.

`tdflow_undo_template` takes the `group_audit_seq` from instantiation. Current permissions, live graph and exact native history must match. It restores the durable completed prefix in reverse order. Both tools require the independent disposable launch opt-in, and both are direct MCP calls. [Evaluation setup](../operations/install.md#stock-component-templates) · [ADR-0023](../decisions/0023-versioned-stock-templates.md)

## Automatic network organization

`tdflow_preview_layout` takes the component `path`, `direction` (`horizontal` or `vertical`), optional exact `nodes` and optional exact `anchors`. The preview covers readable direct children. When `nodes` is present, it covers the selected nodes and anchors. Each row gives exact before and after coordinates, size and anchor state. The result includes native wire indexes, layout measurements, `measurement_scope` and `preview_sha256`.

`tdflow_apply_layout` takes the same fields plus `expected_sha256` from that preview. In the enrolled disposable project an owner reviews the exact position changes before the agent repeats the identical call. A verified response includes `group_audit_seq`. `tdflow_undo_layout` uses that sequence to restore original coordinates after checking current permissions and native state. [ADR-0024](../decisions/0024-reviewed-network-organization.md) · [Evaluation setup](../operations/install.md#automatic-network-organization)

## Procedural patterns

`tdflow_instantiate_template` accepts `top_split_recombine` and `sop_transform_chain` at pattern version `1` or `2` in the enrolled pattern evaluation network. Version 1 uses the fixed graph and horizontal placement. Version 2 adds optional `direction` and `parameters`. TOP parameters accept `branch_opacities` with two or three numbers from `0` through `1`. SOP parameters accept `stages` from `1` through `4` and per-stage `translate_x` from `0` through `1`.

The owner review gives the expanded construct, including computed positions and exact ports. Repeat the identical call after approval. The verified group receipt names the output, controls and layout. Use `tdflow_undo_template` with its `group_audit_seq` for recovery. [ADR-0025](../decisions/0025-bounded-procedural-patterns.md) · [Evaluation setup](../operations/install.md#procedural-patterns)

## Component interfaces

Use `tdflow_get_operator` with `interface: true` on a readable COMP to list native input and output mappings, custom control pages, labels, descriptions, scalar defaults and slider ranges. When a readable child has a direct `parent().par.Name` expression, the control row names that target and parameter. This is a passive description of the inspected source. Dynamic labels and controls are not evaluated. [ADR-0026](../decisions/0026-reviewed-component-interfaces.md)

The disposable `tdflow_instantiate_template` recipes `top_image_interface`, `chop_signal_interface` and `sop_geometry_interface` use version 1 and accept either layout direction. The construction review includes the constant public control definition and native port wiring. After verified application, `control_setup` gives the separate `tdflow_set_parameters` request with its own expression approval. `tdflow_edit_custom_parameters` can also set or clear a description on an existing control under the ordinary definition approval. [Evaluation setup](../operations/install.md#component-interfaces)

## Conventions

- **Versioning:** additive, backward-compatible changes (new optional arguments, new output fields) do not change `tool_surface_version`. Removing or renaming a tool, argument or field, or changing a meaning, bumps it.

- Results return both human-readable `content` and machine-readable `structuredContent` with an `outputSchema`.
- Errors are tool results with `isError: true` and a stable `code` (`DENIED`, `NOT_FOUND`, `INVALID_ARGS`, `BUDGET_EXCEEDED`, `APPROVAL_UNAVAILABLE`, `UNDO_CONFLICT`, `AUDIT_UNAVAILABLE`, `SUSPENDED`, `MCP_DISABLED`, `MEMORY_CONFLICT`, …). Protocol errors use JSON-RPC errors.
- `TDFLOW_NOT_COOKING` (2026-11-23, [S9](../research/2026-11-23-s9-minimized-window.md)): TouchDesigner is not running frames, usually because its window is minimized. Any tool that needs TouchDesigner's main thread answers with it at once; nothing ran, and the call may be retried after the user restores the window. `tdflow_whoami`, `tdflow_session_note` and `tdflow_session_list` need no frames.
- Every mutating result includes `audit_seq` and `undo_label`.
- `tools/list` returns only the tools the calling agent has *some* grant for (progressive disclosure, fewer tokens). Policy is still enforced at call time.
## Additive offline Script workspace (Issue #26)

| Tool | Data and authorization |
| --- | --- |
| `tdflow_script_draft_guide` | Authenticated family names, static templates and limits. |
| `tdflow_script_draft_list` | Metadata for drafts visible under current normal read and temporary draft read grants. |
| `tdflow_script_draft_get` | Current source, SHA-256, syntax diagnostic and bounded previous-revision diff for an accessible id. |
| `tdflow_script_draft_create` | Family, title, scope, optional non-binding intended target and inert source. Requires draft author and read. |
| `tdflow_script_draft_revise` | Original author, draft author and read, exact id, revision and SHA-256, and new source. Resets the review state. |
| `tdflow_script_draft_submit` | Original author, draft submit and read, and an exact current revision with valid offline syntax. |

The paired dashboard under **Drafts** owns grants, exact offline decisions, explicit text copy and confirmed draft discard. The agent tool surface offers no approval, discard or Script graph operation. These tools use the dedicated offline resolver and are unavailable inside Code Mode. [Milestone](../milestones/v1.7-offline-script-drafts.md)

### Source-only GLSL drafts

Use `tdflow_script_draft_guide` with `family: GLSL_TOP`. `tdflow_script_draft_create` accepts `recipe: {"name":"color_transform","version":1}` or `two_input_crossfade` at version 1. Omitting `source` uses the exact stock example. The recipe pins its 2D input order, RGBA output and float uniforms. Revision requests change only source and use the usual current revision and source SHA-256. `static_ok` and `diagnostics` report the bounded recipe checks. [ADR-0027](../decisions/0027-source-only-glsl-drafts.md)

The paired dashboard displays the source, interface, both SHA-256 values, diagnostics and diff. Approving or copying a GLSL revision requires the current `id`, `revision`, `sha256` and `interface_sha256`. The version 2 checksum manifest contains the interface and exact offline review. The declared interface may be compared with a readable component using `tdflow_get_operator` with `interface: true`. [Evaluation setup](../operations/install.md#source-only-glsl)
