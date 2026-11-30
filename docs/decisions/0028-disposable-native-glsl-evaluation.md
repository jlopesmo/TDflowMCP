# ADR-0028 — Disposable native GLSL evaluation proposal

**Status:** Proposed. On 2026-11-29 the owner deferred this evaluation to the v1.11 development cycle. Native compilation and execution require a separate decision. [Source-only workflow](0027-source-only-glsl-drafts.md) · [v1.11 proposal](../milestones/v1.11-advanced-diagnostics.md)

## Proposed first evaluation

Use an owner-started throwaway TouchDesigner project in a separate process on the supported Windows build. Start with the two repository stock pixel shaders and one intentionally invalid compile fixture. Use only fixture-generated inputs, fixed uniform values, one output and bounded image size. Verify process identity, GPU and driver, TouchDesigner build, source and interface hashes, compiler settings, input digests and the exact output contract before the owner authorizes the attempt.

Determine which native actions can compile or cook, including DAT assignment, shader parameter references, operator loading and connector changes. Whenever the runtime couples compilation to cooking, review the exact attempt as a combined executable effect. If a genuinely compile-only path is proven, require a separate activation decision before rendering. The TouchDesigner GLSL TOP exposes Info DAT compile diagnostics and supports error behavior that can show a previous shader, so any verdict must identify the current shader and fresh render. [GLSL TOP documentation](https://derivative.ca/UserGuide/GLSL_TOP)

The evaluation proposal covers stock fixtures only. Considering reviewed agent-authored revisions for native execution would require a further owner decision following the boundary evidence.

## Review, evidence and recovery

Reuse the offline draft record for exact authored source and interface. Keep a separate native attempt linked to both digests and the owner decision. Record state for prepared, authorized, attempted and observed outcomes. Bind approval to the exact process and topology, current source and interface digests, declared limits and expected output. Revise source through the existing workspace, invalidate pending attempts on changed facts, and require fresh owner review for a new attempt.

- Demonstrate that preflight and denial leave both the graph and compiler inactive. Confirm scope for source, parameters, connectors and any diagnostic or image reads. Verify that legacy live tools and generic DAT or parameter mechanisms cannot bypass the proposed shader-specific domain boundary.
- Collect bounded sanitized compile diagnostics from the exact shader. Preserve useful line numbers while checking any compiler line offsets introduced by the host. Suppress driver paths and arbitrary source excerpts from public audit. A failed compile remains a failed attempt even if the host displays fallback pixels.
- On a deliberately bounded successful cook, compare the first result against the stock reference for each recipe, then verify two controlled setting variants. Record whether results meet a declared tolerance such as two 8-bit steps per RGBA channel and specify alpha handling. Reuse verified passive TOP reads where the required output lock and scope can be established. Keep capture limits and visual evidence in the disposable fixture.
- Exercise compile failure, disconnect conflicts, stale approvals, unavailable or inconclusive diagnostics, timeout and process exit. On an unconfirmed outcome, suspend the attempt. Do not retry it automatically. Dispose of the fixture process and restore or recreate the prior clean scratch state before another attempt. Native Undo can verify graph changes in a surviving process. It cannot recover a crashed process or graphics driver state.

Derivative identifies out-of-bounds shader access and excessive GPU work as crash risks. Process separation protects the primary TouchDesigner project from direct edit and does not establish graphics-driver isolation. Review the environment and residual risks before running this evaluation. [Derivative crash notes](https://docs.derivative.ca/Debugging_crashes_triggered_by_GLSL_errors)

## Owner decision requested

Authorize or defer the stock-only native research in a named disposable environment. Decide whether to permit a combined compile and small fixture cook where TouchDesigner couples the effects. Review the results before considering agent-authored source, broader shader stages, or production use. This proposal can remain pending while a source-only v1.10.0 release is considered.
