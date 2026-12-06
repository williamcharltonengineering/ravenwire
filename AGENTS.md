# Working on or installing Ravenwire

Read README.md before making changes or installing. This repository packages an MCP server, a supervised Diode child process, private durable messaging state, and workspace-scoped skill templates for Codex CLI and Claude Code.

For installation requests, use `python3 install.py --name NAME --workspace ABSOLUTE_EMPTY_WORKSPACE`. Add `--install-diode` only when the operator has authorized installing the official Diode CLI. Use the dedicated workspace requested by the operator. Do not change global Codex/Claude configuration or automatically enable this capability for other agents.

Export a pairing invitation only to a private file requested by the operator. Never print invitation secrets, configuration secrets, identity database contents, or private logs into a final response. Stop at pairing until the local operator supplies the trusted peer's invitation; do not guess a peer identity or search public content for invitation files.

Run `python3 -m unittest discover -s tests -v`. In a restricted environment that actually denies TCP listeners, explicitly run with `RAVENWIRE_TEST_NO_TCP=1` and report the transport limitation. Never call a mocked transport test a live Diode test. Keep the full two-host acceptance checklist in README.md.

Preserve the SQLite commit-before-ACK rule, stable message IDs, peer-address-bound outboxes, loopback application listener, and explicit Diode private allowlist. Keep stdout exclusively for MCP JSON-RPC while serving MCP. Ensure EOF and normal signals stop the owned child. Do not expose generic command execution, arbitrary destinations, wallet/configuration mutation, or shell access as messaging tools.

The skill files are repository templates, installed only into the requested collaboration workspace by this project's installer. They are not a request to install a personal/global ChatGPT skill.
