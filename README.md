# TDflowMCP

A source-first, AI-powered TouchDesigner development environment: an MCP server packaged as a reusable `.tox`, with server-side permissions, agent identity, audit logging, approvals, a local browser dashboard, safe experimentation and optional Code Mode orchestration.

> **TDflowMCP 1.10.0 is available for evaluation. [Download TDflowMCP-v1.10.0.tox](https://github.com/jlopesmo/TDflowMCP/releases/download/v1.10.0/TDflowMCP-v1.10.0.tox).**
> - Creative Workflows adds stock templates, scoped layout previews, bounded TOP and SOP patterns, passive component-interface inspection and offline GLSL drafts. [Release notes](docs/operations/release-notes-v1.10.0.md)
> - Reviewed writes in the evaluation profiles require a separately enrolled disposable project. The owner reviews the exact operation before it runs. Keep the recovery receipt and inspect the audit if the outcome is uncertain. [Evaluation setup](docs/operations/install.md#creative-workflows-in-v1100)
> - The verified runtime is **Windows with TouchDesigner 2025.32440**. Claude Code and Codex support consent-based Connect Agent. TDflowMCP listens on `127.0.0.1` following owner setup and enforces server-side permissions.
> - Earlier releases remain available. [v1.9.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.9.0) · [v1.8.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.8.0) · [v1.7.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.7.0) · [v1.6.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.6.0) · [v1.5.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.5.0) · [v1.4.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.4.0) · [v1.3.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.3.0) · [v1.2.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.2.0) · [v1.1.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.1.0) · [v1.0.1](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.0.1) · [v1.0.0](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.0.0)

## Download and first run

1. Download the versioned component. [TDflowMCP-v1.10.0.tox](https://github.com/jlopesmo/TDflowMCP/releases/download/v1.10.0/TDflowMCP-v1.10.0.tox) · [Byte-identical compatibility download](https://github.com/jlopesmo/TDflowMCP/releases/download/v1.10.0/TDflowMCP.tox)
2. In PowerShell, run `Get-FileHash .\TDflowMCP-v1.10.0.tox -Algorithm SHA256` and compare it with the hash below. [Published checksums](https://github.com/jlopesmo/TDflowMCP/releases/download/v1.10.0/SHA256SUMS)

   `80702aff11b70f523c8901b21c080fd7147638f5524e5934e109ee5ca09b96c4`

3. Import the verified component into a disposable Windows TouchDesigner 2025.32440 project for your first evaluation.

GitHub-hosted Windows and Ubuntu independently downloaded and verified all five public assets. [Download verification](https://github.com/jlopesmo/TDflowMCP/actions/runs/46332495388) · [GitHub Release](https://github.com/jlopesmo/TDflowMCP/releases/tag/v1.10.0)

Then, in TouchDesigner:

1. Open the `TDflowMCP` parameter page; automatic diagnostics run, and **Run Diagnostics** remains available manually.
2. Leave **Coding Agent** on Auto (with Claude Code and Codex both installed, a dialog asks which one), or choose **Claude Code** or **OpenAI Codex**. Pulse **Connect Agent** and approve the displayed plan. The approved setup configures the local client securely.
3. Pulse **Copy Agent Prompt** and paste it into a **new** Claude Code or Codex chat. The agent verifies access with `tdflow_whoami` and awaits your task.
4. Use **Open Dashboard → Capabilities** to review or change supported agent permissions.

The browser dashboard is optional for initial setup. Keep TouchDesigner open and unminimized while an agent modifies the project. [v1.10.0 installation guide](https://github.com/jlopesmo/TDflowMCP/releases/download/v1.10.0/INSTALL.md)

## Start here

- **Humans:** [Product vision](docs/product/vision.md) → [System design](docs/architecture/system-design.md) → [Roadmap](docs/icm/roadmap.md) (owner decisions and open blockers).
- **Agents:** [AGENTS.md](AGENTS.md) → [ICM index](docs/icm/README.md).
- **Research:** [Landscape and comparison (2026-11-22)](docs/research/2026-11-22-landscape-and-comparison.md).

## Architecture at a glance

```
MCP client ──Streamable HTTP + bearer token──▶ ┌ TDflowMCP.tox (inside TouchDesigner) ─────────────┐
Browser dashboard ──same origin, admin session─▶│ loopback transport (127.0.0.1) → gate → identity │
                                                │ → MCP layer → tool registry → POLICY ENGINE       │
                                                │ → execution (main thread, undo) → host network    │
                                                │ audit (SQLite, hash-chained) · approvals queue    │
                                                └───────────────────────────────────────────────────┘
```

No separate Node.js server or third-party Python packages are required for the embedded server ([ADR-0002](docs/decisions/0002-in-process-mcp-host.md), [ADR-0003](docs/decisions/0003-protocol-implementation.md)).

## Checks

```
python tools/check_docs.py
python -m unittest discover -s tests -t .
```

## License

This repository is publicly readable, but a public software license has not yet been selected. Public access alone does not grant rights to redistribute, modify, or commercially reuse the source. The official `TDflowMCP.tox` attached to a GitHub Release may be downloaded and used for evaluation; broader licensing requires an explicit decision by the owner.
