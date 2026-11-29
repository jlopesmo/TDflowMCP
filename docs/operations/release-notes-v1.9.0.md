# TDflowMCP v1.9.0 release notes

**Status** · Published for evaluation on 2026-11-28. The feature scope is frozen at the verified `1.9.0.dev3` implementation.

## Grouped operations

- **Read several known operators in one call.** `tdflow_read_group` returns ordered identity or named parameter rows within the agent's existing readable scope. Each request supports up to 12 exact paths, up to eight named parameters per path, and a 32 KiB row payload. A denied target or exceeded bound withholds the whole group. [Grouped reads](../architecture/tool-surface.md#grouped-reads)
- **Evaluate reviewed writes and recovery in a disposable project.** Scalar groups cover owner-enrolled, unwired Constant TOP color and alpha controls. Topology groups build eligible stock operators inside one enrolled empty Base COMP, with exact port indexes and limited constant configuration. The owner reviews the complete ordered write plan. Durable child records support recovery of the known completed prefix in reverse order. Both modes need an explicit launch opt-in on the verified build. [Evaluation setup](install.md#grouped-operations-in-v19)

## Choosing a workflow

Use individual tools for a small edit or for several permitted constant values on the same operator. In the dev3 TOP-chain benchmark, individual calls were fastest. Reviewed topology reduced the apply and recovery workflow from 14 requests to three and the response bytes from 5,440 to 2,470. It required one owner decision. Use approved Code Mode for workflows that need bounded script control flow. Each facade call keeps its normal permissions, audit and individual recovery. [Benchmark evidence](../icm/validation-index.md#v190dev3-reviewed-topology)

## Compatibility and limitations

The verified runtime is **Windows with TouchDesigner 2025.32440**. The scalar and topology write pilots remain disposable-only. Existing approval gates govern executable effects. Native deadlines are cooperative. A claimed native operation may finish after the handler stops waiting. Guarded successes get a final authorization check before HTTP headers, and a later change can race with delivery already in progress. Inspect the durable execution record before retrying a withheld or uncertain write response. [ADR-0022](../decisions/0022-agent-efficiency.md#release-acceptance-request)

## Downloads

The versioned component and its compatibility alias have identical SHA-256 values. [Release assets](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.9.0) · [Independent verification](https://github.com/jlopesmo/TDflowMCP/actions/runs/46205484740)
