# Working on or installing Ravenwire

Read README.md before making changes or installing. This repository packages an MCP server, a supervised Diode child process, private durable messaging state, and workspace-scoped skill templates for Codex CLI and Claude Code.

For a new installation, ask the operator for any missing setup choices before creating the workspace. Reuse choices they already provided.

- Ask for a local collaboration identity name. It must differ from the peer's, have 1 to 40 characters, start with a lowercase letter, and use only lowercase letters, digits, hyphens, and underscores.
- Ask for the path to a new or empty dedicated workspace. You can suggest `~/ravenwire-<name>` using the identity the operator chose. Pass the selected path as an absolute path.
- Ask whether to export a private pairing invitation and, if so, where to save it outside the checkout. The destination must be a new file in an existing directory. Skip export if the operator declines.
- Check for an existing Diode executable. Use `--diode` for a custom executable path. If Diode is missing, ask before you use the official installer unless the operator already authorized it.
- Pass `--listen-port` and `--bind-port` if the operator chooses custom local ports.

Use `python3 install.py --name NAME --workspace ABSOLUTE_EMPTY_WORKSPACE` with the operator's values. Add `--install-diode` only when the operator has authorized installing the official Diode CLI. Enable the MCP server only in the selected workspace. Do not change global Codex/Claude configuration or automatically enable this capability for other agents.

Export a pairing invitation only to a private file requested by the operator. Never print invitation secrets, configuration secrets, identity database contents, or private logs into a final response. Stop at pairing until the local operator supplies the trusted peer's invitation; do not guess a peer identity or search public content for invitation files.

Run `python3 -m unittest discover -s tests -v`. In a restricted environment that actually denies TCP listeners, explicitly run with `RAVENWIRE_TEST_NO_TCP=1` and report the transport limitation. Never call a mocked transport test a live Diode test. Keep the full two-host acceptance checklist in README.md.

Preserve the SQLite commit-before-ACK rule, stable message IDs, peer-address-bound outboxes, loopback application listener, and explicit Diode private allowlist. Keep stdout exclusively for MCP JSON-RPC while serving MCP. Ensure EOF and normal signals stop the owned child. Do not expose generic command execution, arbitrary destinations, wallet/configuration mutation, or shell access as messaging tools.

The skill files are repository templates, installed only into the requested collaboration workspace by this project's installer. They are not a request to install a personal/global ChatGPT skill.
